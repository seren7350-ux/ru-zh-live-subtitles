//! Finite inflections for opted-in technical terms. Unknown words, code and
//! user dictionary keys are never declined. All edits affect only the MT copy.
use anyhow::{Context, Result, ensure};
use regex::Regex;
use serde::Deserialize;
use std::{
    cmp::Reverse,
    collections::{BTreeMap, BTreeSet, HashMap},
    fs,
    path::Path,
    sync::LazyLock,
};

static TOKEN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\w+").unwrap());
static JOIN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[\s/‐‑–-]+$").unwrap());
static FEW: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(?:два|две|три|четыре|(?:\d*[02-9])?[234])$").unwrap());
static REFERENCE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(?:а )?(?:(?:в|из|у|с|к|о|на|для|по) )?(?:он[аио]?|его|ее|им|ему|их|нем|ней|него|нее|нему|ними|них|кажд(?:ый|ая|ое) из них)\b").unwrap()
});
fn fold(s: &str) -> String {
    s.to_lowercase().replace('ё', "е")
}
fn tokens(s: &str) -> Vec<String> {
    TOKEN.find_iter(s).map(|m| fold(m.as_str())).collect()
}
fn valid(s: &str) -> bool {
    !s.trim().is_empty() && s.trim().chars().count() <= 160 && !s.contains(['\0', '\r', '\n'])
}
fn forms(s: &str, endings: &str) -> Vec<String> {
    endings
        .split_whitespace()
        .map(|e| {
            if e == "-" {
                s.to_owned()
            } else {
                format!("{s}{e}")
            }
        })
        .collect()
}
fn drop_last(s: &str, n: usize) -> String {
    s.chars()
        .take(s.chars().count().saturating_sub(n))
        .collect()
}
type NounMap = HashMap<&'static str, (&'static str, Vec<String>)>;
static NOUNS: LazyLock<NounMap> = LazyLock::new(|| {
    let mut map = HashMap::new();
    for row in include_str!("nouns.txt").lines() {
        let (attr, words) = row.split_once(" | ").unwrap();
        let mut f = attr.splitn(3, ' ');
        let gender = f.next().unwrap();
        let trim = f.next().unwrap().parse().unwrap();
        let suffix = f.next().unwrap();
        for word in words.split_whitespace() {
            map.insert(word, (gender, forms(&drop_last(word, trim), suffix)));
        }
    }
    map
});
fn adjective(word: &str, gender: &str) -> Vec<String> {
    if word == "третья" {
        return forms("трет", "ья ьей ьей ью ьей ьей ьи ьих ьим ьи ьими ьих");
    }
    let stem = drop_last(word, 2);
    if word.ends_with("чая") || word.ends_with("щая") {
        return forms(&stem, "ая ей ей ую ей ей ие их им ие ими их");
    }
    let velar = stem.ends_with(['г', 'к', 'х']);
    let soft = !velar && ["ий", "яя", "ее"].iter().any(|e| word.ends_with(e));
    let mut suffix = match (soft, gender) {
        (true, "m") => "ий его ему ий им ем ие их им ие ими их",
        (true, "f") => "яя ей ей юю ей ей ие их им ие ими их",
        (true, _) => "ее его ему ее им ем ие их им ие ими их",
        (false, "m") => "ый ого ому ый ым ом ые ых ым ые ыми ых",
        (false, "f") => "ая ой ой ую ой ой ые ых ым ые ыми ых",
        (false, _) => "ое ого ому ое ым ом ые ых ым ые ыми ых",
    }
    .to_owned();
    if velar {
        suffix = suffix.replace('ы', "и");
    }
    if word.ends_with("ой") && gender == "m" {
        suffix = suffix.replace("ый", "ой");
    }
    forms(&stem, &suffix)
}
fn inflect(ru: &str, head: usize) -> Result<Vec<(String, bool)>> {
    let w: Vec<_> = ru.split_whitespace().collect();
    ensure!(head >= 1 && head <= w.len(), "invalid noun index");
    let (gender, noun) = NOUNS.get(w[head - 1]).context("unknown noun")?;
    let adjectives: Vec<_> = w[..head - 1]
        .iter()
        .map(|word| adjective(word, gender))
        .collect();
    ensure!(
        noun[0] == w[head - 1] && adjectives.iter().zip(&w).all(|(a, b)| a[0] == *b),
        "invalid inflection"
    );
    let phrase = |a: usize, n: usize| {
        adjectives
            .iter()
            .map(|v| v[a].as_str())
            .chain([noun[n].as_str()])
            .chain(w[head..].iter().copied())
            .collect::<Vec<_>>()
            .join(" ")
    };
    let mut values: Vec<_> = (0..12).map(|i| (phrase(i, i), false)).collect();
    if !adjectives.is_empty() && *gender != "f" {
        values.push((phrase(7, 1), true));
    }
    Ok(values)
}
#[derive(Deserialize)]
struct Catalog {
    version: u32,
    contexts: HashMap<String, Guard>,
    subjects: BTreeMap<String, Vec<Entry>>,
}
#[derive(Deserialize)]
struct Guard {
    near: Vec<String>,
    #[serde(default)]
    except: Vec<String>,
    #[serde(default)]
    carry: bool,
}
fn found(patterns: &[String], words: &[String]) -> bool {
    words.iter().any(|w| {
        patterns.iter().any(|s| {
            s.strip_suffix('*')
                .map_or(w == s, |prefix| w.starts_with(prefix))
        })
    })
}
#[derive(Deserialize)]
struct Entry {
    ru: String,
    zh: String,
    when: Option<String>,
    #[serde(default)]
    priority: u8,
    #[serde(default)]
    head: usize,
    #[serde(default)]
    aliases: Vec<String>,
    #[serde(default)]
    spoken: Vec<String>,
}
#[derive(Clone, PartialEq)]
struct Term {
    zh: String,
    guard: Option<String>,
    priority: u8,
    name: bool,
    counted: bool,
}
#[derive(Default)]
struct Node {
    children: HashMap<String, Node>,
    choices: Vec<Term>,
}
struct Hit {
    start: usize,
    end: usize,
    term: Term,
}
#[derive(Default)]
pub struct Glossary {
    root: Node,
    guards: HashMap<String, Guard>,
    pub phrases: Vec<String>,
    custom: BTreeMap<String, String>,
    folded: BTreeMap<String, Option<String>>,
    literal: Option<Regex>,
}
fn read(path: &Path) -> Result<String> {
    ensure!(path.metadata()?.len() <= 512 * 1024, "oversize glossary");
    Ok(fs::read_to_string(path)?
        .trim_start_matches('\u{feff}')
        .to_owned())
}
impl Glossary {
    pub fn load(extra: Option<&Path>) -> Result<Self> {
        let raw = read(&crate::assets::home().join("assets/terminology.json"))?;
        Self::compile(&raw, extra.map(read).transpose()?.as_deref())
    }
    pub(crate) fn compile(raw: &str, extra: Option<&str>) -> Result<Self> {
        let data: Catalog = serde_json::from_str(raw)?;
        ensure!(
            data.version == 1 && !data.subjects.is_empty(),
            "invalid glossary"
        );
        let mut g = Self {
            guards: data.contexts,
            ..Self::default()
        };
        let mut phrases = BTreeSet::new();
        for row in data.subjects.into_values().flatten() {
            ensure!(
                valid(&row.ru)
                    && valid(&row.zh)
                    && row.priority <= 10
                    && row.when.as_ref().is_none_or(|k| g.guards.contains_key(k)),
                "invalid term"
            );
            let name = !row.spoken.is_empty();
            ensure!(
                !name || row.ru == row.zh && row.ru.is_ascii(),
                "invalid spoken name"
            );
            let mut forms = vec![(row.ru.clone(), false)];
            forms.extend(
                row.aliases
                    .into_iter()
                    .chain(row.spoken)
                    .map(|s| (s, false)),
            );
            if row.head != 0 {
                forms.extend(inflect(&row.ru, row.head)?);
            }
            for (phrase, counted) in forms {
                let parts = tokens(&phrase);
                ensure!((1..=8).contains(&parts.len()), "invalid phrase");
                if parts.len() > 1 {
                    phrases.insert(parts.join(" "));
                }
                let mut node = &mut g.root;
                for k in parts {
                    node = node.children.entry(k).or_default();
                }
                let term = Term {
                    zh: row.zh.clone(),
                    guard: row.when.clone(),
                    priority: row.priority,
                    name,
                    counted,
                };
                if !node.choices.contains(&term) {
                    node.choices.push(term);
                }
            }
        }
        if let Some(doc) = extra {
            let map: BTreeMap<String, String> = serde_json::from_str(doc)?;
            ensure!(map.len() <= 256, "oversize glossary");
            for (k, v) in map {
                ensure!(valid(&k) && valid(&v), "invalid custom term");
                let k = k.trim().to_lowercase();
                let v = v.trim().to_owned();
                phrases.insert(k.clone());
                g.custom.insert(k.clone(), v.clone());
                let item = g.folded.entry(fold(&k)).or_insert_with(|| Some(v.clone()));
                if item.as_ref() != Some(&v) {
                    *item = None;
                }
            }
            let mut names: Vec<_> = g.folded.keys().collect();
            names.sort_by_key(|s| Reverse(s.chars().count()));
            if !names.is_empty() {
                let pattern = names
                    .iter()
                    .map(|n| regex::escape(n).replace('е', "[её]"))
                    .collect::<Vec<_>>()
                    .join("|");
                g.literal = Some(Regex::new(&format!("(?i)(?:{pattern})"))?);
            }
        }
        g.phrases = phrases.into_iter().collect();
        Ok(g)
    }
    fn matches(&self, text: &str, prior: &[String]) -> Vec<Hit> {
        let spans: Vec<_> = TOKEN.find_iter(text).collect();
        let words = tokens(text);
        let mut hits = vec![];
        if let Some(re) = &self.literal {
            let is_word = |c: char| c.is_alphanumeric() || c == '_';
            for m in re.find_iter(text) {
                if text[..m.start()].ends_with(is_word) || text[m.end()..].starts_with(is_word) {
                    continue;
                }
                if let Some(zh) = self
                    .custom
                    .get(&m.as_str().to_lowercase())
                    .or_else(|| self.folded.get(&fold(m.as_str())).and_then(Option::as_ref))
                {
                    hits.push(Hit {
                        start: m.start(),
                        end: m.end(),
                        term: Term {
                            zh: zh.clone(),
                            priority: 100,
                            name: false,
                            guard: None,
                            counted: false,
                        },
                    });
                }
            }
        }
        for i in 0..words.len() {
            let mut node = &self.root;
            for j in i..words.len() {
                let Some(n) = node.children.get(&words[j]) else {
                    break;
                };
                if j > i && !JOIN.is_match(&text[spans[j - 1].end()..spans[j].start()]) {
                    break;
                }
                node = n;
                for term in &n.choices {
                    if term.counted && (i == 0 || !FEW.is_match(&words[i - 1])) {
                        continue;
                    }
                    if let Some(g) = term.guard.as_ref().and_then(|k| self.guards.get(k)) {
                        let left = &words[i.saturating_sub(10)..i];
                        let right = &words[j + 1..words.len().min(j + 11)];
                        let local = |v: &[String]| found(v, left) || found(v, right);
                        if local(&g.except) || !(local(&g.near) || g.carry && found(&g.near, prior))
                        {
                            continue;
                        }
                    }
                    hits.push(Hit {
                        start: spans[i].start(),
                        end: spans[j].end(),
                        term: term.clone(),
                    });
                }
            }
        }
        hits
    }
    pub fn refers(&self, text: &str, prev: &str) -> bool {
        !prev.is_empty()
            && text.split_whitespace().count() <= 12
            && prev.chars().count() <= 240
            && REFERENCE.is_match(&fold(text.trim()))
            && !self.matches(prev, &[]).is_empty()
    }
    pub fn plan(&self, text: &str, prev: &str) -> (String, Vec<(String, String)>) {
        let mut hits = self.matches(text, &tokens(super::last(prev, 320)));
        hits.sort_by_key(|h| {
            (
                Reverse(text[h.start..h.end].chars().count()),
                Reverse(h.term.priority),
                h.start,
            )
        });
        let mut used = vec![false; text.len()];
        hits.retain(|h| {
            if used[h.start..h.end].contains(&true) {
                return false;
            }
            used[h.start..h.end].fill(true);
            true
        });
        hits.sort_by_key(|h| (Reverse(h.term.priority), h.start));
        let mut budget = 240;
        let mut hints = vec![];
        let mut edits = vec![];
        for Hit { start, end, term } in hits {
            let raw = &text[start..end];
            if raw == term.zh {
                continue;
            }
            if term.name {
                let after = &text[end..];
                if text[..start].ends_with(['.', '/', '\\', '@'])
                    || after.starts_with(['(', '/'])
                    || after
                        .strip_prefix('.')
                        .is_some_and(|s| s.starts_with(|c: char| c.is_alphanumeric() || c == '_'))
                {
                    continue;
                }
                if !raw.is_ascii()
                    || raw.to_uppercase() == raw && raw.eq_ignore_ascii_case(&term.zh)
                {
                    edits.push((start, end, term.zh));
                }
                continue;
            }
            let cost = raw.chars().count() + term.zh.chars().count() + 6;
            if hints.len() < 6 && cost <= budget && !hints.iter().any(|(k, _)| k == raw) {
                hints.push((raw.to_owned(), term.zh));
                budget -= cost;
            }
        }
        edits.sort_by_key(|e| Reverse(e.0));
        let mut mt = text.to_string();
        for (a, b, target) in edits {
            mt.replace_range(a..b, &target);
        }
        (mt, hints)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn agreement_and_ambiguity() {
        let g = Glossary::compile(
            include_str!("../../resources/terminology.json"),
            Some(r#"{"всё":"全部","все":"大家","C++":"C++语言"}"#),
        )
        .unwrap();
        assert!(
            g.plan("два первичных ключа", "")
                .1
                .iter()
                .any(|(s, _)| s == "первичных ключа")
        );
        assert_eq!(
            g.plan("всё все C++", "").1,
            vec![
                ("всё".to_owned(), "全部".to_owned()),
                ("все".to_owned(), "大家".to_owned()),
                ("C++".to_owned(), "C++语言".to_owned())
            ]
        );
    }
}
