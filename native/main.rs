#![cfg_attr(windows, windows_subsystem = "windows")]
//! Native desktop application. No Python interpreter is needed at runtime.
mod archive;
mod assets;
mod audio;
mod config;
mod display;
mod logs;
mod mt;
#[cfg(windows)]
mod process;
#[cfg(target_os = "macos")]
#[path = "macos/process.rs"]
mod process;
mod speech;
#[cfg(windows)]
mod ui;
#[cfg(target_os = "macos")]
#[path = "ui/mac.rs"]
mod ui;
mod worker;

use anyhow::{Context, Result, bail, ensure};
use serde_json::{Value, json};
use std::{env, fs::File, io::Write, path::PathBuf};

fn verify(args: &[String]) -> Result<bool> {
    let mut file = None;
    let mut report = None;
    let mut it = args.iter();
    while let Some(option) = it.next() {
        match option.as_str() {
            "--audio" => file = Some(PathBuf::from(it.next().context("missing WAV path")?)),
            "--report" => report = Some(PathBuf::from(it.next().context("missing report path")?)),
            _ => bail!("unknown verification option"),
        }
    }
    if let Some(p) = &report {
        ensure!(!p.try_exists()?, "verification report already exists");
        ensure!(
            p.parent()
                .is_some_and(|d| d.as_os_str().is_empty() || d.is_dir()),
            "missing report folder"
        );
    }
    let samples = file.map(|path| worker::wav(&path, true)).transpose()?;
    let missing = assets::verify(|| false)
        .err()
        .map(|e| e.to_string())
        .into_iter()
        .collect::<Vec<_>>();
    let mut out =
        json!({"version":env!("CARGO_PKG_VERSION"),"ready":missing.is_empty(),"missing":missing});
    if missing.is_empty()
        && let Some(samples) = samples
    {
        let mut mt = mt::Translator::open("auto", None, false, false, &|| false)?;
        let mut seg = speech::Segmenter::new(false, &[], Default::default())?;
        let mut rows = Vec::new();
        for block in samples.chunks(512).chain([&[][..]]) {
            let events = if block.is_empty() {
                seg.flush()?
            } else {
                seg.process(block, speech::PredictionMode::Off)?
            };
            for event in events {
                if let speech::Event::Confirmed(cue) = event {
                    let zh = mt.translate(rows.len() + 1, &cue, |_| {})?;
                    rows.push(json!({"start":cue.start as f64/16000.,"end":cue.end as f64/16000.,"ru":cue.ru,"zh":zh}));
                }
            }
        }
        out["ready"] = Value::Bool(!rows.is_empty());
        out["subtitles"] = Value::Array(rows);
        out["empty_transcripts"] = seg.empty.into();
        out["translation"] = serde_json::to_value(mt.runtime())?;
    }
    let json = serde_json::to_string_pretty(&out)?;
    if let Some(p) = report {
        writeln!(File::create_new(p)?, "{json}")?;
    } else {
        println!("{json}");
    }
    Ok(out["ready"] == true)
}
fn main() {
    let args: Vec<_> = env::args().skip(1).collect();
    let command = args.first().map(String::as_str);
    let gui = matches!(command, None | Some("live-overlay" | "overlay-demo"));
    let result = match command {
        Some("--native-worker") => worker::main().map(|()| true),
        Some("--version") => {
            println!("{}", env!("CARGO_PKG_VERSION"));
            return;
        }
        Some("--help" | "-h") => {
            println!(
                "ru-zh-subtitles [live-overlay | overlay-demo | verify-install]\n\
                live-overlay [--no-auto-start] [--device N] [--glossary FILE] [--duration SEC]\n\
                [--replay WAV] [--srt-dir DIR] [--language zh|ru|en] [--translation-device auto|shared|cpu]\n\
                overlay-demo [--duration SEC] [--show-russian]\n\
                verify-install [--audio PCM16-WAV] [--report NEW-FILE]"
            );
            return;
        }
        Some("verify-install") => verify(&args[1..]),
        _ => config::Options::parse(&args)
            .and_then(ui::run)
            .map(|()| true),
    };
    match result {
        Ok(true) => {}
        Ok(false) => std::process::exit(2),
        Err(e) => {
            if gui {
                ui::error(&e.to_string());
            } else {
                eprintln!("{e:#}");
            }
            std::process::exit(2);
        }
    }
}
#[cfg(test)]
mod reference;
