//! Incremental UTF-8 SRT files. Each writer checks identity, length and
//! the previous tail, and can fail without stopping its partner or the GUI.
use crate::speech::Speech;
use anyhow::{Result, ensure};
use chrono::Local;
#[cfg(windows)]
use std::os::windows::io::AsRawHandle;
use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Seek, SeekFrom, Write},
    path::{Path, PathBuf},
    time::SystemTime,
};
#[cfg(windows)]
use windows_sys::Win32::Storage::FileSystem::{
    BY_HANDLE_FILE_INFORMATION, GetFileInformationByHandle,
};
#[cfg(target_os = "macos")]
fn identity(f: &File) -> Result<(u64, u64)> {
    use std::os::unix::fs::MetadataExt;
    let m = f.metadata()?;
    Ok((m.dev(), m.ino()))
}
#[cfg(windows)]
fn identity(f: &File) -> Result<(u64, u64)> {
    let mut data = BY_HANDLE_FILE_INFORMATION::default();
    // SAFETY: the handle is borrowed until the call returns.
    if unsafe { GetFileInformationByHandle(f.as_raw_handle(), &mut data) } == 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    Ok((
        data.dwVolumeSerialNumber.into(),
        (u64::from(data.nFileIndexHigh) << 32) | u64::from(data.nFileIndexLow),
    ))
}
fn stamp(samples: usize) -> String {
    let ms = (samples + 8) / 16;
    format!(
        "{:02}:{:02}:{:02},{:03}",
        ms / 3600000,
        ms / 60000 % 60,
        ms / 1000 % 60,
        ms % 1000
    )
}
struct Track {
    path: PathBuf,
    id: (u64, u64),
    last: usize,
    count: usize,
    len: u64,
    modified: SystemTime,
    tail: Vec<u8>,
}
impl Track {
    fn create(path: PathBuf) -> Result<Self> {
        fs::create_dir_all(path.parent().unwrap())?;
        let file = File::create_new(&path)?;
        let id = identity(&file)?;
        drop(file);
        let modified = path.metadata()?.modified()?;
        Ok(Self {
            path,
            id,
            last: 0,
            count: 0,
            len: 0,
            modified,
            tail: Vec::new(),
        })
    }
    fn append(&mut self, index: usize, cue: &Speech, zh: &str) -> Result<()> {
        if index <= self.last {
            return Ok(());
        }
        let ru = cue.ru.split_whitespace().collect::<Vec<_>>().join(" ");
        let zh = zh.split_whitespace().collect::<Vec<_>>().join(" ");
        let text = if zh.is_empty() {
            ru
        } else {
            format!("{ru}\n{zh}")
        };
        ensure!(
            !text.is_empty() && (cue.end + 8) / 16 > (cue.start + 8) / 16,
            "invalid SRT timing"
        );
        let entry = format!(
            "{}\n{} --> {}\n{text}\n\n",
            self.count + 1,
            stamp(cue.start),
            stamp(cue.end)
        );
        let mut f = OpenOptions::new().read(true).write(true).open(&self.path)?;
        let m = f.metadata()?;
        ensure!(
            identity(&f)? == self.id && m.len() == self.len && m.modified()? == self.modified,
            "SRT modified externally"
        );
        f.seek(SeekFrom::Start(self.len - self.tail.len() as u64))?;
        let mut buf = vec![0u8; self.tail.len()];
        f.read_exact(&mut buf)?;
        ensure!(buf == self.tail, "SRT tail changed");
        if let Err(e) = f.write_all(entry.as_bytes()).and_then(|_| f.flush()) {
            let _ = f.set_len(self.len);
            return Err(e.into());
        }
        drop(f);
        let next = File::open(&self.path)?;
        ensure!(identity(&next)? == self.id, "SRT replaced");
        self.modified = next.metadata()?.modified()?;
        self.tail = entry.as_bytes()[entry.len().saturating_sub(512)..].to_vec();
        self.len += entry.len() as u64;
        self.last = index;
        self.count += 1;
        Ok(())
    }
}
/// Do not touch the filesystem until a real cue is ready for this track.
/// A failed track stays failed. Reopening it would risk overwriting an edit.
enum Writer {
    Pending(PathBuf),
    Open(Track),
    Failed,
}
impl Writer {
    fn save(&mut self, index: usize, cue: &Speech, zh: &str) -> bool {
        if let Self::Pending(path) = self {
            *self = match Track::create(path.clone()) {
                Ok(track) => Self::Open(track),
                Err(_) => Self::Failed,
            };
        }
        let Self::Open(track) = self else {
            return false;
        };
        if track.append(index, cue, zh).is_err() {
            *self = Self::Failed;
            return false;
        }
        true
    }
}

pub struct Archive {
    ru: Writer,
    both: Writer,
    name: String,
}
impl Archive {
    pub fn new(dir: &Path, session: &str) -> Self {
        let name = format!(
            "subtitles-{}-{}.srt",
            Local::now().format("%Y%m%d-%H%M%S"),
            session
        );
        Self {
            both: Writer::Pending(dir.join(&name)),
            ru: Writer::Pending(dir.join("russian").join(&name)),
            name,
        }
    }
    pub fn saved_name(&self) -> Option<&str> {
        (matches!(self.ru, Writer::Open(_)) || matches!(self.both, Writer::Open(_)))
            .then_some(self.name.as_str())
    }
    pub fn save(&mut self, index: usize, cue: &Speech, zh: Option<&str>) -> bool {
        if index == 0 || (cue.end + 8) / 16 <= (cue.start + 8) / 16 || cue.ru.trim().is_empty() {
            return false;
        }
        match zh {
            None => self.ru.save(index, cue, ""),
            Some(text) if !text.trim().is_empty() => self.both.save(index, cue, text),
            Some(_) => false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn silence_and_invalid_cues_create_nothing() {
        let root = std::env::temp_dir().join(crate::process::nonce().unwrap());
        let mut srt = Archive::new(&root, "empty");
        assert!(srt.saved_name().is_none() && !root.exists());
        let speech = Speech {
            start: 0,
            end: 16000,
            ru: " ".into(),
            forced: false,
            preview: String::new(),
            joins_next: false,
        };
        assert!(!srt.save(1, &speech, None));
        let cue = Speech {
            ru: "Один".into(),
            ..speech
        };
        assert!(!srt.save(1, &cue, Some(" ")));
        assert!(!srt.save(0, &cue, None));
        assert!(srt.saved_name().is_none() && !root.exists());
    }
    #[test]
    fn precise_rollovers() {
        assert_eq!(stamp(7), "00:00:00,000");
        assert_eq!(stamp(8), "00:00:00,001");
        assert_eq!(stamp(16_000 * 3600 - 8), "01:00:00,000");
    }
}
