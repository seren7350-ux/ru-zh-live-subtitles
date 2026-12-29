//! Streaming GigaAM v4 RNNT (GigaAM e9bbf2e and onnx-asr frontend;
//! see THIRD_PARTY_NOTICES.md). All authoritative times are sample offsets.
mod features;
use crate::assets;
use anyhow::{Context, Result, ensure};
use features::Features;
use ort::{
    environment::Environment,
    session::{Session, SessionInputValue},
    value::{DynValue, Tensor},
};
use serde::{Deserialize, Serialize};
use std::{fs, path::Path, sync::Arc};

pub fn environment() -> Result<Environment> {
    static ENV: std::sync::OnceLock<Result<Environment, String>> = std::sync::OnceLock::new();
    ENV.get_or_init(|| {
        let init = || -> Result<Environment> {
            Ok(ort::init_from(assets::ort_dll().canonicalize()?)?
                .with_telemetry(false)
                .build()?)
        };
        init().map_err(|e| e.to_string())
    })
    .clone()
    .map_err(anyhow::Error::msg)
}
fn session(env: &Environment, path: &Path, threads: usize) -> Result<Session> {
    let mut builder = Session::builder(env)?
        .with_intra_threads(threads)
        .map_err(|e| anyhow::anyhow!("{e}"))?
        .with_inter_threads(1)
        .map_err(|e| anyhow::anyhow!("{e}"))?
        .with_config_entry("session.intra_op.allow_spinning", "0")
        .map_err(|e| anyhow::anyhow!("{e}"))?
        .with_config_entry("session.inter_op.allow_spinning", "0")
        .map_err(|e| anyhow::anyhow!("{e}"))?;
    Ok(builder.commit_from_file(path)?)
}

