use super::{
    Asr, Vad, Word,
    endpoint::{Cut, Endpoint, VALLEY, VadConfig},
    semantic::{self, Context, Rules},
};
use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Speech {
    pub start: usize,
    pub end: usize,
    pub ru: String,
    pub forced: bool,
    pub preview: String,
    pub joins_next: bool,
}
#[derive(Debug)]
pub enum Event {
    Preview(String),
    Confirmed(Speech),
    Predict {
        ru: String,
        start: usize,
        priority: u8,
    },
    ClearPrediction,
}
#[derive(Copy, Clone, PartialEq, Debug)]
pub enum PredictionMode {
    Off,
    Prefill,
    Gpu,
}

pub struct Segmenter {
    recognizer: Asr,
    vad: Vad,
    rules: Rules,
    endpoint: Endpoint,
    smart: bool,
    start: Option<usize>,
    cue: usize,
    pending: Vec<f32>,
    words: Vec<Word>,
    pauses: Vec<f64>,
    condition: Option<usize>,
    carry: Option<Speech>,
    preview: String,
    paused: bool,
    tail_failed: bool,
    prefix_words: usize,
    pub empty: usize,
}
fn join(w: &[Word]) -> String {
    w.iter()
        .map(|s| s.text.as_str())
        .collect::<Vec<_>>()
        .join(" ")
}
fn active(s: &str) -> String {
    let split: Vec<_> = s.split_whitespace().collect();
    let start = split
        .iter()
        .enumerate()
        .rev()
        .skip(1)
        .find_map(|(i, s)| {
            s.contains(['.', '!', '?', '。', '！', '？'])
                .then_some(i + 1)
        })
        .unwrap_or(0);
    split[start..].join(" ")
}
impl Segmenter {
    pub fn new(smart: bool, terms: &[String], cfg: VadConfig) -> Result<Self> {
        let env = super::environment()?;
        let mut endpoint = Endpoint::default();
        endpoint.cfg = cfg;
        Ok(Self {
            recognizer: Asr::new(&env, smart)?,
            vad: Vad::new(&env)?,
            rules: Rules::new(terms),
            endpoint,
            smart,
            start: None,
            cue: 0,
            pending: vec![],
            words: vec![],
            pauses: vec![],
            condition: None,
            carry: None,
            preview: String::new(),
            paused: false,
            tail_failed: false,
            prefix_words: 0,
            empty: 0,
        })
    }
    fn open(&mut self, start: usize, pcm: Vec<f32>) {
        self.start = Some(start);
        self.cue = start;
        self.recognizer.reset();
        self.pending = pcm;
        self.words.clear();
        self.pauses.clear();
        self.prefix_words = 0;
    }
    fn decode(&mut self, finish: bool) -> Result<bool> {
        let old = self.words.len();
        if !self.pending.is_empty() {
            self.words
                .extend(self.recognizer.accept(&self.pending, false)?);
            self.pending.clear();
        }
        if finish {
            self.words.extend(self.recognizer.accept(&[], true)?);
        }
        Ok(self.words.len() > old)
    }
    fn text(&self, words: &[Word]) -> String {
        let s = join(words);
        self.carry
            .as_ref()
            .map_or_else(|| s.clone(), |c| format!("{} {s}", c.ru).trim().to_string())
    }
    fn refresh(&mut self, out: &mut Vec<Event>) {
        let s = active(&self.text(&self.words));
        if s != self.preview {
            self.preview = s.clone();
            out.push(Event::Preview(s));
        }
    }
    fn take(
        &mut self,
        words: &[Word],
        end: usize,
        forced: bool,
        preview: String,
        joins_next: bool,
    ) -> Speech {
        let mut start = self.cue;
        let mut ru = join(words);
        if !ru.is_empty()
            && let Some(s) = self.carry.take()
        {
            start = s.start;
            ru = format!("{} {ru}", s.ru);
        }
        self.cue = end;
        self.prefix_words = 0;
        Speech {
            start,
            end,
            ru,
            forced,
            preview,
            joins_next,
        }
    }
    fn commit(&mut self, cut: Cut, out: &mut Vec<Event>) -> Result<()> {
        self.decode(true)?;
        let mut words = std::mem::take(&mut self.words);
        if cut.forced {
            let t = (cut.end - cut.start) as f64 / 16000.;
            words.retain(|w| (w.start + w.end) * 0.5 < t);
        }
        let mut keep = if self.smart && cut.forced {
            self.rules.carry(&words)
        } else {
            0
        };
        let mut split = 0;
        if keep > 0 && keep < words.len() {
            split = cut.start + (words[words.len() - keep - 1].end * 16000.).round() as usize;
            if split < self.cue + 16 || split + 16 > cut.end {
                keep = 0;
            }
        }
        let result = if keep > 0 && !(self.carry.is_some() && keep == words.len()) {
            let at = words.len() - keep;
            let item =
                (at > 0).then(|| self.take(&words[..at], split, true, join(&words[at..]), false));
            self.carry = Some(self.take(&words[at..], cut.end, true, String::new(), false));
            item
        } else {
            Some(self.take(&words, cut.end, cut.forced, String::new(), false))
        };
        self.condition = (self.smart
            && cut.forced
            && result.as_ref().is_some_and(|s| semantic::unfinished(&s.ru)))
        .then_some(cut.end);
        self.start = None;
        self.paused = false;
        if self.endpoint.speech.is_some() {
            self.open(self.endpoint.start.unwrap(), self.endpoint.retained());
        }
        if result.as_ref().is_some_and(|s| s.ru.is_empty()) && !self.preview.is_empty() {
            out.push(Event::Preview(String::new()));
        }
        self.preview.clear();
        match result {
            None => self.refresh(out),
            Some(s) if s.ru.is_empty() => {
                self.empty += 1;
                out.push(Event::ClearPrediction);
                if let Some(c) = self.carry.take() {
                    out.push(Event::Confirmed(c));
                }
            }
            Some(s) => out.push(Event::Confirmed(s)),
        }
        Ok(())
    }
    fn predict(&self, w: &[Word], paused: bool, out: &mut Vec<Event>) {
        if let Some(priority) = self.rules.prediction(w, paused) {
            out.push(Event::Predict {
                ru: self.text(w),
                start: self.carry.as_ref().map_or(self.cue, |s| s.start),
                priority,
            });
        }
    }
    fn sentence(&mut self, mode: PredictionMode, out: &mut Vec<Event>) -> bool {
        let Some(start) = self.start else {
            return false;
        };
        let elapsed = (self.cue - start) as f64 / 16000.;
        let ep = &self.endpoint;
        let mut safe = ep
            .cfg
            .max
            .saturating_sub(VALLEY * 512)
            .min(ep.now.saturating_sub(start + 16));
        let (n, joins) = if self.smart {
            if let Some(p) = ep.pause {
                safe = safe.min((p + ep.cfg.pad).saturating_sub(512 + start + 16));
            }
            let ctx = Context {
                elapsed,
                observed: (ep.now - self.cue) as f64 / 16000.,
                safe_end: safe,
                prefix: self.carry.as_ref().map_or("", |s| s.ru.as_str()),
                pauses: &self.pauses,
                minimum: ep.cfg.min as f64 / 16000.,
                continued: self.condition == Some(self.cue),
            };
            let mut choice = self.rules.choose(&self.words, ctx);
            if choice.0 == 0
                && self.words.len() >= 4
                && self.carry.is_none()
                && !ctx.continued
                && let Some(hint) = self.recognizer.hint()
            {
                choice = self.rules.lookahead(&self.words, hint, ctx);
            }
            if choice.0 == 0 && ep.pause.is_none() {
                if mode == PredictionMode::Prefill && self.words.len() >= self.prefix_words + 3 {
                    self.prefix_words = self.words.len();
                    out.push(Event::Predict {
                        ru: self.text(&self.words),
                        start: self.carry.as_ref().map_or(self.cue, |s| s.start),
                        priority: 3,
                    });
                }
                if mode == PredictionMode::Gpu
                    && self.words.len() >= 5
                    && ctx.observed >= 2.8
                    && self
                        .words
                        .iter()
                        .rev()
                        .skip(1)
                        .any(|w| w.text.ends_with([',', ':', ';']))
                {
                    let (likely, _) = self.rules.choose(
                        &self.words,
                        Context {
                            observed: ctx.observed + 2.56,
                            ..ctx
                        },
                    );
                    if likely > 0 && likely < self.words.len() {
                        self.predict(&self.words[..likely], true, out);
                    }
                }
            }
            choice
        } else {
            (semantic::simple(&self.words, elapsed, safe), false)
        };
        if n == 0 {
            return false;
        }
        let cut = start + (self.words[n - 1].end * 16000.).round() as usize;
        if cut < self.cue + ep.cfg.min {
            return false;
        }
        let words: Vec<_> = self.words.drain(..n).collect();
        self.preview = active(&join(&self.words));
        out.push(Event::Confirmed(self.take(
            &words,
            cut,
            false,
            self.preview.clone(),
            joins,
        )));
        true
    }
    pub fn process(&mut self, pcm: &[f32], mode: PredictionMode) -> Result<Vec<Event>> {
        ensure!(!pcm.is_empty() && pcm.len() <= 512, "invalid chunk");
        let mut x = [0f32; 512];
        x[..pcm.len()].copy_from_slice(pcm);
        let p = self.vad.run(&x)?;
        let mut out = Vec::new();
        let mut ready = self.endpoint.process(pcm, p);
        if self.start.is_some() {
            self.pending.extend_from_slice(pcm);
        } else if let Some(c) = ready.as_mut() {
            self.open(c.start, std::mem::take(&mut c.pcm));
        } else if self.endpoint.speech.is_some() {
            self.open(self.endpoint.start.unwrap(), self.endpoint.retained());
        }
        if let Some(c) = ready {
            self.commit(c, &mut out)?;
            return Ok(out);
        }
        if self.endpoint.speech.is_none()
            && self.carry.as_ref().is_some_and(|c| {
                self.endpoint.start.is_none() || self.endpoint.now >= c.end + 16000
            })
        {
            self.preview.clear();
            out.push(Event::Confirmed(self.carry.take().unwrap()));
            return Ok(out);
        }
        if self.endpoint.start.is_none() && self.start.take().is_some() {
            self.pending.clear();
            self.words.clear();
            if !self.preview.is_empty() {
                self.preview.clear();
                out.push(Event::Preview(String::new()));
            }
            if self.paused {
                out.push(Event::ClearPrediction);
                self.paused = false;
            }
        }
        let pause = self.endpoint.pause;
        if self.smart
            && let (Some(start), Some(p)) = (self.start, pause)
            && self.endpoint.now >= p + 1536
            && p >= start
        {
            let relative = (p - start) as f64 / 16000.;
            if self.pauses.last() != Some(&relative) {
                self.pauses.push(relative);
            }
        }
        if self.pending.len() >= self.recognizer.packet() && self.decode(false)? {
            if (self.smart || pause.is_none()) && self.sentence(mode, &mut out) {
                return Ok(out);
            }
            if self.smart && mode == PredictionMode::Gpu && pause.is_none() {
                self.predict(&self.words, false, &mut out);
            }
            self.refresh(&mut out);
        }
        if self.paused && (self.start.is_none() || pause.is_none()) {
            out.push(Event::ClearPrediction);
            self.paused = false;
        }
        if mode == PredictionMode::Gpu
            && !self.paused
            && !self.tail_failed
            && self.start.is_some()
            && pause.is_some_and(|p| self.endpoint.now >= p + 512)
            && self.endpoint.now >= self.cue + 16000
        {
            self.paused = true;
            if let Ok(extra) = self.recognizer.preview(&self.pending) {
                let mut w = self.words.clone();
                w.extend(extra);
                if self.smart {
                    self.predict(&w, true, &mut out);
                } else if join(&w).ends_with(['.', '?', '!', '…']) {
                    out.push(Event::Predict {
                        ru: self.text(&w),
                        start: self.cue,
                        priority: 1,
                    });
                }
            } else {
                self.tail_failed = true;
            }
        }
        Ok(out)
    }
    pub fn flush(&mut self) -> Result<Vec<Event>> {
        let mut out = Vec::new();
        if let Some(mut c) = self.endpoint.flush() {
            if self.start.is_none() {
                self.open(c.start, std::mem::take(&mut c.pcm));
            }
            self.commit(c, &mut out)?;
        }
        if let Some(c) = self.carry.take() {
            out.push(Event::Confirmed(c));
        }
        Ok(out)
    }
}

#[cfg(test)]
impl Segmenter {
    /// Reset stream state between independent corpus clips without reloading
    /// the weights. Live sessions each start a fresh worker and do not use it.
    pub fn reset_clip(&mut self) {
        self.recognizer.reset();
        self.vad.state.fill(0.);
        self.vad.ctx.fill(0.);
        self.endpoint = Endpoint::default();
        self.start = None;
        self.cue = 0;
        self.pending.clear();
        self.words.clear();
        self.pauses.clear();
        self.condition = None;
        self.carry = None;
        self.preview.clear();
        self.paused = false;
        self.tail_failed = false;
        self.prefix_words = 0;
        self.empty = 0;
    }
}
