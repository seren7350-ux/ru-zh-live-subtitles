//! No transcript, model response or authorization header goes into the log.
//! Export is user initiated. Log and SRT names remain compatible with 1.4.3.
use crate::{assets, process};
use anyhow::Result;
#[cfg(windows)]
use anyhow::bail;
use chrono::{Local, NaiveDate, NaiveDateTime};
use regex::bytes::Regex;
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    fs::{self, File, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    sync::Mutex,
};
#[cfg(windows)]
use std::{ffi::OsString, os::windows::ffi::OsStringExt};
#[cfg(windows)]
use windows_sys::Win32::{
    System::Com::CoTaskMemFree,
    UI::Shell::{FOLDERID_Downloads, SHGetKnownFolderPath},
};
use zip::{ZipWriter, write::SimpleFileOptions};

pub fn log(session: &str, event: &str) {
    static LOCK: Mutex<()> = Mutex::new(());
    let Ok(_guard) = LOCK.lock() else { return };
    let dir = assets::data().join("logs");
    if fs::create_dir_all(&dir).is_err() {
        return;
    }
    let path = dir.join("application.log");
    if path.metadata().is_ok_and(|m| m.len() >= 1_048_576) {
        let _ = fs::rename(dir.join("application.log.1"), dir.join("application.log.2"));
        let _ = fs::rename(&path, dir.join("application.log.1"));
    }
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(&path) {
        let prefix = if session.is_empty() {
            String::new()
        } else {
            format!(" session={session}")
        };
        let _ = writeln!(
            f,
            "{} INFO pid={}{prefix} {event}",
            Local::now().format("%Y-%m-%d %H:%M:%S,%3f"),
            std::process::id()
        );
    }
}
fn downloads() -> Result<PathBuf> {
    if let Some(path) = std::env::var_os("RU_ZH_DOWNLOADS") {
        return Ok(path.into());
    }
    default_downloads()
}
#[cfg(target_os = "macos")]
fn default_downloads() -> Result<PathBuf> {
    Ok(assets::user_home().join("Downloads"))
}
#[cfg(windows)]
fn default_downloads() -> Result<PathBuf> {
    let mut p = std::ptr::null_mut();
    // SAFETY: on success the Shell returns a nul-terminated UTF-16 string
    // allocated with CoTaskMemAlloc, which is freed after copying.
    unsafe {
        let status = SHGetKnownFolderPath(&FOLDERID_Downloads, 0, std::ptr::null_mut(), &mut p);
        if status != 0 || p.is_null() {
            if !p.is_null() {
                CoTaskMemFree(p.cast());
            }
            bail!("Downloads unavailable");
        }
        let mut n = 0;
        while *p.add(n) != 0 {
            n += 1;
        }
        let path = OsString::from_wide(std::slice::from_raw_parts(p, n));
        CoTaskMemFree(p.cast());
        Ok(path.into())
    }
}
type Files = BTreeMap<String, Vec<u8>>;
#[derive(Default)]
struct Recording {
    start: NaiveDateTime,
    logs: Files,
    files: Files,
}
type Items = BTreeMap<String, Recording>;
fn append(files: &mut Files, name: &str, row: &[u8]) {
    files.entry(name.into()).or_default().extend_from_slice(row);
}
fn regular_entries(dir: &Path, missing: &mut Vec<String>) -> Vec<(String, PathBuf)> {
    let mut result = vec![];
    if !dir.exists() || dir.is_symlink() {
        return result;
    }
    if let Ok(entries) = fs::read_dir(dir) {
        for f in entries.flatten() {
            if f.file_type().is_ok_and(|t| t.is_file()) {
                result.push((f.file_name().to_string_lossy().into_owned(), f.path()));
            }
        }
    } else {
        missing.push(
            dir.file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned(),
        );
    }
    result
}
fn collect(
    dir: &Path,
    logs: &Path,
    day: NaiveDate,
    missing: &mut Vec<String>,
) -> Result<(Items, Files)> {
    let mut captions = Items::new();
    let mut general = Files::new();
    let mut sessions = Items::new();
    let srt = regex::Regex::new(r"^subtitles-(\d{8}-\d{6})-([0-9a-f]{32})\.srt$")?;
    for prefix in ["", "russian/"] {
        if dir.is_symlink() {
            continue;
        }
        for (name, path) in regular_entries(&dir.join(prefix), missing) {
            let Some(c) = srt.captures(&name) else {
                continue;
            };
            if !c[1].starts_with(&day.format("%Y%m%d-").to_string()) {
                continue;
            }
            let Ok(start) = NaiveDateTime::parse_from_str(&c[1], "%Y%m%d-%H%M%S") else {
                missing.push(name);
                continue;
            };
            let item = captions
                .entry(c[2].to_string())
                .or_insert_with(|| Recording {
                    start,
                    ..Default::default()
                });
            match fs::read(path) {
                Ok(bytes) => {
                    if !bytes.is_empty() {
                        item.files.insert(format!("{prefix}{name}"), bytes);
                    }
                }
                Err(_) => missing.push(name),
            }
        }
    }
    let valid = regex::Regex::new(
        r"^(?:application|demo|(?:launcher|worker|fault-gui|fault-worker)-[0-9]+)\.log(?:\.[12])?$",
    )?;
    let header = Regex::new(r"(?m)^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:[,.]\d+)? ")?;
    let sid = Regex::new(r"\bsession=([0-9a-f]{32})\b")?;
    let pid = Regex::new(r"\bpid=(\d+)\b")?;
    let mut active = HashMap::new();
    let mut pending = HashMap::<String, (String, Vec<u8>)>::new();
    let mut ids = HashMap::<String, HashSet<String>>::new();
    let mut faults = vec![];
    let mut files = regular_entries(logs, missing);
    files.retain(|(n, _)| valid.is_match(n));
    files.sort_by_key(|(n, _)| {
        (
            n.split(".log").next().unwrap().to_string(),
            std::cmp::Reverse(n.clone()),
        )
    });
    let today = day.to_string();
    for (name, path) in files {
        let Ok(data) = fs::read(&path) else {
            missing.push(name);
            continue;
        };
        let headers = header.captures_iter(&data).collect::<Vec<_>>();
        if headers.is_empty()
            && !data.is_empty()
            && path
                .metadata()?
                .modified()
                .is_ok_and(|t| chrono::DateTime::<Local>::from(t).date_naive() == day)
        {
            faults.push((name, data));
            continue;
        }
        for (i, cap) in headers.iter().enumerate() {
            if !cap[1].starts_with(today.as_bytes()) {
                continue;
            }
            let start = cap.get(0).unwrap().start();
            let end = headers
                .get(i + 1)
                .map_or(data.len(), |v| v.get(0).unwrap().start());
            let row = &data[start..end];
            let first = row.split(|&c| c == b'\n').next().unwrap_or_default();
            let proc = pid
                .captures(first)
                .map(|m| String::from_utf8_lossy(&m[1]).into_owned())
                .unwrap_or_default();
            let key = format!("{}-{proc}", name.split(".log").next().unwrap());
            let line = String::from_utf8_lossy(first);
            if line.contains("Subtitle session start requested") {
                active.remove(&key);
                if let Some((n, r)) = pending.insert(key, (name.clone(), row.to_vec())) {
                    append(&mut general, &n, &r);
                }
                continue;
            }
            if let Some(m) = sid.captures(first) {
                active.insert(key.clone(), String::from_utf8_lossy(&m[1]).into_owned());
            }
            let Some(id) = active.get(&key) else {
                append(&mut general, &name, row);
                continue;
            };
            let Ok(start) =
                NaiveDateTime::parse_from_str(std::str::from_utf8(&cap[1])?, "%Y-%m-%d %H:%M:%S")
            else {
                append(&mut general, &name, row);
                active.remove(&key);
                continue;
            };
            let rec = sessions.entry(id.clone()).or_insert_with(|| Recording {
                start,
                ..Default::default()
            });
            if let Some((n, r)) = pending.remove(&key) {
                append(&mut rec.logs, &n, &r);
            }
            append(&mut rec.logs, &name, row);
            if name.starts_with("worker-") {
                ids.entry(proc).or_default().insert(id.clone());
            }
            if line.contains("Worker process exited;") || line.contains("Subtitle session stopped;")
            {
                active.remove(&key);
            }
        }
    }
    for (n, r) in pending.into_values() {
        append(&mut general, &n, &r);
    }
    for (n, r) in faults {
        let item = n
            .strip_prefix("fault-worker-")
            .and_then(|s| s.strip_suffix(".log"))
            .and_then(|id| ids.get(id))
            .filter(|ids| ids.len() == 1)
            .and_then(|v| sessions.get_mut(v.iter().next().unwrap()));
        append(item.map(|v| &mut v.logs).unwrap_or(&mut general), &n, &r);
    }
    // Pre-1.4.3 filenames sometimes used a different random ID. Only a
    // unique match in both directions is safe to group by wall clock.
    let mut candidates = HashMap::<String, Vec<String>>::new();
    let mut owners = HashMap::<String, usize>::new();
    for (id, rec) in &sessions {
        if captions.contains_key(id) {
            continue;
        }
        for (other, file) in &captions {
            if !sessions.contains_key(other)
                && (0..=2).contains(&(file.start - rec.start).num_seconds())
            {
                candidates
                    .entry(id.clone())
                    .or_default()
                    .push(other.clone());
                *owners.entry(other.clone()).or_default() += 1;
            }
        }
    }
    for (id, rec) in &mut sessions {
        if let Some(c) = captions.remove(id) {
            rec.files = c.files;
        } else if let Some(c) = candidates.get(id) {
            if c.len() == 1 && owners[&c[0]] == 1 {
                rec.files = captions.remove(&c[0]).unwrap().files;
            } else {
                for (n, r) in std::mem::take(&mut rec.logs) {
                    append(&mut general, &n, &r);
                }
            }
        }
    }
    sessions.retain(|_, v| !v.logs.is_empty());
    sessions.extend(captions);
    Ok((sessions, general))
}
pub struct Bundle {
    pub path: PathBuf,
    pub has_srt: bool,
    pub incomplete: bool,
}
pub type TraceSender = crossbeam_channel::Sender<(String, String)>;
pub type TraceReceiver = crossbeam_channel::Receiver<(String, String)>;

