use super::stream;
use crate::{
    assets,
    process::{self, Job},
};
use anyhow::{Context, Result, bail, ensure};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{
    env,
    io::{BufRead, BufReader, Read},
    net::TcpListener,
    process::{Child, Command, Stdio},
    sync::{LazyLock, mpsc},
    thread,
    time::{Duration, Instant},
};

#[cfg(windows)]
const GPU_HASH: &str = "4df64a5f260cf98879faacd521078a29e834537048e01784d6a91fbfc101a741";
pub const MODEL: &str = "Hy-MT3-1.8B-Q8_0.gguf";
#[derive(Clone, Default, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Runtime {
    pub device: String,
    pub name: String,
    pub gpu_layers: usize,
    pub total_layers: usize,
    pub reason: Option<String>,
}
impl Runtime {
    pub fn gpu(&self) -> bool {
        (self.device.starts_with("Vulkan") || self.device.starts_with("MTL"))
            && self.gpu_layers > 0
            && self.gpu_layers <= self.total_layers
    }
    fn cpu(reason: &str) -> Self {
        Self {
            device: "cpu".into(),
            reason: Some(reason.into()),
            ..Self::default()
        }
    }
}
#[derive(Debug)]
struct Adapter {
    device: String,
    name: String,
    free: usize,
    shared: Option<bool>,
}
fn adapters(stdout: &str, stderr: &str, mode: &str) -> Result<Adapter, &'static str> {
    static DEVICE: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^\s*((?:Vulkan|MTL)[0-9]+):\s+(.+?) \(([0-9]+) MiB, ([0-9]+) MiB free\)\s*$")
            .unwrap()
    });
    static MEM: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"ggml_vulkan:\s+([0-9]+) = (.+?) \| uma: ([01])\b").unwrap());
    let mut list = Vec::new();
    for row in stdout.lines() {
        let Some(c) = DEVICE.captures(row) else {
            continue;
        };
        let name = c[2].to_owned();
        let shared = if c[1].starts_with("MTL") {
            Some(true)
        } else {
            MEM.captures_iter(stderr)
                .find(|s| {
                    format!("Vulkan{}", &s[1]) == c[1]
                        && (s[2] == name || s[2].starts_with(&format!("{name} (")))
                })
                .map(|s| &s[3] == "1")
        };
        let free = c[4]
            .parse::<usize>()
            .unwrap_or_default()
            .min(c[3].parse().unwrap_or_default());
        list.push(Adapter {
            device: c[1].to_owned(),
            name,
            shared,
            free,
        });
    }
    let miss = if mode == "auto" && list.iter().any(|a| a.shared == Some(true)) {
        "shared_only"
    } else {
        "no_device"
    };
    let best = list
        .into_iter()
        .filter(|a| {
            if a.device.starts_with("MTL") {
                cfg!(target_os = "macos") && matches!(mode, "shared" | "auto")
            } else if mode.starts_with("Vulkan") {
                a.device == mode
            } else {
                a.shared == Some(mode == "shared")
            }
        })
        .max_by_key(|a| a.free)
        .ok_or(miss)?;
    if best.free < 3072 {
        Err("low_memory")
    } else {
        Ok(best)
    }
}
fn command(gpu: bool) -> Command {
    let exe = assets::llama_exe();
    let mut cmd = process::hidden(&exe);
    cmd.stdin(Stdio::null())
        .current_dir(exe.parent().expect("llama server parent"));
    #[cfg(windows)]
    let root = assets::home();
    // The packaged MSVC runtime is next to the GUI. llama-server lives two
    // directories below it and must also start on a clean offline machine.
    #[cfg(windows)]
    if let Ok(path) = env::join_paths(
        std::iter::once(root.clone())
            .chain(env::split_paths(&env::var_os("PATH").unwrap_or_default())),
    ) {
        cmd.env("PATH", path);
    }
    for (k, _) in env::vars_os() {
        let upper = k.to_string_lossy().to_ascii_uppercase();
        if upper.starts_with("LLAMA_ARG_")
            || matches!(
                upper.as_str(),
                "GGML_BACKEND_PATH" | "LLAMA_API_KEY" | "HF_TOKEN" | "HUGGING_FACE_HUB_TOKEN"
            )
        {
            cmd.env_remove(k);
        }
    }
    #[cfg(target_os = "macos")]
    let _ = gpu;
    #[cfg(windows)]
    if gpu {
        cmd.env(
            "GGML_BACKEND_PATH",
            root.join("accelerators/ggml-vulkan.dll"),
        );
    }
    cmd
}
fn probe(mode: &str) -> Result<Adapter, &'static str> {
    if mode == "cpu" {
        return Err("cpu");
    }
    #[cfg(windows)]
    {
        let dll = assets::home().join("accelerators/ggml-vulkan.dll");
        if !dll.is_file() {
            return Err("no_plugin");
        }
        if assets::sha256(&dll, || false).as_deref().ok() != Some(GPU_HASH) {
            return Err("invalid_plugin");
        }
    }
    let mut p = command(true)
        .args(["--verbose", "--list-devices"])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|_| "probe_failed")?;
    let drain = |mut stream: Box<dyn Read + Send>| {
        thread::spawn(move || {
            let mut buf = Vec::new();
            let _ = stream.by_ref().take(2_000_000).read_to_end(&mut buf);
            String::from_utf8_lossy(&buf).into_owned()
        })
    };
    let out = drain(Box::new(p.stdout.take().unwrap()));
    let err = drain(Box::new(p.stderr.take().unwrap()));
    let start = Instant::now();
    loop {
        match p.try_wait() {
            Ok(Some(code)) if code.success() => break,
            Ok(None) if start.elapsed() < Duration::from_secs(8) => {
                thread::sleep(Duration::from_millis(40))
            }
            _ => {
                let _ = p.kill();
                let _ = p.wait();
                return Err("probe_failed");
            }
        }
    }
    adapters(
        &out.join().unwrap_or_default(),
        &err.join().unwrap_or_default(),
        mode,
    )
}
fn placement(stderr: impl Read + Send + 'static, adapter: Adapter) -> mpsc::Receiver<Runtime> {
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let layers = Regex::new(r"load_tensors:\s+offloaded (\d+)/(\d+) layers to GPU\b").unwrap();
        let buffer =
            Regex::new(r"load_tensors:\s+((?:Vulkan|MTL)\d+)(?:_Private|_Mapped)? model buffer size\s*=\s*([\d.]+) MiB")
                .unwrap();
        let (mut n, mut total, mut matched) = (0, 0, false);
        let mut stream = BufReader::new(stderr);
        let mut line = Vec::new();
        loop {
            line.clear();
            if stream
                .by_ref()
                .take(4096)
                .read_until(b'\n', &mut line)
                .unwrap_or(0)
                == 0
            {
                break;
            }
            let line = String::from_utf8_lossy(&line);
            if let Some(c) = layers.captures(&line) {
                n = c[1].parse().unwrap_or_default();
                total = c[2].parse().unwrap_or_default();
            }
            if let Some(c) = buffer.captures(&line) {
                matched = c[1] == adapter.device && c[2].parse::<f64>().unwrap_or(0.) > 0.;
            }
            if matched && n > 0 && n <= total {
                let _ = tx.send(Runtime {
                    device: adapter.device,
                    name: adapter.name,
                    gpu_layers: n,
                    total_layers: total,
                    reason: None,
                });
                break;
            }
        }
        // Keep draining so logging cannot block inference. Never retain prompts.
        drop(tx);
        let _ = std::io::copy(&mut stream, &mut std::io::sink());
    });
    rx
}
fn agent(seconds: u64) -> ureq::Agent {
    ureq::Agent::config_builder()
        .proxy(None)
        .max_redirects(0)
        .timeout_global(Some(Duration::from_secs(seconds)))
        .build()
        .into()
}
pub struct Server {
    pub runtime: Runtime,
    child: Child,
    _job: Option<Job>,
    url: String,
    key: String,
}
impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
impl Server {
    pub fn launch(mode: &str, cache: bool, cancel: &dyn Fn() -> bool) -> Result<Self> {
        let target = probe(mode);
        if let Ok(adapter) = target {
            match Self::start(Some(adapter), false, "", cancel) {
                Ok(s) => return Ok(s),
                Err(e) => {
                    ensure!(!cancel(), "cancelled");
                    let reason = if e.to_string() == "GPU placement unconfirmed" {
                        "unconfirmed"
                    } else {
                        "start_failed"
                    };
                    return Self::start(None, cache, reason, cancel);
                }
            }
        }
        Self::start(None, cache, target.unwrap_err(), cancel)
    }
    pub fn cpu(cache: bool, cancel: &dyn Fn() -> bool) -> Result<Self> {
        Self::start(None, cache, "disconnected", cancel)
    }
    fn start(
        adapter: Option<Adapter>,
        cache: bool,
        reason: &str,
        cancel: &dyn Fn() -> bool,
    ) -> Result<Self> {
        ensure!(!cancel(), "cancelled");
        let port = TcpListener::bind(("127.0.0.1", 0))?.local_addr()?.port();
        let key = process::nonce()?;
        let mut cmd = command(adapter.is_some());
        cmd.env("LLAMA_API_KEY", &key)
            .arg("--model")
            .arg(assets::home().join("assets/mt").join(MODEL))
            .args([
                "--host",
                "127.0.0.1",
                "--port",
                &port.to_string(),
                "--offline",
            ]);
        let available = thread::available_parallelism().map_or(4, usize::from);
        let mut threads = if available >= 16 {
            8
        } else {
            available.clamp(1, 4)
        };
        if let Some(a) = &adapter {
            if a.shared == Some(false) && env::var_os("GGML_VK_KEEPALIVE").is_none() {
                cmd.env("GGML_VK_KEEPALIVE", "1");
            }
            cmd.args([
                "-ngl",
                "all",
                "--device",
                &a.device,
                "--poll",
                "0",
                "--load-mode",
                "none",
                "--verbosity",
                "4",
                "--log-colors",
                "off",
            ]);
            cmd.stderr(Stdio::piped());
            threads = 1;
        } else {
            cmd.args(["-ngl", "0", "--device", "none"])
                .stderr(Stdio::null());
            if cache {
                cmd.arg("--kv-unified");
            }
        }
        let n = threads.to_string();
        let mut child = cmd
            .args([
                "--threads",
                &n,
                "--threads-batch",
                &n,
                "--cache-ram",
                if cache { "24" } else { "0" },
                "--parallel",
                "1",
                "--ctx-size",
                "2048",
                "--jinja",
                "--no-webui",
            ])
            .stdout(Stdio::null())
            .spawn()
            .context("start llama.cpp")?;
        let job = Job::bind(&child).ok();
        let rx = adapter.map(|a| placement(child.stderr.take().unwrap(), a));
        let mut s = Self {
            runtime: Runtime::cpu(reason),
            child,
            _job: job,
            url: format!("http://127.0.0.1:{port}"),
            key,
        };
        let start = Instant::now();
        while start.elapsed() < Duration::from_secs(90) {
            ensure!(!cancel(), "cancelled");
            ensure!(s.alive(), "translation process exited during start");
            if let Ok(mut res) = agent(1)
                .get(format!("{}/health", s.url))
                .header("Authorization", format!("Bearer {}", s.key))
                .call()
                && res
                    .body_mut()
                    .read_json::<Value>()
                    .is_ok_and(|v| v["status"] == "ok")
            {
                if let Some(rx) = rx {
                    s.runtime = rx
                        .recv_timeout(Duration::from_secs(1))
                        .context("GPU placement unconfirmed")?;
                }
                return Ok(s);
            }
            thread::sleep(Duration::from_millis(100));
        }
        bail!("translation startup timed out")
    }
    pub fn alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }
    pub fn request(
        &self,
        payload: &Value,
        timeout: u64,
        observe: Option<&mut dyn FnMut(&str)>,
    ) -> Result<(String, bool)> {
        let mut payload = payload.clone();
        if observe.is_some() {
            payload["stream"] = true.into();
        }
        let mut res = agent(timeout)
            .post(format!("{}/v1/chat/completions", self.url))
            .header("Authorization", format!("Bearer {}", self.key))
            .send_json(&payload)?;
        if let Some(obs) = observe {
            return stream::decode(
                BufReader::new(res.body_mut().as_reader().take(4_000_000)),
                obs,
            );
        }
        let v: Value = res.body_mut().read_json()?;
        let choice = &v["choices"][0];
        stream::complete(
            choice["message"]["content"]
                .as_str()
                .context("empty completion")?,
            choice["finish_reason"].as_str().unwrap_or(""),
        )
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    #[cfg(target_os = "macos")]
    fn metal_needs_confirmed_offload_and_a_matching_buffer() {
        let list = "Available devices:\n  MTL0: Apple M2 (8192 MiB, 6144 MiB free)";
        let a = adapters(list, "", "auto").unwrap();
        let sample = b"load_tensors: offloaded 25/25 layers to GPU\nload_tensors: MTL0 model buffer size = 1734.18 MiB\n";
        assert!(placement(&sample[..], a).recv().unwrap().gpu());
        assert!(
            placement(&sample[..45], adapters(list, "", "auto").unwrap())
                .recv()
                .is_err()
        );
    }
    #[test]
    fn adapter_guards() {
        let out = "Vulkan0: Discrete (6000 MiB, 4020 MiB free)\nVulkan1: Shared (8100 MiB, 8040 MiB free)";
        let err = "ggml_vulkan: 0 = Discrete | uma: 0\nggml_vulkan: 1 = Shared | uma: 1";
        assert_eq!(adapters(out, err, "auto").unwrap().device, "Vulkan0");
        assert_eq!(adapters(out, err, "shared").unwrap().device, "Vulkan1");
        assert_eq!(adapters(out, "", "auto").unwrap_err(), "no_device");
        assert_eq!(
            adapters(&out.replace("4020", "3000"), err, "auto").unwrap_err(),
            "low_memory"
        );
    }
}
