//! Silero endpoint timing adapted from whisper_streaming VADIterator;
//! confidence valley search adapted from LiveTranslate (see notices).
use std::collections::VecDeque;
const PRE: usize = 4000;
pub const MAX: usize = 240_000;
pub const MIN: usize = 4800;
pub const PAD: usize = 1600;
pub const VALLEY: usize = 64;

#[derive(Debug, Clone, Copy, serde::Serialize, serde::Deserialize)]
pub struct VadConfig {
    pub positive: f32,
    pub negative: f32,
    pub min: usize,
    pub max: usize,
    pub pre: usize,
    pub pad: usize,
    pub silence: usize,
}
impl Default for VadConfig {
    fn default() -> Self {
        Self {
            positive: 0.5,
            negative: 0.35,
            min: MIN,
            max: MAX,
            pre: PRE,
            pad: PAD,
            silence: 9600,
        }
    }
}
impl VadConfig {
    pub fn validate(&mut self) -> anyhow::Result<()> {
        anyhow::ensure!(
            self.negative >= 0.
                && self.positive <= 1.
                && self.negative < self.positive
                && self.min > 0
                && self.max >= self.min
                && self.silence > 0
                && self.max <= 16000 * 3600
                && self.pad <= 16000 * 3600,
            "invalid VAD options"
        );
        self.pre = self.pre.min(self.max - self.min);
        Ok(())
    }
}
struct Block {
    start: usize,
    pcm: Vec<f32>,
    p: f32,
}
#[derive(Default)]
pub struct Endpoint {
    pub cfg: VadConfig,
    pub now: usize,
    pub start: Option<usize>,
    pub speech: Option<usize>,
    pub pause: Option<usize>,
    utterance: usize,
    ambiguous: usize,
    blocks: VecDeque<Block>,
}
pub struct Cut {
    pub start: usize,
    pub end: usize,
    pub forced: bool,
    pub pcm: Vec<f32>,
}
impl Endpoint {
    fn discard(&mut self, before: usize) {
        while let Some(b) = self.blocks.front_mut() {
            if b.start + b.pcm.len() <= before {
                self.blocks.pop_front();
            } else {
                if before > b.start {
                    b.pcm.drain(..before - b.start);
                    b.start = before;
                }
                break;
            }
        }
    }
    pub fn retained(&self) -> Vec<f32> {
        self.blocks
            .iter()
            .flat_map(|b| b.pcm.iter().copied())
            .collect()
    }
    fn emit(&mut self, end: usize, forced: bool) -> Option<Cut> {
        let start = self.start?;
        let speech = self.speech.take();
        let pcm = if speech.is_some()
            && (end - start >= self.cfg.min || start != self.utterance && speech == Some(start))
        {
            self.blocks
                .iter()
                .flat_map(|b| b.pcm.iter().copied())
                .take(end - start)
                .collect()
        } else {
            Vec::new()
        };
        self.discard(end);
        self.start = forced.then_some(end);
        if forced {
            self.speech = self
                .blocks
                .iter()
                .find(|b| b.p > 0. && b.p >= self.cfg.negative)
                .map(|b| b.start);
        }
        if !forced || self.pause.is_some_and(|p| p <= end) {
            self.pause = None;
        }
        if pcm.is_empty() || end <= speech? {
            return None;
        }
        Some(Cut {
            start,
            end,
            forced,
            pcm,
        })
    }
    pub fn process(&mut self, x: &[f32], p: f32) -> Option<Cut> {
        let offset = self.now;
        self.now += x.len();
        self.blocks.push_back(Block {
            start: offset,
            pcm: x.to_vec(),
            p,
        });
        if self.pause.is_some() && p >= self.cfg.negative {
            self.ambiguous += x.len();
            if p >= self.cfg.positive || self.ambiguous > self.cfg.pad.min(self.cfg.silence) {
                self.pause = None;
            }
        }
        if self.start.is_none() {
            if p < self.cfg.positive {
                self.discard(self.now.saturating_sub(self.cfg.pre));
                return None;
            }
            self.discard(offset.saturating_sub(self.cfg.pre));
            self.utterance = self.blocks.front()?.start;
            self.start = Some(self.utterance);
            self.speech = Some(offset);
        } else if self.speech.is_none() && p > 0. && p >= self.cfg.negative {
            self.speech = Some(offset);
        }
        if p < self.cfg.negative {
            if self.pause.is_none() {
                self.pause = Some(self.now);
                self.ambiguous = 0;
            }
            if self.now - self.pause? >= self.cfg.silence {
                return self.emit((self.pause? + self.cfg.pad - x.len()).min(self.now), false);
            }
        }
        let start = self.start?;
        if self.now - start >= self.cfg.max {
            let Some(speech) = self.speech else {
                return self.flush();
            };
            let skip = self.blocks.len().saturating_sub(VALLEY);
            let probs: Vec<f64> = self.blocks.iter().skip(skip).map(|b| b.p.into()).collect();
            let cut = valley(&probs, self.cfg.positive.into())
                .map(|i| self.blocks[skip + i].start)
                .filter(|&c| c - start >= self.cfg.min && c > speech)
                .unwrap_or(self.now);
            return self.emit(cut, true);
        }
        None
    }
    pub fn flush(&mut self) -> Option<Cut> {
        self.emit(self.now, false)
    }
}
fn valley(p: &[f64], threshold: f64) -> Option<usize> {
    let n = p.len();
    if n < 4 {
        return None;
    }
    let half = 5.min(n / 2) / 2;
    let begin = 1.max(n * 3 / 10);
    let (mut lowest, mut at, mut sum) = (f64::INFINITY, 0, 0.);
    for i in begin..n {
        let span = &p[i.saturating_sub(half)..n.min(i + half + 1)];
        let avg = span.iter().sum::<f64>() / span.len() as f64;
        if avg <= lowest {
            lowest = avg;
            at = i;
        }
        sum += avg;
    }
    (lowest < threshold || lowest < sum / (n - begin) as f64).then_some(at)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn pre_roll_and_pad() {
        let mut e = Endpoint::default();
        for _ in 0..12 {
            e.process(&[0.; 512], 0.);
        }
        for _ in 0..10 {
            e.process(&[0.; 512], 0.8);
        }
        let cut = (0..22).find_map(|_| e.process(&[0.; 512], 0.)).unwrap();
        assert_eq!((cut.start, cut.end), (12 * 512 - PRE, 22 * 512 + PAD));
        assert!(!cut.forced);
    }
    #[test]
    fn never_loses_samples_at_cap() {
        let mut e = Endpoint::default();
        let mut end = 0;
        for i in 0..1000 {
            if let Some(c) = e.process(&[1.; 512], if i % 470 == 456 { 0.4 } else { 0.8 }) {
                assert!(c.forced);
                assert_eq!(end, c.start);
                end = c.end;
            }
        }
        let c = e.flush().unwrap();
        assert_eq!(c.start, end);
        assert_eq!(c.end, 512000);
    }
}
