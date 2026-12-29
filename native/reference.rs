//! A differential test against the previous runtime, kept out of deployed binaries.
use crate::speech::{
    Word,
    semantic::{Context, Rules},
};
use serde::Deserialize;
use std::process::Command;
type Terms = (String, String, String, Vec<(String, String)>);
type Phrase = (Vec<Word>, f64, usize, (usize, bool), usize, Option<u8>);
type Display = (String, i32, usize, Vec<Vec<String>>, usize);
#[derive(Deserialize)]
struct Reference {
    terms: Vec<Terms>,
    ru: Vec<Phrase>,
    display: Vec<Display>,
    clauses: Vec<(String, String)>,
}
#[test]
#[ignore = "requires Python with the 1.4.3 reference dependencies"]
fn parity() {
    let output =
        Command::new(std::env::var_os("REFERENCE_PYTHON").unwrap_or_else(|| "python".into()))
            .env("PYTHONPATH", "src")
            .args(["-B", "-X", "utf8", "benchmarks/native_reference.py"])
            .output()
            .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let data: Reference = serde_json::from_slice(&output.stdout).unwrap();
    let glossary =
        crate::mt::glossary::Glossary::compile(include_str!("../resources/terminology.json"), None)
            .unwrap();
    let rules = Rules::new(&glossary.phrases);
    let mut issues = Vec::new();
    println!(
        "{} terms, {} boundaries, {} layouts, {} clauses",
        data.terms.len(),
        data.ru.len(),
        data.display.len(),
        data.clauses.len()
    );
    for (s, p, expected, hints) in data.terms {
        let (source, actual) = glossary.plan(&s, &p);
        if source != expected || actual != hints {
            issues.push(format!(
                "term {s:?} {source} {actual:?} vs {expected} {hints:?}"
            ));
        }
    }
    for (words, observed, safe_end, selected, n, pred) in data.ru {
        let ctx = Context {
            elapsed: 0.,
            observed,
            safe_end,
            prefix: "",
            pauses: &[],
            minimum: 0.3,
            continued: false,
        };
        let actual = (
            rules.choose(&words, ctx),
            rules.carry(&words),
            rules.prediction(&words, true),
        );
        if actual != (selected, n, pred) {
            issues.push(format!(
                "boundary {} {actual:?} vs {selected:?} {n} {pred:?}",
                words
                    .iter()
                    .map(|s| s.text.as_str())
                    .collect::<Vec<_>>()
                    .join(" ")
            ));
        }
    }
    for (s, width, rows, lines, opening) in data.display {
        let actual = crate::display::paginate(&s, width, rows, &|s| s.chars().count() as i32)
            .into_iter()
            .map(|p| p.lines)
            .collect::<Vec<_>>();
        let end = crate::display::pages::opening(&s, 14.);
        if actual != lines || end != opening {
            issues.push(format!(
                "layout {s:?} {actual:?} {end} vs {lines:?} {opening}"
            ));
        }
    }
    for (s, expected) in data.clauses {
        let actual = crate::mt::stream::first_clause(&s).unwrap_or_default();
        if actual != expected {
            issues.push(format!("clause {s:?} {actual} vs {expected}"));
        }
    }
    assert!(
        issues.is_empty(),
        "{} mismatches, first 8: {:#?}",
        issues.len(),
        &issues[..issues.len().min(8)]
    );
}

/// Feed exactly the same checked PCM16 blocks to each implementation.
/// Each expected transcript is streamed over a pipe and discarded after use.
#[test]
#[ignore = "needs a local FLEURS manifest, installed models and reference Python"]
fn corpus() -> anyhow::Result<()> {
    use crate::speech::{Event, PredictionMode, Segmenter, Speech};
    use std::{
        io::{BufRead, BufReader},
        path::PathBuf,
        process::Stdio,
    };
    let manifest = PathBuf::from(std::env::var_os("FLEURS_MANIFEST").expect("FLEURS_MANIFEST"));
    let glossary = crate::mt::glossary::Glossary::load(None)?;
    let mut seg = Segmenter::new(true, &glossary.phrases, Default::default())?;
    let mut child =
        Command::new(std::env::var_os("REFERENCE_PYTHON").unwrap_or_else(|| "python".into()))
            .env("PYTHONPATH", "src")
            .args([
                "-B",
                "-X",
                "utf8",
                "benchmarks/native_reference.py",
                "--corpus",
            ])
            .arg(&manifest)
            .stdout(Stdio::piped())
            .spawn()?;
    let (mut count, mut matched, mut total, mut words, mut empty) = (0, 0, 0, 0, 0);
    for line in BufReader::new(child.stdout.take().unwrap()).lines() {
        let (file, expected, blank): (String, Vec<Speech>, usize) = serde_json::from_str(&line?)?;
        seg.reset_clip();
        let pcm = crate::worker::wav(&manifest.parent().unwrap().join(&file), true)?;
        let mut cues = Vec::new();
        for b in pcm.chunks(512).chain([&[][..]]) {
            let events = if b.is_empty() {
                seg.flush()?
            } else {
                seg.process(b, PredictionMode::Off)?
            };
            for e in events {
                if let Event::Confirmed(c) = e {
                    cues.push(c);
                }
            }
        }
        count += 1;
        if cues == expected && blank == seg.empty {
            matched += 1;
        } else {
            eprintln!(
                "different clip {file}: {} vs {} segments, {} vs {} blank",
                cues.len(),
                expected.len(),
                seg.empty,
                blank
            );
            for (actual, wanted) in cues.iter().zip(&expected).filter(|(a, b)| a != b).take(2) {
                eprintln!(
                    "segment {}-{} vs {}-{}: text={} continuation={} preview={}",
                    actual.start,
                    actual.end,
                    wanted.start,
                    wanted.end,
                    actual.ru == wanted.ru,
                    actual.joins_next == wanted.joins_next,
                    actual.preview == wanted.preview
                );
            }
        }
        total += cues.len();
        empty += seg.empty;
        words += cues
            .iter()
            .map(|c| c.ru.split_whitespace().count())
            .sum::<usize>();
        if count % 25 == 0 {
            println!("{matched}/{count} identical, {total} cues");
        }
    }
    assert!(child.wait()?.success() && count > 0);
    println!(
        "{matched}/{count} identical, {total} cues, {words} words, {empty} empty ASR segments"
    );
    assert_eq!(matched, count);
    Ok(())
}
