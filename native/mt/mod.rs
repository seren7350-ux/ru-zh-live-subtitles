//! One translation thread owns the server, its two hypotheses and the
//! immutable vocabulary. The serial worker never reuses a stale backend result.
pub(crate) mod glossary;
mod patterns;
mod server;
pub(crate) mod stream;
use crate::speech::{Speech, semantic};
use anyhow::{Result, bail, ensure};
use glossary::Glossary;
use serde_json::{Value, json};
pub use server::Runtime;
use server::{MODEL, Server};
use std::{collections::VecDeque, env, path::Path};
use stream::Link;

fn last(s: &str, n: usize) -> &str {
    s.char_indices()
        .rev()
        .nth(n - 1)
        .map_or(s, |(i, _)| &s[i..])
}
#[derive(Clone, PartialEq, Eq)]
struct Key {
    index: usize,
    ru: String,
    prev: String,
    link: Option<Link>,
    generation: u64,
}
pub struct Translator {
    server: Option<Server>,
    glossary: Glossary,
    mode: String,
    smart: bool,
    cache: bool,
    prefill_disabled: bool,
    stream_disabled: bool,
    generation: u64,
    force_cpu: bool,
    previous: Option<(usize, usize, String, Option<Link>)>,
    drafts: VecDeque<(Key, String)>,
    pub hits: usize,
    pub prefills: usize,
    pub attempts: usize,
}
impl Translator {
    pub fn open(
        mode: &str,
        extra: Option<&Path>,
        smart: bool,
        cache: bool,
        cancel: &dyn Fn() -> bool,
    ) -> Result<Self> {
        let glossary = Glossary::load(extra)?;
        let device = env::var("RU_ZH_TRANSLATION_DEVICE")
            .unwrap_or_default()
            .trim()
            .to_ascii_lowercase();
        let mode = if matches!(device.as_str(), "auto" | "shared" | "cpu") {
            device
        } else if let Some(n) = device
            .strip_prefix("vulkan")
            .filter(|v| !v.is_empty() && v.len() <= 3 && v.bytes().all(|b| b.is_ascii_digit()))
        {
            format!("Vulkan{n}")
        } else {
            mode.to_owned()
        };
        let server = Server::launch(&mode, cache, cancel)?;
        Ok(Self {
            server: Some(server),
            glossary,
            mode,
            smart,
            cache,
            prefill_disabled: false,
            stream_disabled: false,
            generation: 1,
            force_cpu: false,
            previous: None,
            drafts: VecDeque::new(),
            hits: 0,
            prefills: 0,
            attempts: 0,
        })
    }
    pub fn terms(&self) -> &[String] {
        &self.glossary.phrases
    }
    pub fn runtime(&self) -> Runtime {
        self.server
            .as_ref()
            .map(|s| s.runtime.clone())
            .unwrap_or_default()
    }
    pub fn poll(&mut self) -> bool {
        if self.server.as_mut().is_some_and(|s| !s.alive()) {
            self.server = None;
            self.drafts.clear();
            return true;
        }
        false
    }
    fn ensure_online(&mut self) -> Result<()> {
        self.poll();
        if self.server.is_none() {
            self.server = Some(if self.force_cpu {
                Server::cpu(self.cache, &|| false)?
            } else {
                Server::launch(&self.mode, self.cache, &|| false)?
            });
            self.generation += 1;
            self.drafts.clear();
            self.stream_disabled = false;
            self.prefill_disabled = false;
        }
        Ok(())
    }
    fn key(&self, index: usize, ru: &str, start: usize) -> Key {
        let mut key = Key {
            index,
            ru: ru.to_owned(),
            prev: String::new(),
            link: None,
            generation: self.generation,
        };
        let Some((i, end, prev, link)) = &self.previous else {
            return key;
        };
        if index != i + 1 || start > end + 8 * 16000 {
            return key;
        }
        if *end == start {
            key.link = link.as_ref().filter(|l| l.accepts(ru)).cloned();
        }
        let lead = ru.to_lowercase();
        let question = ru.strip_suffix('?').is_some_and(|s| {
            ru.split_whitespace().count() <= 6 && !s.contains([',', '.', ';', ':', '?', '!', '…'])
        });
        if self.glossary.refers(ru, prev)
            || question
            || prev.ends_with(':') && lead.starts_with("что ")
            || prev.ends_with(',')
                && ([
                    "потому что ",
                    "поэтому ",
                    "значит,",
                    "и, соответственно,",
                    "как обычно,",
                    "как всегда,",
                    "как правило,",
                ]
                .iter()
                .any(|s| lead.starts_with(s))
                    || lead.starts_with("как ") && semantic::examples(prev))
        {
            key.prev = prev.clone();
        }
        key
    }
    fn payload(&self, raw: &str, prev: &str) -> (String, Value) {
        let (source, hints) = self.glossary.plan(raw, prev);
        let hints = hints
            .into_iter()
            .map(|(k, v)| format!("{k} 翻译成 {v}"))
            .collect::<Vec<_>>()
            .join("\n");
        let prompt = if self.glossary.refers(raw, prev) || prev.ends_with('?') && raw.ends_with('?')
        {
            let mut background = last(prev, 320).to_string();
            if !hints.is_empty() {
                background.push('\n');
                background.push_str(&hints);
            }
            format!(
                "【背景信息】\n{background}\n\n请结合背景信息将以下文本翻译为中文。\n\n【待翻译文本】\n{source}"
            )
        } else {
            let mut prefix = String::new();
            if !prev.is_empty() {
                prefix.push_str(&format!("参考上文：\n{}\n\n", last(prev, 320)));
            }
            if !hints.is_empty() {
                prefix.push_str(&format!("参考下面的翻译：\n{hints}\n\n"));
            }
            let language = if self.runtime().gpu() { "俄语" } else { "" };
            format!(
                "{prefix}将以下{language}文本翻译为中文，注意只需要输出翻译后的结果，不要额外解释：\n\n{source}"
            )
        };
        (
            source,
            json!({"model":MODEL,"messages":[{"role":"user","content":prompt}],"temperature":0,"seed":19,"max_tokens":256,"repeat_penalty":1.05,"chat_template_kwargs":{"enable_thinking":false}}),
        )
    }
    fn complete(
        &mut self,
        data: &Value,
        spec: bool,
        observe: Option<&mut dyn FnMut(&str)>,
    ) -> Result<(String, bool)> {
        let server = self.server.as_mut().unwrap();
        let stream = observe.is_some();
        let result = server.request(data, if spec { 5 } else { 60 }, observe);
        if result.is_ok() {
            return result;
        }
        if spec {
            return result;
        }
        if server.alive() {
            if result.as_ref().is_err_and(|e| {
                e.downcast_ref::<ureq::Error>()
                    .is_some_and(|err| matches!(err, ureq::Error::StatusCode(400..=499)))
            }) {
                return result;
            }
            if stream {
                self.stream_disabled = true;
                let retry = server.request(data, 60, None);
                if retry.is_ok() {
                    return retry;
                }
            }
        }
        if server.runtime.gpu() {
            self.force_cpu = true;
        }
        self.server = None;
        self.ensure_online()?;
        self.server.as_ref().unwrap().request(data, 60, None)
    }
    fn generate(&mut self, k: &Key, spec: bool, clause: &mut dyn FnMut(&str)) -> Result<String> {
        ensure!(
            !k.ru.trim().is_empty() && k.ru.chars().count() <= 2000,
            "invalid source length"
        );
        if let Some(link) = &k.link {
            let (_, mut p) = self.payload(&format!("{} {}", link.ru, k.ru), "");
            p["messages"]
                .as_array_mut()
                .unwrap()
                .push(json!({"role":"assistant","content":link.zh}));
            if let Ok((text, true)) = self.complete(&p, spec, None)
                && let Some(suffix) = link.suffix(&text)
                && !stream::loops(suffix, &k.ru)
            {
                return Ok(suffix.to_owned());
            }
            if spec {
                bail!("incomplete continuation");
            }
            self.ensure_online()?;
        }
        let (source, mut p) = self.payload(&k.ru, &k.prev);
        let mut sent = false;
        let streaming = !spec && self.smart && !self.stream_disabled && !self.runtime().gpu();
        let mut observe = |text: &str| {
            if !sent
                && let Some(prefix) = stream::first_clause(text)
                && !stream::loops(text, &source)
            {
                sent = true;
                clause(prefix);
            }
        };
        let (mut text, mut stopped) =
            self.complete(&p, spec, if streaming { Some(&mut observe) } else { None })?;
        if stream::loops(&text, &source) {
            ensure!(!spec, "discarded repetitive prediction");
            p["repeat_penalty"] = 1.25.into();
            p["repeat_last_n"] = 128.into();
            (text, stopped) = self.complete(&p, false, None)?;
            ensure!(!stream::loops(&text, &source), "repetitive translation");
        }
        ensure!(stopped, "translation output limit");
        Ok(text)
    }
    pub fn predict(&mut self, index: usize, ru: &str, start: usize) {
        self.poll();
        if self.server.is_none() {
            return;
        }
        let key = self.key(index, ru, start);
        if !self.runtime().gpu() {
            if !self.cache || self.prefill_disabled || !self.smart || ru.chars().count() > 180 {
                return;
            }
            let (_, mut data) = if let Some(link) = &key.link {
                self.payload(&format!("{} {ru}", link.ru), "")
            } else {
                self.payload(ru, &key.prev)
            };
            if data["messages"][0]["content"]
                .as_str()
                .unwrap_or("")
                .chars()
                .count()
                > 224
            {
                return;
            }
            data["max_tokens"] = 1.into();
            data["cache_prompt"] = true.into();
            match self.server.as_ref().unwrap().request(&data, 4, None) {
                Ok(_) => self.prefills += 1,
                Err(e) if e.to_string() == "incomplete translation" => self.prefills += 1,
                _ => self.prefill_disabled = true,
            }
            return;
        }
        if self.drafts.iter().any(|(k, _)| k == &key) {
            return;
        }
        self.attempts += 1;
        if let Ok(zh) = self.generate(&key, true, &mut |_| {})
            && self.generation == key.generation
        {
            self.drafts.push_front((key, zh));
            self.drafts.truncate(2);
        }
    }
    pub fn translate(
        &mut self,
        index: usize,
        cue: &Speech,
        mut clause: impl FnMut(&str),
    ) -> Result<String> {
        self.ensure_online()?;
        let key = self.key(index, &cue.ru, cue.start);
        let cached = self.drafts.drain(..).find(|(k, _)| k == &key);
        self.previous = None;
        let zh = if let Some((_, zh)) = cached {
            self.hits += 1;
            zh
        } else {
            self.generate(&key, false, &mut clause)?
        };
        if self.smart {
            let link = (cue.joins_next && !cue.forced && key.link.is_none()).then(|| Link {
                ru: cue.ru.clone(),
                zh: zh.clone(),
            });
            self.previous = Some((index, cue.end, cue.ru.clone(), link));
        }
        Ok(zh)
    }
}
