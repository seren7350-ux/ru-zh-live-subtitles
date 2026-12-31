//! The input and translation loops share a bounded scheduler. Only ordered
//! text events cross the process boundary; PCM never leaves the worker.
#[cfg(windows)]
use crate::process::hidden as worker_command;
#[cfg(target_os = "macos")]
use crate::process::worker as worker_command;
use crate::{
    assets,
    audio::Port,
    config::Session,
    mt::{Runtime, Translator},
    process::Job,
    speech::{Event, PredictionMode, Segmenter, Speech},
};
use anyhow::{Context, Result, bail, ensure};
use crossbeam_channel::{Receiver, bounded};
use serde::{Deserialize, Serialize};
use std::{
    collections::VecDeque,
    env,
    io::{self, BufRead, Write},
    path::Path,
    process::{Child, Stdio},
    sync::{
        Arc, Condvar, Mutex,
        atomic::{AtomicBool, AtomicU64, Ordering},
    },
    thread,
    time::{Duration, Instant},
};

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Stats {
    pub samples: usize,
    pub confirmed: usize,
    pub translated: usize,
    pub failed: usize,
    pub skipped: usize,
    pub predictions: usize,
    pub hits: usize,
    pub prefills: usize,
    pub audio_high: usize,
    pub queue_high: usize,
    pub empty: usize,
    pub level: f32,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum Message {
    Stage(String),
    AssetProgress(u8),
    Device(Runtime),
    Listening,
    Preview(String),
    Source(usize, Speech),
    Clause(usize, String),
    Final {
        index: usize,
        cue: Speech,
        zh: String,
        latency: f64,
    },
    Miss(usize, String),
    Meter(Stats),
    Trace(u64, String, String),
    Error(String),
    Stopped(Stats),
}
fn emit(msg: Message) {
    let mut out = io::stdout().lock();
    if serde_json::to_writer(&mut out, &msg).is_err()
        || out.write_all(b"\n").is_err()
        || out.flush().is_err()
    {
        // The parent owns the job. Loss of the pipe must also stop capture.
        std::process::exit(2);
    }
}
pub struct Worker {
    process: Child,
    _job: Job,
    rx: Receiver<Message>,
    stop_at: Option<Instant>,
    deadline: Duration,
    pub exited: bool,
    pub stopped: bool,
    report: Option<crate::logs::TraceSender>,
    serial: u64,
}
impl Worker {
    pub fn start(session: &Session) -> Result<Self> {
        let mut child = worker_command(env::current_exe()?)
            .arg("--native-worker")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()?;
        let mut setup = || -> Result<Job> {
            let job = Job::bind(&child)?;
            let stdin = child.stdin.as_mut().context("worker stdin")?;
            serde_json::to_writer(&mut *stdin, session)?;
            stdin.write_all(b"\n")?;
            stdin.flush()?;
            Ok(job)
        };
        let job = match setup() {
            Ok(job) => job,
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(e);
            }
        };
        let stdout = child.stdout.take().unwrap();
        let (tx, rx) = bounded(256);
        thread::spawn(move || {
            for line in io::BufReader::new(stdout).lines() {
                let Ok(m) = line
                    .map_err(anyhow::Error::from)
                    .and_then(|s| Ok(serde_json::from_str::<Message>(&s)?))
                else {
                    let _ = tx.send(Message::Error("transport".into()));
                    break;
                };
                if tx.send(m).is_err() {
                    break;
                }
            }
        });
        Ok(Self {
            process: child,
            _job: job,
            rx,
            stop_at: None,
            deadline: Duration::from_secs(35),
            exited: false,
            stopped: false,
            report: None,
            serial: 0,
        })
    }
    pub fn snapshot(&mut self) -> crate::logs::TraceReceiver {
        let (tx, rx) = bounded(2);
        self.serial += 1;
        if let Some(input) = self.process.stdin.as_mut()
            && writeln!(input, "trace {}", self.serial).is_ok()
        {
            self.report = Some(tx);
        }
        rx
    }
    pub fn stop(&mut self, preparing: bool, closing: bool) {
        if self.stop_at.is_none() {
            self.stop_at = Some(Instant::now());
            if let Some(mut input) = self.process.stdin.take() {
                let _ = input.write_all(b"stop\n");
            }
        }
        let seconds = if preparing {
            2
        } else if closing {
            8
        } else {
            35
        };
        self.deadline = self.deadline.min(Duration::from_secs(seconds));
    }
    pub fn events(&mut self) -> Vec<Message> {
        let mut out = vec![];
        if self.stop_at.is_some_and(|t| t.elapsed() >= self.deadline)
            && self.process.try_wait().ok().flatten().is_none()
        {
            let _ = self.process.kill();
            self.stop_at = None;
            if self.deadline.as_secs() > 2 {
                out.push(Message::Error("shutdown_timeout".into()));
            }
        }
        // Check disconnection only after draining the final SRT messages.
        for _ in 0..256 {
            match self.rx.try_recv() {
                Ok(Message::Trace(serial, role, trace)) => {
                    if serial == self.serial
                        && let Some(tx) = &self.report
                    {
                        let _ = tx.try_send((role, trace));
                    }
                }
                Ok(v) => {
                    if matches!(v, Message::Stopped(_)) {
                        self.stopped = true;
                    }
                    out.push(v);
                }
                Err(crossbeam_channel::TryRecvError::Empty) => break,
                Err(_) => {
                    if let Ok(Some(_)) = self.process.try_wait() {
                        if !self.stopped
                            && self.stop_at.is_none()
                            && self.deadline.as_secs() != 2
                            && !self.exited
                        {
                            out.push(Message::Error("worker_exit".into()));
                        }
                        self.exited = true;
                    }
                    break;
                }
            }
        }
        out
    }
}
impl Drop for Worker {
    fn drop(&mut self) {
        if !self.exited {
            let _ = self.process.kill();
            let _ = self.process.wait();
        }
    }
}
struct Candidate {
    index: usize,
    start: usize,
    ru: String,
    priority: u8,
}
enum Work {
    Translate(usize, Speech),
    Predict(Candidate),
    Poll,
}
#[derive(Default)]
struct Queue {
    ordered: VecDeque<(usize, Speech)>,
    draft: Option<Candidate>,
    closed: bool,
    stats: Stats,
    gpu: bool,
    failed: bool,
}
#[derive(Default)]
struct Shared {
    queue: Mutex<Queue>,
    wake: Condvar,
    trace: Arc<AtomicU64>,
}
impl Shared {
    fn snapshot(&self, role: &str, previous: &mut u64) {
        let n = self.trace.load(Ordering::Acquire);
        if n > *previous {
            *previous = n;
            let stack = std::backtrace::Backtrace::force_capture();
            let name = role.to_owned();
            thread::spawn(move || emit(Message::Trace(n, name, stack.to_string())));
        }
    }
    fn next(&self) -> Option<Work> {
        let mut q = self.queue.lock().unwrap();
        if q.ordered.is_empty() && q.draft.is_none() && !q.closed {
            q = self
                .wake
                .wait_timeout(q, Duration::from_millis(400))
                .unwrap()
                .0;
        }
        if let Some((i, s)) = q.ordered.pop_front() {
            return Some(Work::Translate(i, s));
        }
        if q.closed {
            return None;
        }
        Some(q.draft.take().map_or(Work::Poll, Work::Predict))
    }
    fn submit(&self, events: Vec<Event>, limit: usize) {
        for event in events {
            match event {
                Event::Preview(text) => emit(Message::Preview(text)),
                Event::ClearPrediction => self.queue.lock().unwrap().draft = None,
                Event::Predict {
                    ru,
                    start,
                    priority,
                } => {
                    let mut q = self.queue.lock().unwrap();
                    if q.ordered.is_empty()
                        && !q.closed
                        && q.draft.as_ref().is_none_or(|d| priority <= d.priority)
                    {
                        q.draft = Some(Candidate {
                            index: q.stats.confirmed + 1,
                            ru,
                            start,
                            priority,
                        });
                        self.wake.notify_one();
                    }
                }
                Event::Confirmed(s) => {
                    let mut q = self.queue.lock().unwrap();
                    q.stats.confirmed += 1;
                    let i = q.stats.confirmed;
                    // Enqueue this event before allowing the MT thread to run it.
                    emit(Message::Source(i, s.clone()));
                    q.draft = None;
                    if q.ordered.len() >= limit
                        && let Some((j, _)) = q.ordered.pop_front()
                    {
                        q.stats.skipped += 1;
                        emit(Message::Miss(j, "backlog".into()));
                    }
                    q.ordered.push_back((i, s));
                    q.stats.queue_high = q.stats.queue_high.max(q.ordered.len());
                    self.wake.notify_one();
                }
            }
        }
    }
    fn run(&self, mut mt: Translator, origin: Instant) {
        let mut runtime = mt.runtime();
        let mut last_trace = 0;
        while let Some(job) = self.next() {
            self.snapshot("translation", &mut last_trace);
            mt.poll();
            if runtime != mt.runtime() {
                runtime = mt.runtime();
                emit(Message::Device(runtime.clone()));
                self.queue.lock().unwrap().gpu = runtime.gpu();
            }
            match job {
                Work::Poll => continue,
                Work::Predict(c) => mt.predict(c.index, &c.ru, c.start),
                Work::Translate(index, cue) => {
                    let result = mt.translate(index, &cue, |text| {
                        emit(Message::Clause(index, text.into()))
                    });
                    match result {
                        Ok(zh) => {
                            let latency =
                                (origin.elapsed().as_secs_f64() - cue.end as f64 / 16000.).max(0.);
                            emit(Message::Final {
                                index,
                                cue,
                                zh,
                                latency,
                            });
                            self.queue.lock().unwrap().stats.translated += 1;
                        }
                        Err(_) => {
                            emit(Message::Miss(index, "translation".into()));
                            self.queue.lock().unwrap().stats.failed += 1;
                        }
                    }
                }
            }
            let mut q = self.queue.lock().unwrap();
            q.stats.hits = mt.hits;
            q.stats.predictions = mt.attempts;
            q.stats.prefills = mt.prefills;
            if runtime != mt.runtime() {
                runtime = mt.runtime();
                q.gpu = runtime.gpu();
                emit(Message::Device(runtime.clone()));
            }
        }
    }
}

