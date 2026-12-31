//! Portable model data and platform-specific native runtime paths.
use anyhow::{Context, Result, ensure};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{
    collections::HashSet,
    env,
    fs::{self, File},
    io::Read,
    path::{Path, PathBuf},
};

pub fn home() -> PathBuf {
    env::var_os("RU_ZH_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            let exe = env::current_exe().expect("executable path");
            let dir = exe.parent().unwrap();
            #[cfg(target_os = "macos")]
            if dir.ends_with("Contents/MacOS") {
                return dir.parent().unwrap().join("Resources");
            }
            dir.to_owned()
        })
}
#[cfg(target_os = "macos")]
pub fn user_home() -> PathBuf {
    env::home_dir().expect("macOS user home")
}
pub fn data() -> PathBuf {
    env::var_os("RU_ZH_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            #[cfg(windows)]
            let base = PathBuf::from(env::var_os("LOCALAPPDATA").unwrap_or_default());
            #[cfg(target_os = "macos")]
            let base = user_home().join("Library/Application Support");
            base.join("ru-zh-live-subtitles")
        })
}
pub fn subtitles() -> PathBuf {
    env::var_os("RU_ZH_SUBTITLES")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            #[cfg(windows)]
            let base = PathBuf::from(env::var_os("USERPROFILE").unwrap_or_default());
            #[cfg(target_os = "macos")]
            let base = user_home();
            base.join("ru-zh-live-subtitles/subtitles")
        })
}
#[cfg(target_os = "macos")]
fn bundle_dir(folder: &str) -> PathBuf {
    let base = home();
    if base.ends_with("Contents/Resources") {
        base.parent().unwrap().join(folder)
    } else {
        base.join(folder)
    }
}
#[cfg(target_os = "macos")]
pub fn ort_dll() -> PathBuf {
    bundle_dir("Frameworks").join("libonnxruntime.dylib")
}
#[cfg(target_os = "macos")]
pub fn audio_dll() -> PathBuf {
    bundle_dir("Frameworks").join("libportaudio.dylib")
}
#[cfg(target_os = "macos")]
pub fn llama_exe() -> PathBuf {
    bundle_dir("Frameworks").join("llama-server")
}
#[cfg(windows)]
pub fn llama_exe() -> PathBuf {
    home().join("assets/llama/llama-server.exe")
}

#[cfg(windows)]
pub fn ort_dll() -> PathBuf {
    let root = home();
    let bundled = root.join("runtime/onnxruntime.dll");
    if bundled.is_file() {
        bundled
    } else {
        root.join("runtime/onnxruntime/capi/onnxruntime.dll")
    }
}
#[cfg(windows)]
pub fn audio_dll() -> PathBuf {
    let root = home();
    let bundled = root.join("runtime/libportaudio64bit.dll");
    if bundled.is_file() {
        bundled
    } else {
        root.join("runtime/_sounddevice_data/portaudio-binaries/libportaudio64bit.dll")
    }
}
#[derive(Deserialize)]
struct Manifest {
    format: u32,
    files: Vec<Entry>,
}
#[derive(Deserialize)]
struct Entry {
    path: String,
    bytes: u64,
    sha256: String,
}
#[cfg(windows)]
pub fn sha256(path: &Path, cancelled: impl Fn() -> bool) -> Result<String> {
    hash_file(path, cancelled, |_| {})
}

fn hash_file(
    path: &Path,
    cancelled: impl Fn() -> bool,
    mut on_bytes: impl FnMut(usize),
) -> Result<String> {
    let mut f = File::open(path)?;
    let mut buf = vec![0u8; 1024 * 1024];
    let mut hash = Sha256::new();
    loop {
        ensure!(!cancelled(), "Cancelled");
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hash.update(&buf[..n]);
        on_bytes(n);
    }
    Ok(format!("{:x}", hash.finalize()))
}
pub fn verify(cancelled: impl Fn() -> bool) -> Result<()> {
    verify_progress(cancelled, |_| {})
}

/// Only advertise 100% once every digest and required runtime check passed.
/// Progress is measured in bytes so that large GGUF/ONNX files advance visibly.
pub fn verify_progress(cancelled: impl Fn() -> bool, mut report: impl FnMut(u8)) -> Result<()> {
    let root = home().join("assets").canonicalize().context("assets/")?;
    let manifest: Manifest = serde_json::from_slice(&fs::read(root.join("manifest.json"))?)?;
    ensure!(manifest.format == 1, "unsupported asset manifest");
    let total: u128 = manifest
        .files
        .iter()
        .map(|entry| u128::from(entry.bytes))
        .sum();
    ensure!(total > 0, "empty asset manifest");
    let (mut bytes, mut last) = (0u128, 0u8);
    let mut advance = |n: usize| {
        bytes += n as u128;
        let pct = (bytes * 100 / total).min(99) as u8;
        if pct > last {
            last = pct;
            report(pct);
        }
    };
    let mut seen = HashSet::new();
    for entry in manifest.files {
        let name = entry.path;
        ensure!(
            !name.contains(['\\', ':'])
                && !name.split('/').any(|s| matches!(s, "" | "." | ".."))
                && seen.insert(name.to_lowercase())
                && entry.bytes > 0,
            "invalid entry: {name}"
        );
        let p = root
            .join(&name)
            .canonicalize()
            .with_context(|| name.clone())?;
        ensure!(
            p.starts_with(&root)
                && p.is_file()
                && p.metadata()?.len() == entry.bytes
                && hash_file(&p, &cancelled, &mut advance)? == entry.sha256,
            "damaged asset: {name}"
        );
    }
    for name in [
        "asr/streaming.json",
        "asr/features.npz",
        "asr/v4_rnnt_640ms_stream_step.onnx",
        "asr/v4_rnnt_640ms_stream_frontend.onnx",
        "asr/v4_rnnt_640ms_e2e_decoder.onnx",
        "asr/v4_rnnt_640ms_e2e_joint.onnx",
        "asr/v4_rnnt_640ms_e2e_tokenizer.model",
        "vad/silero_vad.onnx",
        "mt/Hy-MT3-1.8B-Q8_0.gguf",
        #[cfg(windows)]
        "llama/llama-server.exe",
        #[cfg(windows)]
        "llama/llama-server-impl.dll",
        #[cfg(windows)]
        "llama/ggml-cpu-x64.dll",
        #[cfg(windows)]
        "llama/llama-common.dll",
        #[cfg(windows)]
        "llama/llama.dll",
        #[cfg(windows)]
        "llama/mtmd.dll",
        #[cfg(windows)]
        "llama/ggml.dll",
        #[cfg(windows)]
        "llama/ggml-base.dll",
        #[cfg(windows)]
        "llama/libomp.dll",
        "terminology.json",
    ] {
        ensure!(seen.contains(&name.to_lowercase()), "missing {name}");
    }
    ensure!(llama_exe().is_file(), "missing llama.cpp server");
    ensure!(
        ort_dll().is_file() && audio_dll().is_file(),
        "missing ONNX Runtime or PortAudio"
    );
    report(100);
    Ok(())
}
