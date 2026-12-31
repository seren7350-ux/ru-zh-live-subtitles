use crate::{assets, audio::Device, process, speech::VadConfig};
use anyhow::{Context, Result, bail, ensure};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{fs, io::Write, path::PathBuf};
#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(default)]
pub struct Captions {
    pub smart_segments: bool,
    pub pretranslate: bool,
    pub layout: String,
}
impl Default for Captions {
    fn default() -> Self {
        Self {
            smart_segments: true,
            pretranslate: true,
            layout: "double".into(),
        }
    }
}
/// Main-window preferences. The caption renderer uses its own text colours.
#[derive(Serialize, Deserialize, Clone, Copy, Default, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum UiMode {
    #[default]
    Dark,
    Light,
}

#[derive(Serialize, Deserialize, Clone, Copy, Default, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Accent {
    #[default]
    Purple,
    Blue,
    Teal,
    Green,
    Amber,
    Orange,
    Pink,
    Custom(u32),
}

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(default)]
pub struct Prefs {
    pub ui_mode: UiMode,
    pub ui_accent: Accent,
    pub ui_language: String,
    pub auto_start: bool,
    pub show_russian: bool,
    pub chinese_font_size: i32,
    pub russian_font_size: i32,
    pub opacity: f64,
    pub text_opacity: f64,
    pub text_color: Option<String>,
    pub text_outline: bool,
    pub auto_outline_color: bool,
    pub outline_color: String,
    pub window_rect: Option<[i32; 4]>,
    pub main_rect: Option<[i32; 4]>,
    pub translation_mode: String,
    pub captions: Captions,
    pub microphone_name: String,
    pub microphone_host_api: String,
}
impl Default for Prefs {
    fn default() -> Self {
        #[cfg(windows)]
        let locale =
            unsafe { windows_sys::Win32::Globalization::GetUserDefaultUILanguage() } & 0x3ff;
        #[cfg(target_os = "macos")]
        let locale = crate::ui::preferred_language();
        Self {
            ui_mode: UiMode::default(),
            ui_accent: Accent::default(),
            ui_language: match locale {
                4 => "zh",
                25 => "ru",
                _ => "en",
            }
            .into(),
            auto_start: true,
            show_russian: false,
            chinese_font_size: 34,
            russian_font_size: 20,
            opacity: 0.88,
            text_opacity: 1.,
            text_color: None,
            text_outline: false,
            auto_outline_color: false,
            outline_color: "#000000".into(),
            window_rect: None,
            main_rect: None,
            translation_mode: "auto".into(),
            captions: Captions::default(),
            microphone_name: String::new(),
            microphone_host_api: String::new(),
        }
    }
}
pub fn color(s: &str) -> Option<u32> {
    (s.len() == 7 && s.starts_with('#') && s[1..].bytes().all(|v| v.is_ascii_hexdigit()))
        .then(|| u32::from_str_radix(&s[1..], 16).ok())
        .flatten()
}
/// Relative luminance of sRGB colours, ignoring the optional alpha byte.
pub fn luminance(rgb: u32) -> f64 {
    let c = |n: u32| {
        let v = ((rgb >> n) & 255) as f64 / 255.;
        if v <= 0.04045 {
            v / 12.92
        } else {
            ((v + 0.055) / 1.055).powf(2.4)
        }
    };
    0.2126 * c(16) + 0.7152 * c(8) + 0.0722 * c(0)
}
impl Prefs {
    pub fn foreground(&self, ru: bool) -> u32 {
        self.text_color
            .as_deref()
            .and_then(color)
            .unwrap_or(if ru { 0xd8dbe2 } else { 0xffffff })
    }
    pub fn stroke(&self) -> u32 {
        if !self.auto_outline_color {
            return color(&self.outline_color).unwrap_or(0);
        }
        if luminance(self.foreground(false)) > 0.179 {
            0
        } else {
            0xffffff
        }
    }
    fn parse(doc: Value) -> Result<Self> {
        ensure!(doc["version"] == 1, "unsupported preference version");
        let input = doc["preferences"]
            .as_object()
            .context("invalid preferences")?;
        // Recover each valid field independently. Retired toolbar/topmost
        // fields never get authority over either new window.
        let mut value = serde_json::to_value(Self::default())?;
        for (k, v) in input {
            let valid = match k.as_str() {
                "chinese_font_size" => v.as_i64().is_some_and(|n| (16..=72).contains(&n)),
                "russian_font_size" => v.as_i64().is_some_and(|n| (10..=48).contains(&n)),
                "opacity" | "text_opacity" => v.as_f64().is_some_and(|n| (0.0..=1.0).contains(&n)),
                "ui_mode" => serde_json::from_value::<UiMode>(v.clone()).is_ok(),
                "ui_accent" => serde_json::from_value::<Accent>(v.clone())
                    .is_ok_and(|tone| !matches!(tone, Accent::Custom(c) if c > 0xffffff)),
                "ui_language" => matches!(v.as_str(), Some("zh" | "ru" | "en")),
                "translation_mode" => matches!(v.as_str(), Some("auto" | "cpu" | "shared")),
                "text_color" | "outline_color" => v.as_str().and_then(color).is_some(),
                "microphone_name" | "microphone_host_api" => v
                    .as_str()
                    .is_some_and(|s| s.chars().count() <= 1000 && !s.contains('\0')),
                "window_rect" | "main_rect" => serde_json::from_value::<[i32; 4]>(v.clone())
                    .is_ok_and(|r| {
                        r.iter().all(|n| n.unsigned_abs() <= 100000)
                            && r[2] >= 520
                            && (r[3] == 0 || r[3] > 1)
                    }),
                "captions" => {
                    for name in ["smart_segments", "pretranslate"] {
                        if v[name].is_boolean() {
                            value[k][name] = v[name].clone();
                        }
                    }
                    if matches!(v["layout"].as_str(), Some("single" | "double")) {
                        value[k]["layout"] = v["layout"].clone();
                    }
                    false
                }
                _ => value[k].is_boolean() && v.is_boolean(),
            };
            if valid {
                value[k] = v.clone();
            }
        }
        Ok(serde_json::from_value(value)?)
    }
    pub fn load() -> Result<Self> {
        let file = assets::data().join("preferences.json");
        if !file.try_exists()? {
            return Ok(Self::default());
        }
        ensure!(
            file.metadata()?.len() <= 1_048_576,
            "invalid preferences size"
        );
        Self::parse(serde_json::from_str(
            fs::read_to_string(file)?.trim_start_matches('\u{feff}'),
        )?)
    }
    pub fn save(&self) -> Result<()> {
        let dir = assets::data();
        fs::create_dir_all(&dir)?;
        let name = dir.join("preferences.json");
        let file = dir.join(format!("preferences-{}.new", &process::nonce()?[..16]));
        let mut f = fs::File::create_new(&file)?;
        serde_json::to_writer_pretty(&mut f, &json!({"version":1,"preferences":self}))?;
        f.write_all(b"\n")?;
        f.sync_all()?;
        drop(f);
        fs::rename(file, name)?;
        Ok(())
    }
}
#[derive(Clone, Serialize, Deserialize, Debug)]
pub struct Session {
    pub id: String,
    pub captions: Captions,
    pub mode: String,
    pub device: Option<Device>,
    pub audio_queue: usize,
    pub mt_queue: usize,
    pub vad: VadConfig,
    pub glossary: Option<PathBuf>,
    pub duration: f64,
    pub wav: Option<PathBuf>,
    pub demo: bool,
}
impl Default for Session {
    fn default() -> Self {
        Self {
            id: String::new(),
            captions: Captions::default(),
            mode: "auto".into(),
            device: None,
            audio_queue: 320,
            mt_queue: 8,
            vad: VadConfig::default(),
            glossary: None,
            duration: 0.,
            wav: None,
            demo: false,
        }
    }
}
pub struct Options {
    pub prefs: Prefs,
    pub session: Session,
    pub folder: PathBuf,
    pub interval: u32,
    pub index: Option<i32>,
    pub prefs_valid: bool,
}
impl Options {
    pub fn parse(args: &[String]) -> Result<Self> {
        let pref = Prefs::load();
        let prefs_valid = pref.is_ok();
        let mut p = pref.unwrap_or_default();
        let mut s = Session::default();
        let mut index = None;
        let mut interval = 20;
        let mut folder = assets::subtitles();
        let mut it = args.iter().map(String::as_str).peekable();
        match it.peek().copied() {
            Some("live-overlay") => {
                it.next();
            }
            Some("overlay-demo") => {
                it.next();
                s.demo = true;
                s.duration = 30.;
                p.auto_start = true;
            }
            _ => {}
        }
        while let Some(arg) = it.next() {
            let (name, val) = arg
                .split_once('=')
                .map_or((arg, None), |(k, v)| (k, Some(v)));
            let mut value = || {
                val.or_else(|| it.next())
                    .with_context(|| format!("missing {name}"))
            };
            match name {
                "--device" => index = Some(value()?.parse()?),
                "--duration" => s.duration = value()?.parse()?,
                "--srt-dir" => folder = PathBuf::from(value()?),
                "--glossary" => s.glossary = Some(value()?.into()),
                "--replay" => s.wav = Some(value()?.into()),
                "--segment-queue-size" => s.mt_queue = value()?.parse()?,
                "--audio-queue-size" => s.audio_queue = value()?.parse()?,
                "--vad-threshold" => s.vad.positive = value()?.parse()?,
                "--negative-threshold" => s.vad.negative = value()?.parse()?,
                "--min-silence-ms" => s.vad.silence = samples(value()?)?,
                "--speech-pad-ms" => s.vad.pad = samples(value()?)?,
                "--pre-roll-ms" => s.vad.pre = samples(value()?)?,
                "--min-segment-ms" => s.vad.min = samples(value()?)?,
                "--max-segment-seconds" => {
                    s.vad.max = (value()?.parse::<f64>()? * 16000.).round() as usize
                }
                "--ui-poll-ms" => interval = value()?.parse()?,
                "--background-opacity" | "--opacity" => p.opacity = value()?.parse()?,
                "--text-opacity" => p.text_opacity = value()?.parse()?,
                "--chinese-font-size" => p.chinese_font_size = value()?.parse()?,
                "--russian-font-size" => p.russian_font_size = value()?.parse()?,
                "--auto-start" | "--no-auto-start" => p.auto_start = name == "--auto-start",
                "--show-russian" | "--no-show-russian" => p.show_russian = name == "--show-russian",
                "--text-outline" | "--no-text-outline" => p.text_outline = name == "--text-outline",
                // Continue to accept old launch scripts without changing the overlay.
                "--borderless" | "--no-borderless" | "--topmost" | "--no-topmost" => {}
                "--language" => p.ui_language = value()?.into(),
                "--translation-device" => p.translation_mode = value()?.into(),
                _ => bail!("unknown option: {name}"),
            }
        }
        s.vad.validate()?;
        ensure!(
            (0.0..=3600.).contains(&s.duration)
                && (16..=2000).contains(&s.audio_queue)
                && (1..=32).contains(&s.mt_queue)
                && (20..=250).contains(&interval)
                && (16..=72).contains(&p.chinese_font_size)
                && (10..=48).contains(&p.russian_font_size)
                && (0.0..=1.0).contains(&p.opacity)
                && (0.0..=1.0).contains(&p.text_opacity)
                && matches!(p.ui_language.as_str(), "zh" | "ru" | "en")
                && matches!(p.translation_mode.as_str(), "cpu" | "auto" | "shared"),
            "invalid launch options"
        );
        Ok(Self {
            prefs: p,
            session: s,
            folder,
            interval,
            index,
            prefs_valid,
        })
    }
}
fn samples(s: &str) -> Result<usize> {
    s.parse::<usize>()?
        .checked_mul(16)
        .context("invalid audio time")
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn obsolete_appearance_does_not_affect_window_or_caption_preferences() {
        let doc = json!({"version":1,"preferences":{
            "ui_look":"paper", "ui_language":"ru", "opacity":0.0,
            "captions":{"layout":"single","pretranslate":false},
            "main_rect":[-1310, 20, 900, 610],
            "window_rect":[-1000, 640, 900, 0]
        }});
        let p = Prefs::parse(doc).unwrap();
        assert_eq!(p.ui_mode, UiMode::Dark);
        assert_eq!(p.ui_accent, Accent::Purple);
        assert_eq!(p.main_rect, Some([-1310, 20, 900, 610]));
        assert_eq!(p.window_rect, Some([-1000, 640, 900, 0]));
        assert_eq!(p.ui_language, "ru");
        assert_eq!(p.captions.layout, "single");
        assert!(!p.captions.pretranslate);
        assert_eq!(p.opacity, 0.);
        assert!(serde_json::to_value(p).unwrap().get("ui_look").is_none());
    }
    #[test]
    fn ui_options_round_trip_and_bad_fields_fall_back_independently() {
        for accent in [Accent::Purple, Accent::Teal, Accent::Custom(0x00a1ff)] {
            let prefs = Prefs {
                ui_mode: UiMode::Light,
                ui_accent: accent,
                text_color: Some("#ffaa11".into()),
                ..Default::default()
            };
            let p = Prefs::parse(json!({"version": 1, "preferences": prefs})).unwrap();
            assert_eq!(p.ui_mode, UiMode::Light);
            assert_eq!(p.ui_accent, accent);
            assert_eq!(p.foreground(false), 0xffaa11);
        }
        for malformed in [
            json!({"custom": -1}),
            json!({"custom": 16777216}),
            json!("other"),
            json!(true),
        ] {
            let p = Prefs::parse(json!({"version":1,"preferences":{"ui_accent":malformed, "ui_mode":"light", "show_russian":true}})).unwrap();
            assert_eq!(p.ui_mode, UiMode::Light);
            assert_eq!(p.ui_accent, Accent::Purple);
            assert!(p.show_russian);
        }
        let p = Prefs::parse(
            json!({"version":1,"preferences":{"ui_mode":"unknown", "ui_accent":"blue"}}),
        )
        .unwrap();
        assert_eq!(p.ui_mode, UiMode::Dark);
        assert_eq!(p.ui_accent, Accent::Blue);
    }
    #[test]
    fn migration_keeps_valid_fields() {
        let p=Prefs::parse(json!({"version":1,"preferences":{"text_color":"#01aa33","opacity":1.5,"captions":{"layout":"single","smart_segments":false},"toolbar_visible":true,"topmost":false,"borderless":false,"microphone_name":"设备"}})).unwrap();
        assert_eq!(p.foreground(true), 0x01aa33);
        assert_eq!(p.opacity, 0.88);
        assert_eq!(&p.captions.layout, "single");
        assert!(!p.captions.smart_segments);
        assert_eq!(p.microphone_name, "设备");
        assert!(
            serde_json::to_value(&p)
                .unwrap()
                .get("borderless")
                .is_none()
        );
    }
}
