use super::{
    overlay::{Screen, nearest, rect, screens},
    paint::{Icon, R},
};
use crate::{
    audio::Device,
    config::{Accent, Prefs, UiMode},
    mt::Runtime,
    worker::Stats,
};
#[derive(Clone, Copy, PartialEq)]
pub enum Lang {
    Zh,
    En,
    Ru,
}
impl Lang {
    pub fn new(code: &str) -> Self {
        match code {
            "zh" => Self::Zh,
            "ru" => Self::Ru,
            _ => Self::En,
        }
    }
    pub fn t<'a>(self, zh: &'a str, en: &'a str, ru: &'a str) -> &'a str {
        match self {
            Self::Zh => zh,
            Self::En => en,
            Self::Ru => ru,
        }
    }
    pub fn title(self) -> &'static str {
        self.t("俄中实时字幕", "Live Subtitles", "Живые субтитры")
    }
}
#[derive(Clone, Copy, PartialEq, Default, Debug)]
pub enum Page {
    #[default]
    Style,
    Mic,
    Engine,
    Files,
    Keys,
}
impl Page {
    pub const ALL: [Self; 5] = [
        Self::Style,
        Self::Mic,
        Self::Engine,
        Self::Files,
        Self::Keys,
    ];
    pub fn title(self, l: Lang) -> &'static str {
        match self {
            Self::Style => l.t("字幕样式", "Caption style", "Вид субтитров"),
            Self::Mic => l.t("麦克风", "Microphone", "Микрофон"),
            Self::Engine => l.t("识别与翻译", "Speech & translation", "Речь и перевод"),
            Self::Files => l.t("文件与诊断", "Files & diagnostics", "Файлы и проверка"),
            Self::Keys => l.t("快捷键", "Shortcuts", "Сочетания клавиш"),
        }
    }
    pub fn glyph(self) -> Icon {
        match self {
            Self::Style => Icon::Captions,
            Self::Mic => Icon::Mic,
            Self::Engine => Icon::Translate,
            Self::Files => Icon::Folder,
            Self::Keys => Icon::Keyboard,
        }
    }
}
#[derive(Copy, Clone, Debug, PartialEq)]
pub enum Action {
    Minimize,
    CloseWindow,
    Page(Page),
    Language(&'static str),
    Theme,
    UiMode(UiMode),
    Accent(Accent),
    CustomAccent,
    Start,
    Hide,
    Clear,
    Reset,
    Russian,
    Double,
    Size,
    RuSize,
    TextAlpha,
    BgAlpha,
    Color(usize),
    CustomColor,
    Outline,
    AutoStroke,
    Stroke,
    AutoHeight,
    Mic(Option<usize>),
    Refresh,
    AutoStart,
    Smart,
    Pretranslate,
    Mode(&'static str),
    OpenSrt,
    OpenLog,
    OpenModels,
    Help,
    Verify,
    Export,
    Quit,
    Scroll,
}
impl Action {
    /// The same bounds and rounding drive the track, label, pointer and keyboard.
    pub fn slider(self, p: &Prefs) -> Option<Slider> {
        let (min, max, value) = match self {
            Self::Size => (16, 72, p.chinese_font_size),
            Self::RuSize => (10, 48, p.russian_font_size),
            Self::TextAlpha => (0, 100, (p.text_opacity * 100.).round() as i32),
            Self::BgAlpha => (0, 100, (p.opacity * 100.).round() as i32),
            _ => return None,
        };
        Some(Slider { min, max, value })
    }
    pub fn set_level(self, p: &mut Prefs, value: i32) -> bool {
        let Some(level) = self.slider(p) else {
            return false;
        };
        let value = value.clamp(level.min, level.max);
        if value == level.value {
            return false;
        }
        match self {
            Self::Size => p.chinese_font_size = value,
            Self::RuSize => p.russian_font_size = value,
            Self::TextAlpha => p.text_opacity = value as f64 / 100.,
            Self::BgAlpha => p.opacity = value as f64 / 100.,
            _ => return false,
        }
        true
    }
    pub fn toggle_value(self, p: &Prefs) -> Option<bool> {
        Some(match self {
            Self::Russian => p.show_russian,
            Self::Double => p.captions.layout == "double",
            Self::AutoHeight => p.window_rect.is_none_or(|r| r[3] == 0),
            Self::Outline => p.text_outline,
            Self::AutoStroke => p.auto_outline_color,
            Self::AutoStart => p.auto_start,
            Self::Smart => p.captions.smart_segments,
            Self::Pretranslate => p.captions.pretranslate,
            _ => return None,
        })
    }
    pub fn theme_option(self) -> bool {
        matches!(self, Self::UiMode(_) | Self::Accent(_) | Self::CustomAccent)
    }
    pub fn drag(self) -> bool {
        matches!(
            self,
            Self::Size | Self::RuSize | Self::TextAlpha | Self::BgAlpha | Self::Scroll
        )
    }
}
pub struct Slider {
    pub min: i32,
    pub max: i32,
    pub value: i32,
}
impl Slider {
    pub fn fraction(&self) -> f32 {
        (self.value - self.min) as f32 / (self.max - self.min) as f32
    }
    pub fn at(&self, fraction: f32) -> i32 {
        self.min + (fraction.clamp(0., 1.) * (self.max - self.min) as f32).round() as i32
    }
}

#[derive(Copy, Clone)]
pub struct Hit {
    pub action: Action,
    pub area: R,
    pub track: R,
    pub body: bool,
}
#[derive(Clone, Copy, PartialEq)]
pub enum Phase {
    Idle,
    Checking,
    Loading,
    Listening,
    Stopping,
}
#[derive(Clone, Debug)]
pub enum Notice {
    Saved,
    Exported,
    Incomplete,
    NoCaptions,
    Checked,
    Problem(String),
}
pub struct Model {
    pub p: Prefs,
    pub page: Page,
    pub theme_open: bool,
    pub phase: Phase,
    pub device: Runtime,
    pub inputs: Vec<Device>,
    pub querying: bool,
    pub selected_index: Option<i32>,
    pub stats: Stats,
    pub stage: String,
    pub verified_percent: u8,
    pub elapsed: u64,
    pub hidden: bool,
    pub demo: bool,
    pub notice: Option<Notice>,
    pub verify: bool,
    pub export: bool,
    pub skip: usize,
    pub screens: Vec<Screen>,
    pub screen: usize,
    pub folder: String,
    pub save_error: bool,
    pub no_prefs: bool,
    pub error: Option<String>,
}
impl Model {
    pub fn new(p: Prefs, folder: String, demo: bool) -> Self {
        let screens = screens();
        let screen = nearest(&screens, p.window_rect);
        Self {
            p,
            page: Page::Style,
            theme_open: false,
            phase: Phase::Idle,
            device: Runtime::default(),
            inputs: vec![],
            querying: false,
            selected_index: None,
            stats: Stats::default(),
            stage: String::new(),
            verified_percent: 0,
            elapsed: 0,
            hidden: false,
            demo,
            notice: None,
            verify: false,
            export: false,
            skip: 0,
            screens,
            screen,
            folder,
            save_error: false,
            no_prefs: false,
            error: None,
        }
    }
    pub fn active(&self) -> bool {
        self.phase != Phase::Idle
    }
    pub fn lang(&self) -> Lang {
        Lang::new(&self.p.ui_language)
    }
    pub fn area(&self) -> Screen {
        self.screens[self.screen]
    }
    pub fn window(&self) -> [i32; 4] {
        rect(self.area(), &self.p)
    }
    pub fn reset_style(&mut self, main: Option<[i32; 4]>) {
        let defaults = Prefs::default();
        let p = &mut self.p;
        p.show_russian = defaults.show_russian;
        p.chinese_font_size = defaults.chinese_font_size;
        p.russian_font_size = defaults.russian_font_size;
        p.opacity = defaults.opacity;
        p.text_opacity = defaults.text_opacity;
        p.text_color = defaults.text_color;
        p.text_outline = defaults.text_outline;
        p.outline_color = defaults.outline_color;
        p.auto_outline_color = defaults.auto_outline_color;
        p.captions.layout = defaults.captions.layout;

        self.screen = nearest(&self.screens, main.or(p.main_rect));
        // Place after restoring fonts and line count. A zero stored height
        // keeps automatic sizing for later changes.
        let [x, y, width, _] = self.screens[self.screen].default_rect(p);
        p.window_rect = Some([x, y, width, 0]);
        self.hidden = false;
    }
    pub fn selected(&self) -> Option<&Device> {
        let mut found = self.inputs.iter().filter(|d| {
            d.name == self.p.microphone_name
                && (d.host == self.p.microphone_host_api || self.p.microphone_host_api.is_empty())
        });
        let first = found.next()?;
        if self.selected_index == Some(first.index) {
            return Some(first);
        }
        let second = found.next();
        if second.is_none() {
            return Some(first);
        }
        second
            .into_iter()
            .chain(found)
            .find(|d| Some(d.index) == self.selected_index)
    }
    pub fn preparation_label(&self) -> Option<String> {
        if self.phase != Phase::Loading || self.demo {
            return None;
        }
        let label = self.status();
        Some(match self.stage.as_str() {
            "mt" => format!("2/3  {label}"),
            "asr" => format!("3/3  {label}"),
            _ => format!("1/3  {label}  {}%", self.verified_percent),
        })
    }
    pub fn status(&self) -> &'static str {
        let l = self.lang();
        match self.phase {
            Phase::Idle if self.error.is_some() => {
                l.t("需要检查", "Check settings", "Проверьте настройки")
            }
            Phase::Idle => l.t("已停止", "Stopped", "Остановлено"),
            Phase::Checking => l.t("正在检查麦克风", "Checking input", "Проверка входа"),
            Phase::Loading => match self.stage.as_str() {
                "mt" => l.t(
                    "正在加载翻译模型",
                    "Loading translator",
                    "Загрузка перевода",
                ),
                "asr" => l.t(
                    "正在加载识别模型",
                    "Loading recognizer",
                    "Загрузка распознавания",
                ),
                _ => l.t(
                    "正在校验离线组件",
                    "Checking offline files",
                    "Проверка файлов",
                ),
            },
            Phase::Listening if self.demo => l.t("正在演示", "Demo", "Демонстрация"),
            Phase::Listening => l.t("正在监听", "Listening", "Идёт запись"),
            Phase::Stopping => l.t("正在停止", "Stopping", "Завершение"),
        }
    }
    pub fn device_status(&self) -> String {
        let l = self.lang();
        let d = &self.device;
        if d.gpu() {
            let backend = if d.device.starts_with("MTL") {
                "Metal · "
            } else {
                ""
            };
            return format!(
                "{backend}{}  ·  {}/{}",
                d.name, d.gpu_layers, d.total_layers
            );
        }
        if d.device.is_empty() {
            return l
                .t(
                    "开始监听后显示实际使用的设备",
                    "Detected when listening starts",
                    "Устройство определяется при запуске",
                )
                .into();
        }
        let v = match d.reason.as_deref() {
            Some("cpu") => l.t("已选择仅 CPU", "CPU selected", "Выбран ЦП"),
            Some("low_memory") => l.t(
                "可用显存不足 3 GiB",
                "Less than 3 GiB free",
                "Менее 3 ГиБ свободной видеопамяти",
            ),
            Some("no_plugin" | "invalid_plugin") => l.t(
                "加速组件缺失或校验失败",
                "GPU plugin not available",
                "Модуль GPU недоступен",
            ),
            Some("shared_only") => l.t(
                "只检测到共享显存设备",
                "Only shared graphics detected",
                "Доступна только общая видеопамять",
            ),
            Some("disconnected") => l.t(
                "GPU 断开，已恢复到 CPU",
                "GPU disconnected, using CPU",
                "GPU отключён, используется ЦП",
            ),
            Some("no_device") => l.t(
                "没有符合条件的显卡",
                "No matching GPU",
                "Нет подходящего GPU",
            ),
            _ => l.t(
                "未能确认显卡加速",
                "GPU acceleration not confirmed",
                "Ускорение не подтверждено",
            ),
        };
        format!("CPU  ·  {v}")
    }
    pub fn message(&self) -> Option<(String, bool)> {
        let l = self.lang();
        if let Some(msg) = &self.notice {
            return Some(match msg {
                Notice::Saved => (
                    l.t(
                        "已恢复本页默认设置",
                        "Page defaults restored",
                        "Настройки страницы сброшены",
                    )
                    .into(),
                    false,
                ),
                Notice::Exported => (
                    l.t(
                        "今日日志和字幕已保存到下载文件夹",
                        "Today’s ZIP saved to Downloads",
                        "Архив за сегодня сохранён в «Загрузки»",
                    )
                    .into(),
                    false,
                ),
                Notice::Incomplete => (
                    l.t(
                        "ZIP 已保存，部分文件无法读取",
                        "ZIP saved with some unreadable files",
                        "Архив сохранён, часть файлов недоступна",
                    )
                    .into(),
                    true,
                ),
                Notice::NoCaptions => (
                    l.t(
                        "ZIP 已保存，今天没有字幕记录",
                        "ZIP saved without captions for today",
                        "Архив сохранён без субтитров",
                    )
                    .into(),
                    false,
                ),
                Notice::Checked => (
                    l.t(
                        "所有离线模型已通过完整校验",
                        "All offline components verified",
                        "Файлы моделей проверены",
                    )
                    .into(),
                    false,
                ),
                Notice::Problem(s) => (problem(l, s).into(), true),
            });
        }
        if self.save_error {
            return Some((problem(l, "srt").into(), true));
        }
        if let Some(e) = &self.error {
            return Some((problem(l, e).into(), true));
        }
        if self.no_prefs {
            return Some((problem(l, "prefs").into(), true));
        }
        if self.hidden {
            return Some((
                l.t(
                    "字幕已隐藏，识别与保存不受影响",
                    "Captions hidden. Recording is unaffected.",
                    "Субтитры скрыты. Запись продолжается.",
                )
                .into(),
                false,
            ));
        }
        if self.p.text_opacity == 0. {
            return Some((
                l.t(
                    "文字透明度为零，请提高文字不透明度",
                    "Text is invisible at 0% opacity",
                    "Непрозрачность текста равна нулю",
                )
                .into(),
                true,
            ));
        }
        None
    }
}
pub fn problem(l: Lang, kind: &str) -> &'static str {
    match kind {
        #[cfg(target_os = "macos")]
        "mic_permission" => l.t(
            "请在「系统设置 → 隐私与安全性 → 麦克风」允许访问后重试",
            "Allow access in System Settings → Privacy & Security → Microphone.",
            "Разрешите доступ в разделе «Конфиденциальность и безопасность → Микрофон».",
        ),
        "microphone" => l.t(
            "麦克风不可用，请检查权限或重新选择输入设备",
            "Check microphone access or select another input",
            "Проверьте доступ к микрофону и выберите устройство",
        ),
        "assets" => l.t(
            "离线组件不完整，请在文件与诊断中重新校验",
            "Missing or damaged models. Check Files & diagnostics.",
            "Проверьте файлы моделей в разделе диагностики",
        ),
        "translator" | "translation" => l.t(
            "翻译失败，请检查离线模型和推理设备",
            "Translation failed. Check models and device.",
            "Проверьте модель и устройство перевода",
        ),
        "recognizer" => l.t(
            "识别模型无法运行，请校验模型文件",
            "Speech recognition unavailable. Verify models.",
            "Проверьте файлы распознавания речи",
        ),
        "stalled" | "capture" => l.t(
            "音频输入中断，请重新连接麦克风并重试",
            "Input interrupted. Reconnect the microphone.",
            "Аудиопоток прерван. Подключите микрофон заново.",
        ),
        "backlog" => l.t(
            "翻译积压，部分译文已跳过。俄文原稿单独保存。",
            "Translation backlog. See the Russian SRT.",
            "Пропущен перевод. Оригинал сохраняется отдельно.",
        ),
        "prefs" => l.t(
            "无法读取或保存设置，请检查本地偏好文件",
            "Check the preferences file and permissions",
            "Проверьте файл настроек и права доступа",
        ),
        "srt" => l.t(
            "部分字幕无法保存，请检查文件和目录权限",
            "Some subtitles could not be saved. Check permissions.",
            "Не все субтитры сохранены. Проверьте права доступа.",
        ),
        "export" => l.t(
            "导出失败，请检查下载文件夹和磁盘空间",
            "Export failed. Check Downloads and disk space.",
            "Не удалось создать архив. Проверьте место на диске.",
        ),
        "recording" => l.t(
            "音频文件无效，需要 16 kHz 单声道 WAV",
            "Choose a 16 kHz mono WAV file",
            "Нужен монофайл WAV 16 кГц",
        ),
        "folder" => l.t(
            "无法打开文件夹或说明",
            "Could not open the folder or guide",
            "Не удалось открыть папку или инструкцию",
        ),
        "overlay" => l.t(
            "字幕显示失败，请重新选择显示器",
            "Select the caption display again",
            "Повторно выберите экран",
        ),
        _ => l.t(
            "工作进程异常退出，请重新启动监听",
            "The worker stopped unexpectedly. Start again.",
            "Сбой процесса. Запустите запись заново.",
        ),
    }
}
