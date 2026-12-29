//! Files shared with the existing five offline model packs.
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
            env::current_exe()
                .expect("executable path")
                .parent()
                .unwrap()
                .to_owned()
        })
}
pub fn data() -> PathBuf {
    env::var_os("RU_ZH_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from(env::var_os("LOCALAPPDATA").unwrap_or_default())
                .join("ru-zh-live-subtitles")
        })
}
pub fn subtitles() -> PathBuf {
    env::var_os("RU_ZH_SUBTITLES")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from(env::var_os("USERPROFILE").unwrap_or_default())
                .join("ru-zh-live-subtitles/subtitles")
        })
}
pub fn ort_dll() -> PathBuf {
    let root = home();
    let bundled = root.join("runtime/onnxruntime.dll");
    if bundled.is_file() {
        bundled
    } else {
        root.join("runtime/onnxruntime/capi/onnxruntime.dll")
    }
}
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
pub fn sha256(path: &Path, cancelled: impl Fn() -> bool) -> Result<String> {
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
    }
    Ok(format!("{:x}", hash.finalize()))
}
pub fn verify(cancelled: impl Fn() -> bool) -> Result<()> {
    let root = home().join("assets").canonicalize().context("assets/")?;
    let manifest: Manifest = serde_json::from_slice(&fs::read(root.join("manifest.json"))?)?;
    ensure!(manifest.format == 1, "unsupported asset manifest");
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
                && sha256(&p, &cancelled)? == entry.sha256,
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
        "llama/llama-server.exe",
        "llama/llama-server-impl.dll",
        "llama/ggml-cpu-x64.dll",
        "llama/llama-common.dll",
        "llama/llama.dll",
        "llama/mtmd.dll",
        "llama/ggml.dll",
        "llama/ggml-base.dll",
        "llama/libomp.dll",
        "terminology.json",
    ] {
        ensure!(seen.contains(&name.to_lowercase()), "missing {name}");
    }
    ensure!(
        ort_dll().is_file() && audio_dll().is_file(),
        "missing ONNX Runtime or PortAudio"
    );
    Ok(())
}