pub fn wav(path: &Path, strict: bool) -> Result<Vec<f32>> {
    let mut input = hound::WavReader::open(path)?;
    let s = input.spec();
    ensure!(
        s.channels == 1 && s.sample_rate == 16000 && input.duration() > 0,
        "expected nonempty 16 kHz mono WAV"
    );
    let n = input.duration() as usize;
    let samples: Vec<f32> = match (s.bits_per_sample, s.sample_format) {
        (16, hound::SampleFormat::Int) => input
            .samples::<i16>()
            .map(|v| v.map(|i| i as f32 / 32768.))
            .collect::<Result<_, _>>()?,
        (32, hound::SampleFormat::Float) if !strict => {
            input.samples::<f32>().collect::<Result<_, _>>()?
        }
        _ => bail!("expected PCM16 WAV"),
    };
    ensure!(
        samples.len() == n && samples.iter().all(|v| v.abs() <= 1.),
        "invalid WAV data"
    );
    Ok(samples)
}

fn wait_until(origin: Instant, seconds: f64, stop: &AtomicBool) -> bool {
    loop {
        if stop.load(Ordering::Acquire) {
            return false;
        }
        let rem = seconds - origin.elapsed().as_secs_f64();
        if rem <= 0. {
            return true;
        }
        thread::sleep(Duration::from_secs_f64(rem.min(0.02)));
    }
}
fn capture(s: &Session, stop: &AtomicBool, shared: &Shared) -> Result<()> {
    let cancelled = || stop.load(Ordering::Acquire);
    let audio = s
        .wav
        .as_deref()
        .map(|p| wav(p, false))
        .transpose()
        .context("recording")?;
    let port = if audio.is_none() {
        Some(Port::new().context("microphone")?)
    } else {
        None
    };
    let input = port
        .as_ref()
        .map(|p| p.resolve(s.device.as_ref()).and_then(|d| p.prepare(&d)))
        .transpose()
        .context("microphone")?;
    emit(Message::Stage("assets".into()));
    assets::verify_progress(cancelled, |pct| emit(Message::AssetProgress(pct)))
        .context("assets")?;
    emit(Message::Stage("mt".into()));
    let smart = s.captions.smart_segments;
    let mt = Translator::open(
        &s.mode,
        s.glossary.as_deref(),
        smart,
        smart && s.captions.pretranslate,
        &cancelled,
    )
    .context("translator")?;
    shared.queue.lock().unwrap().gpu = mt.runtime().gpu();
    emit(Message::Device(mt.runtime()));
    if cancelled() {
        return Ok(());
    }
    emit(Message::Stage("asr".into()));
    let mut seg =
        Segmenter::new(smart, if smart { mt.terms() } else { &[] }, s.vad).context("recognizer")?;
    if cancelled() {
        return Ok(());
    }
    let mut mic = input
        .map(|i| i.start(s.audio_queue))
        .transpose()
        .context("microphone")?;
    let origin = Instant::now();
    emit(Message::Listening);
    thread::scope(|scope| {
        let handle = scope.spawn(move || {
            if std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| shared.run(mt, origin)))
                .is_err()
            {
                shared
                    .queue
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .failed = true;
            }
        });
        let mut last_trace = 0;
        let mut samples = 0;
        let mut last = Instant::now();
        let mut meter = Instant::now();
        let mut level = 0f32;
        let result = (|| -> Result<()> {
            loop {
                if cancelled() || s.duration > 0. && origin.elapsed().as_secs_f64() >= s.duration {
                    break;
                }
                shared.snapshot("recognition", &mut last_trace);
                let raw;
                let block = if let Some(wav) = &audio {
                    if samples >= wav.len() {
                        break;
                    }
                    let next = wav.len().min(samples + 512);
                    if !wait_until(origin, next as f64 / 16000., stop) {
                        break;
                    }
                    &wav[samples..next]
                } else {
                    let capture = mic.as_ref().unwrap();
                    capture.check().context("capture")?;
                    match capture.rx.recv_timeout(Duration::from_millis(50)) {
                        Ok(b) => {
                            raw = b;
                            last = Instant::now();
                        }
                        Err(_) if last.elapsed() < Duration::from_secs(10) => continue,
                        Err(_) => bail!("stalled"),
                    }
                    &raw[..]
                };
                let mode = {
                    let mut q = shared.queue.lock().unwrap();
                    ensure!(!q.failed, "translator");
                    if let Some(m) = mic.as_ref() {
                        q.stats.audio_high = q.stats.audio_high.max(m.rx.len() + 1);
                    }
                    if !s.captions.pretranslate {
                        PredictionMode::Off
                    } else if q.gpu {
                        PredictionMode::Gpu
                    } else {
                        PredictionMode::Prefill
                    }
                };
                level = level
                    .max((block.iter().map(|v| v * v).sum::<f32>() / block.len() as f32).sqrt());
                let events = seg.process(block, mode).context("recognizer")?;
                shared.submit(events, s.mt_queue);
                samples += block.len();
                if meter.elapsed() >= Duration::from_millis(130) {
                    let mut q = shared.queue.lock().unwrap();
                    q.stats.level = level;
                    q.stats.samples = samples;
                    emit(Message::Meter(q.stats.clone()));
                    level = 0.;
                    meter = Instant::now();
                }
            }
            Ok(())
        })();
        if let Some(m) = &mut mic {
            m.stop();
            // Drain only contiguous, already captured samples; never capture
            // more audio while waiting for the last translations.
            if result.is_ok() {
                while let Ok(block) = m.rx.try_recv() {
                    let Ok(events) = seg.process(&block, PredictionMode::Off) else {
                        break;
                    };
                    shared.submit(events, s.mt_queue);
                    samples += block.len();
                }
            }
        }
        let last = seg.flush().context("recognizer");
        if let Ok(events) = &last {
            for e in events {
                if let Event::Confirmed(speech) = e {
                    shared.submit(vec![Event::Confirmed(speech.clone())], s.mt_queue);
                }
            }
        }
        {
            let mut q = shared.queue.lock().unwrap();
            q.stats.empty = seg.empty;
            q.stats.samples = samples;
            q.stats.level = 0.;
            q.draft = None;
            q.closed = true;
            shared.wake.notify_one();
        }
        handle.join().map_err(|_| anyhow::anyhow!("translator"))?;
        result?;
        last?;
        ensure!(!shared.queue.lock().unwrap().failed, "translator");
        Ok(())
    })
}