pub fn export(
    dir: &Path,
    latest: Option<&str>,
    metrics: Value,
    session: &str,
    gui: std::backtrace::Backtrace,
    worker: Option<TraceReceiver>,
) -> Result<Bundle> {
    let now = Local::now();
    let day = now.date_naive();
    let mut missing = vec![];
    let mut traces = BTreeMap::new();
    let mut complete = gui.status() == std::backtrace::BacktraceStatus::Captured;
    traces.insert("gui".to_owned(), gui.to_string());
    if let Some(rx) = worker {
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(2);
        for _ in 0..2 {
            if let Ok((name, stack)) = rx.recv_deadline(deadline) {
                traces.insert(name, stack);
            }
        }
        complete &= traces.contains_key("recognition") && traces.contains_key("translation");
    }
    let (mut sessions, mut general) =
        collect(dir, &assets::data().join("logs"), day, &mut missing)?;
    let logs = sessions
        .get_mut(session)
        .map(|s| &mut s.logs)
        .unwrap_or(&mut general);
    for (role, trace) in traces {
        append(
            logs,
            "threads.log",
            format!("== {role} ==\n{trace}\n").as_bytes(),
        );
    }
    let has_srt = sessions.values().any(|s| !s.files.is_empty());
    let latest = latest.filter(|n| sessions.values().any(|s| s.files.contains_key(*n)));
    let mut ordered: Vec<_> = sessions.into_iter().collect();
    ordered.sort_by_key(|(k, v)| (v.start, k.clone()));
    let mut index = vec![];
    let dest = downloads()?;
    fs::create_dir_all(&dest)?;
    let path = dest.join(format!(
        "LiveSubtitles-{}-{}.zip",
        now.format("%Y%m%d-%H%M%S"),
        &process::nonce()?[..8]
    ));
    let part = path.with_extension("zip.part");
    let mut z = ZipWriter::new(File::create_new(&part)?);
    let opts = SimpleFileOptions::default()
        .compression_method(zip::CompressionMethod::Deflated)
        .compression_level(Some(3));
    for (name, content) in general {
        z.start_file(format!("general/{name}"), opts)?;
        z.write_all(&content)?;
    }
    for (i, (sid, s)) in ordered.into_iter().enumerate() {
        let folder = format!("{:02}_{}", i + 1, s.start.format("%H-%M-%S"));
        index.push(json!({"folder":folder,"session":sid,"started":s.start.format("%Y-%m-%dT%H:%M:%S").to_string(),
            "subtitles":s.files.keys().collect::<Vec<_>>(),"logs":s.logs.keys().collect::<Vec<_>>()}));
        if s.files.is_empty() && s.logs.is_empty() {
            z.add_directory(format!("{folder}/"), opts)?;
        }
        for (sub, files) in [("subtitles", s.files), ("logs", s.logs)] {
            for (name, content) in files {
                z.start_file(format!("{folder}/{sub}/{name}"), opts)?;
                z.write_all(&content)?;
            }
        }
    }
    z.start_file("summary.json", opts)?;
    serde_json::to_writer_pretty(
        &mut z,
        &json!({"version":env!("CARGO_PKG_VERSION"),"exported_at":now.to_rfc3339(),
        "date":day.to_string(),"recordings":index,"latest_srt":latest,"threads_saved":complete,"unreadable":missing,"metrics":metrics}),
    )?;
    z.finish()?.sync_all()?;
    #[cfg(target_os = "macos")]
    {
        // Commit only a complete ZIP, without replacing an existing export.
        use std::os::unix::ffi::OsStrExt;
        let src = std::ffi::CString::new(part.as_os_str().as_bytes())?;
        let dst = std::ffi::CString::new(path.as_os_str().as_bytes())?;
        // SAFETY: both C strings outlive this synchronous Darwin call.
        if unsafe { libc::renamex_np(src.as_ptr(), dst.as_ptr(), libc::RENAME_EXCL) } != 0 {
            return Err(std::io::Error::last_os_error().into());
        }
    }
    #[cfg(windows)]
    let w = |p: &Path| {
        use std::os::windows::ffi::OsStrExt;
        p.as_os_str().encode_wide().chain([0]).collect::<Vec<_>>()
    };
    #[cfg(windows)]
    if unsafe {
        windows_sys::Win32::Storage::FileSystem::MoveFileW(w(&part).as_ptr(), w(&path).as_ptr())
    } == 0
    {
        return Err(std::io::Error::last_os_error().into());
    }
    Ok(Bundle {
        path,
        has_srt,
        incomplete: !missing.is_empty() || !complete,
    })
}