pub struct Vad {
    session: Session,
    state: Vec<f32>,
    ctx: [f32; 64],
}
impl Vad {
    pub fn new(env: &Environment) -> Result<Self> {
        Ok(Self {
            session: session(env, &assets::home().join("assets/vad/silero_vad.onnx"), 1)?,
            state: vec![0.; 256],
            ctx: [0.; 64],
        })
    }
    pub fn run(&mut self, chunk: &[f32; 512]) -> Result<f32> {
        ensure!(chunk.iter().all(|x| x.abs() <= 1.0), "invalid PCM input");
        let mut input = Vec::with_capacity(576);
        input.extend(self.ctx);
        input.extend(chunk);
        let out = self.session.run(ort::inputs![
           "input"=>Tensor::from_array(([1,576],input))?,
           "state"=>Tensor::from_array(([2,1,128],std::mem::take(&mut self.state)))?,
           "sr"=>Tensor::from_array((Vec::<usize>::new(),vec![16000i64]))?
        ])?;
        let p = out["output"].try_extract_tensor::<f32>()?.1[0];
        let state = out["stateN"].try_extract_tensor::<f32>()?.1;
        ensure!(
            (0.0..=1.0).contains(&p) && state.len() == 256,
            "invalid Silero output"
        );
        self.ctx.copy_from_slice(&chunk[448..]);
        self.state = state.to_vec();
        Ok(p)
    }
}
#[derive(Deserialize)]
struct StateShape {
    shape: Vec<usize>,
    dtype: String,
}
type Cache = Vec<Arc<DynValue>>;
fn new_cache(spec: &[StateShape]) -> Result<Cache> {
    spec.iter()
        .map(|s| {
            ensure!(s.dtype == "float32", "unsupported ASR state");
            let n = s
                .shape
                .iter()
                .try_fold(1usize, |a, &n| a.checked_mul(n))
                .context("state shape")?;
            ensure!(n < 20_000_000, "invalid ASR state size");
            Ok(Arc::new(
                Tensor::from_array((s.shape.clone(), vec![0f32; n]))?.into_dyn(),
            ))
        })
        .collect()
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Word {
    pub text: String,
    pub start: f64,
    pub end: f64,
}
#[derive(Clone, Default)]
struct State {
    front: Cache,
    step: Cache,
    wave: Vec<f32>,
    pending: Vec<[f32; 64]>,
    samples: usize,
    tokens: Vec<(usize, usize)>,
    published: usize,
    offset: usize,
    h: Vec<f32>,
    c: Vec<f32>,
    prediction: Option<Vec<f32>>,
}
pub struct Asr {
    frontend: Session,
    encoder: Session,
    decoder: Session,
    joint: Session,
    initial: State,
    state: State,
    pieces: Vec<String>,
    features: Features,
    smart: bool,
}
fn run_cached(
    session: &mut Session,
    cache: &mut Cache,
    a: DynValue,
    b: DynValue,
) -> Result<(DynValue, DynValue)> {
    let mut args: Vec<SessionInputValue> = vec![a.into(), b.into()];
    args.extend(cache.iter().map(|v| SessionInputValue::from(v.as_ref())));
    let out = session.run(args.as_slice())?;
    let mut values = out.into_iter().map(|(_, v)| v);
    let a = values.next().context("output")?;
    let b = values.next().context("length")?;
    *cache = values.map(Arc::new).collect();
    Ok((a, b))
}
impl Asr {
    pub fn new(env: &Environment, smart: bool) -> Result<Self> {
        let dir = assets::home().join("assets/asr");
        let m: serde_json::Value = serde_json::from_slice(&fs::read(dir.join("streaming.json"))?)?;
        ensure!(
            m["future_context_ms"] == 640
                && m["frame_shift_ms"] == 40.0
                && m["subsampling_factor"] == 4,
            "unexpected GigaAM packet"
        );
        let mut step = Vec::new();
        for _ in 0..2 {
            step.push(Arc::new(Tensor::from_array(([1], vec![0i64]))?.into_dyn()));
        }
        step.extend(new_cache(&serde_json::from_value::<Vec<StateShape>>(
            m["states"].clone(),
        )?)?);
        let initial = State {
            front: new_cache(&serde_json::from_value::<Vec<StateShape>>(
                m["frontend"]["states"].clone(),
            )?)?,
            step,
            h: vec![0.; 320],
            c: vec![0.; 320],
            ..State::default()
        };
        let path = |suffix: &str| dir.join(format!("v4_rnnt_640ms_{suffix}"));
        Ok(Self {
            frontend: session(env, &path("stream_frontend.onnx"), 2)?,
            encoder: session(env, &path("stream_step.onnx"), 2)?,
            decoder: session(env, &path("e2e_decoder.onnx"), 1)?,
            joint: session(env, &path("e2e_joint.onnx"), 1)?,
            pieces: features::pieces(&path("e2e_tokenizer.model"))?,
            features: Features::open(&dir)?,
            state: initial.clone(),
            initial,
            smart,
        })
    }
    pub fn reset(&mut self) {
        self.state = self.initial.clone();
    }
    pub fn packet(&self) -> usize {
        if !self.smart {
            return 10240;
        }
        ((65 - self.state.pending.len()) * 160)
            .saturating_sub(self.state.wave.len())
            .max(1)
    }
    fn decode(&mut self, encoded: &[f32], stride: usize, count: usize) -> Result<()> {
        ensure!(
            encoded.len() == 768 * stride && count <= stride,
            "invalid GigaAM output"
        );
        let state = &mut self.state;
        let blank = self.pieces.len();
        let (mut pos, mut repeats) = (0, 0);
        while pos < count {
            if state.prediction.is_none() {
                let label = state.tokens.last().map_or(blank, |p| p.0);
                let out = self.decoder.run(ort::inputs![
                    Tensor::from_array(([1, 1], vec![label as i64]))?,
                    Tensor::from_array(([1, 1, 320], std::mem::take(&mut state.h)))?,
                    Tensor::from_array(([1, 1, 320], std::mem::take(&mut state.c)))?
                ])?;
                state.prediction = Some(out[0].try_extract_tensor::<f32>()?.1.to_vec());
                state.h = out[1].try_extract_tensor::<f32>()?.1.to_vec();
                state.c = out[2].try_extract_tensor::<f32>()?.1.to_vec();
            }
            let w = (count - pos).min(8);
            let part = encoded
                .chunks_exact(stride)
                .flat_map(|row| row[pos..pos + w].iter().copied())
                .collect::<Vec<_>>();
            let out = self.joint.run(ort::inputs![
                Tensor::from_array(([1, 768, w], part))?,
                Tensor::from_array(([1, 320, 1], state.prediction.as_ref().unwrap().clone()))?
            ])?;
            let scores = out[0].try_extract_tensor::<f32>()?.1;
            ensure!(scores.len() == w * (blank + 1), "unexpected class count");
            let first = scores
                .chunks_exact(blank + 1)
                .enumerate()
                .find_map(|(delta, row)| {
                    let label = (1..row.len()).fold(0, |a, b| if row[b] > row[a] { b } else { a });
                    (label != blank).then_some((delta, label))
                });
            if let Some((delta, label)) = first {
                pos += delta;
                repeats = if delta > 0 { 1 } else { repeats + 1 };
                state.tokens.push((label, state.offset + pos));
                state.prediction = None;
                if repeats >= 10 {
                    pos += 1;
                    repeats = 0;
                }
            } else {
                pos += w;
                repeats = 0;
            }
        }
        state.offset += count;
        Ok(())
    }
    pub fn accept(&mut self, samples: &[f32], finish: bool) -> Result<Vec<Word>> {
        let s = &mut self.state;
        s.samples += samples.len();
        self.features.append(&mut s.wave, &mut s.pending, samples);
        let count = if finish {
            s.pending.len()
        } else {
            s.pending.len() / 64 * 64
        };
        if count > 0 {
            let physical = count.div_ceil(64) * 64;
            let mut data = vec![0f32; 64 * physical];
            for (i, col) in s.pending.drain(..count).enumerate() {
                for j in 0..64 {
                    data[j * physical + i] = col[j];
                }
            }
            let (signal, len) = run_cached(
                &mut self.frontend,
                &mut s.front,
                Tensor::from_array(([1, 64, physical], data))?.into_dyn(),
                Tensor::from_array(([1], vec![count as i64]))?.into_dyn(),
            )?;
            let (enc, valid) = run_cached(&mut self.encoder, &mut s.step, signal, len)?;
            let (shape, data) = enc.try_extract_tensor::<f32>()?;
            self.decode(
                data,
                shape[2] as usize,
                valid.try_extract_tensor::<i64>()?.1[0] as usize,
            )?;
        }
        let s = &mut self.state;
        let question = self.smart
            && s.tokens
                .last()
                .is_some_and(|&(id, f)| self.pieces[id] == "?" && s.offset >= f + 4);
        let flush = finish || question;
        let stop = if flush {
            s.tokens.len()
        } else {
            s.tokens
                .iter()
                .enumerate()
                .skip(s.published)
                .rev()
                .find_map(|(i, &(id, _))| {
                    let p = &self.pieces[id];
                    if p == " " {
                        Some(i + 1)
                    } else if p.starts_with('▁') {
                        Some(i)
                    } else {
                        None
                    }
                })
                .unwrap_or(s.published)
        };
        let mut words = words(&s.tokens[s.published..stop], &self.pieces);
        s.published = stop;
        if flush {
            for w in &mut words {
                w.end = w.end.min(s.samples as f64 / 16000.);
            }
        }
        Ok(words)
    }
    pub fn hint(&self) -> Option<Word> {
        let s = &self.state;
        if s.offset < s.tokens.last()?.1 + 3 {
            return None;
        }
        for i in (s.published..s.tokens.len()).rev() {
            let p = &self.pieces[s.tokens[i].0];
            if p == " " {
                break;
            }
            if p.starts_with('▁') {
                return words(&s.tokens[i..], &self.pieces).into_iter().next();
            }
        }
        None
    }
    pub fn preview(&mut self, pcm: &[f32]) -> Result<Vec<Word>> {
        // Cache tensors are immutable ORT outputs; only token lists and tails are copied.
        let saved = self.state.clone();
        let result = self.accept(pcm, true);
        self.state = saved;
        result
    }
}

fn words(tokens: &[(usize, usize)], pieces: &[String]) -> Vec<Word> {
    let mut result = vec![];
    let mut current = None::<Word>;
    for &(id, frame) in tokens {
        let piece = &pieces[id];
        if piece.starts_with('▁') || piece == " " {
            if let Some(w) = current.take().filter(|w| !w.text.trim().is_empty()) {
                result.push(w);
            }
            if piece == " " {
                continue;
            }
        }
        let w = current.get_or_insert_with(|| Word {
            text: String::new(),
            start: frame as f64 * 0.04,
            end: 0.,
        });
        w.text.push_str(piece.strip_prefix('▁').unwrap_or(piece));
        w.end = (frame + 1) as f64 * 0.04;
    }
    if let Some(w) = current.filter(|w| !w.text.trim().is_empty()) {
        result.push(w);
    }
    result
}

mod endpoint;
mod lexicon;
mod segment;
pub mod semantic;
pub use endpoint::VadConfig;
pub use segment::{Event, PredictionMode, Segmenter, Speech};