fn demo(s: &Session, stop: &AtomicBool, shared: &Shared) {
    let lines = [
        (
            "Сегодня мы изучим линейные операторы.",
            "今天我们来学习线性算子。",
        ),
        (
            "Пусть V — векторное пространство над полем действительных чисел.",
            "设 V 是实数域上的一个向量空间。",
        ),
        (
            "Линейный оператор сохраняет сложение векторов и умножение на скаляр.",
            "线性算子保持向量的加法，也保持向量与标量的乘法。",
        ),
        (
            "Рассмотрим, как это работает на примере.",
            "我们用一个例子来看看它是怎样工作的。",
        ),
    ];
    emit(Message::Listening);
    let start = Instant::now();
    for (n, (ru, zh)) in lines.iter().cycle().enumerate() {
        let at = n as f64 * 3.8;
        if s.duration > 0. && at >= s.duration {
            wait_until(start, s.duration, stop);
            break;
        }
        if !wait_until(start, at, stop) {
            break;
        }
        let cue = Speech {
            ru: ru.to_string(),
            start: n * 60800,
            end: (n + 1) * 60800,
            forced: false,
            preview: String::new(),
            joins_next: false,
        };
        emit(Message::Source(n + 1, cue.clone()));
        emit(Message::Final {
            index: n + 1,
            cue,
            zh: zh.to_string(),
            latency: 0.,
        });
        let mut q = shared.queue.lock().unwrap();
        q.stats.translated = n + 1;
        q.stats.confirmed = n + 1;
        q.stats.samples = (n + 1) * 60800;
        emit(Message::Meter(q.stats.clone()));
    }
}
pub fn main() -> Result<()> {
    let mut input = String::new();
    io::stdin().read_line(&mut input)?;
    let mut session: Session = serde_json::from_str(&input)?;
    session.vad.validate()?;
    ensure!(
        (16..=2000).contains(&session.audio_queue) && (1..=32).contains(&session.mt_queue),
        "invalid queue"
    );
    let stop = Arc::new(AtomicBool::new(false));
    let signal = stop.clone();
    let shared = Shared::default();
    let trace = shared.trace.clone();
    thread::spawn(move || {
        for line in io::stdin().lock().lines() {
            let Ok(command) = line else { break };
            if let Some(n) = command
                .strip_prefix("trace ")
                .and_then(|s| s.parse::<u64>().ok())
            {
                trace.store(n, Ordering::Release);
            } else {
                break;
            }
        }
        signal.store(true, Ordering::Release);
    });
    if session.demo {
        demo(&session, &stop, &shared);
    } else if let Err(e) = capture(&session, &stop, &shared)
        && !stop.load(Ordering::Acquire)
    {
        // Never forward stack messages containing a transcript or a model prompt.
        emit(Message::Error(e.to_string()));
    }
    emit(Message::Stopped(shared.queue.lock().unwrap().stats.clone()));
    Ok(())
}
