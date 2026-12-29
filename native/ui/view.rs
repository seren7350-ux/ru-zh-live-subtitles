//! A single logical-pixel layout shared by painting, pointer hit testing,
//! keyboard focus and page-local scrolling.
use super::{
    model::{Action as A, Hit, Lang, Model, Page, Phase},
    paint::*,
};
const BASE: u32 = 0xff14171e;
const SIDE: u32 = 0xff10131a;
const CARD: u32 = 0xff1e222c;
const HOVER: u32 = 0xff2b3240;
const BORDER: u32 = 0xff303542;
const TEXT: u32 = 0xfff0f4fa;
const MUTE: u32 = 0xffb0bbce;
const DIM: u32 = 0xff98a6bf;
const BLUE: u32 = 0xff729dff;
const ACTIVE: u32 = 0xff497bf7;
const MINT: u32 = 0xff63d9b0;
const AMBER: u32 = 0xffffc36b;
pub const COLORS: [u32; 6] = [0xffffff, 0xffffff, 0xffdf75, 0x99f2ca, 0x96d7ff, 0xffb5c7];
pub const FOOT: f32 = 80.;
pub const HEAD: f32 = 76.;
const CARD_GAP: f32 = 14.;
pub fn rail(width: f32) -> f32 {
    if width >= 880. {
        224.
    } else if width >= 770. {
        212.
    } else {
        62.
    }
}
pub fn nav_labels(w: f32) -> bool {
    rail(w) > 80.
}
pub fn action_label(a: A, l: Lang) -> &'static str {
    match a {
        A::Page(p) => p.title(l),
        A::Language(_) => l.t("界面语言", "Language", "Язык интерфейса"),
        A::Clear => l.t("清屏", "Clear", "Очистить"),
        A::Hide => l.t("隐藏字幕", "Hide captions", "Скрыть"),
        A::Reset => l.t("恢复默认", "Reset", "Сбросить"),
        _ => "",
    }
}

pub struct View<'a> {
    pub s: &'a Surface,
    pub m: &'a Model,
    pub hits: Vec<Hit>,
    pub hot: Option<A>,
    pub focus: Option<A>,
    pub down: Option<A>,
    pub scroll: f32,
    pub max: f32,
    l: Lang,
    w: f32,
    h: f32,
    x: f32,
    cw: f32,
    y: f32,
    body: bool,
}
impl<'a> View<'a> {
    pub fn new(
        s: &'a Surface,
        m: &'a Model,
        hot: Option<A>,
        focus: Option<A>,
        down: Option<A>,
        scroll: f32,
    ) -> Self {
        let (w, h) = s.size();
        let pad = if w < 780. { 20. } else { 28. };
        let x = rail(w) + pad;
        Self {
            s,
            m,
            hits: vec![],
            hot,
            focus,
            down,
            scroll,
            max: 0.,
            l: m.lang(),
            w,
            h,
            x,
            cw: w - x - pad,
            y: HEAD - scroll,
            body: false,
        }
    }
    fn font(&self, px: i32, bold: bool) -> Font {
        if self.l == Lang::Zh {
            Font::cn(px, bold)
        } else {
            Font::ui(px, bold)
        }
    }
    fn txt(&self, b: R, s: &str, size: i32, bold: bool, color: u32, align: i32) {
        self.s.text(b, s, self.font(size, bold), color, align);
    }
    fn hit(&mut self, action: A, area: R, track: R) {
        self.hits.push(Hit {
            action,
            area,
            track,
            body: self.body,
        });
    }
    fn button(&mut self, b: R, action: A, label: &str, icon: Icon, enabled: bool) {
        let c = if !enabled {
            DIM
        } else if self.hot == Some(action) {
            TEXT
        } else {
            0xffd9e1f0
        };
        let bg = if self.down == Some(action) {
            0xff344161
        } else if self.hot == Some(action) && enabled {
            0xff323b4e
        } else {
            0xff272d3a
        };
        self.s.round(b, 8., bg);
        self.s.border(
            b.inset(0.5),
            8.,
            1.,
            if self.hot == Some(action) && enabled {
                0xff465474
            } else {
                0xff383f50
            },
        );
        let available = if icon == Icon::None {
            b.w - 16.
        } else {
            b.w - 35.
        };
        let t = if self.s.measure(self.font(15, false), label) > available {
            14
        } else {
            15
        };
        if icon != Icon::None && !label.is_empty() {
            let tw = self
                .s
                .measure(self.font(t, false), label)
                .ceil()
                .min(available);
            let left = (b.w - tw - 25.) * 0.5;
            self.s.icon(r(b.x + left, b.y, 18., b.h), icon, 18, c);
            self.txt(
                r(b.x + left + 25., b.y, tw + 4., b.h),
                label,
                t,
                false,
                c,
                0,
            );
        } else if label.is_empty() {
            self.s.icon(b, icon, 20, c);
        } else {
            self.txt(b, label, t, false, c, 1);
        }
        if enabled {
            self.hit(action, b, b);
        }
    }
    fn toggle(&mut self, b: R, a: A, active: bool, enabled: bool) {
        let s = self.s;
        let t = r(b.right() - 59., b.cy() - 11., 40., 22.);
        let bg = if !enabled {
            0xff343c49
        } else if active {
            if self.hot == Some(a) {
                0xff6895ff
            } else {
                ACTIVE
            }
        } else if self.hot == Some(a) {
            0xff525e77
        } else {
            0xff40485a
        };
        s.round(t, 11., bg);
        s.dot(
            t.x + if active { 29. } else { 11. },
            t.cy(),
            7.9,
            if enabled { 0xffffffff } else { MUTE },
        );
        if enabled {
            self.hit(a, b, t);
        }
    }
    fn card(&mut self, height: f32) -> R {
        let b = r(self.x, self.y, self.cw, height);
        self.s.round(b, 13., CARD);
        self.s.border(b.inset(0.5), 13., 1., 0xff2d3340);
        self.y += height + CARD_GAP;
        b
    }
    fn section(&mut self, text: &str) {
        self.txt(
            r(self.x + 1., self.y, self.cw, 24.),
            text,
            14,
            true,
            MUTE,
            0,
        );
        self.y += 32.;
    }
    fn row(&self, b: R, top: f32, h: f32, label: &str, reserve: f32, enabled: bool) -> R {
        let row = r(b.x, b.y + top, b.w, h);
        if top > 0. {
            self.s.rect(r(b.x + 19., row.y, b.w - 38., 1.), BORDER);
        }
        self.txt(
            r(b.x + 19., row.y, b.w - 40. - reserve, h),
            label,
            16,
            false,
            if enabled { TEXT } else { DIM },
            0,
        );
        row
    }
    fn control_height(&self) -> f32 {
        // Fit all eleven style rows at the default size. Keep the same row
        // height while switching Russian text or outline options on and off.
        if self.m.page == Page::Style {
            ((self.h - HEAD - FOOT - 3. * CARD_GAP) / 11.)
                .floor()
                .clamp(46., 52.)
        } else {
            52.
        }
    }
    fn setting(&mut self, b: R, y: f32, a: A, label: &str, active: bool, enabled: bool) {
        let row = self.row(b, y, self.control_height(), label, 55., enabled);
        self.toggle(row, a, active, enabled);
    }
    fn note(&mut self, text: &str) {
        self.txt(
            r(self.x + 2., self.y - 5., self.cw, 25.),
            text,
            14,
            false,
            MUTE,
            0,
        );
        self.y += 32.;
    }
    fn slider(&mut self, b: R, y: f32, a: A, label: &str, v: f32, num: &str) {
        let sw = (b.w * 0.49).min(350.);
        let row = self.row(b, y, self.control_height(), label, sw + 76., true);
        let t = r(b.right() - sw - 93., row.cy() - 2., sw, 4.);
        self.s.round(t, 2., 0xff454f64);
        let x = t.x + t.w * v.clamp(0., 1.);
        self.s.round(r(t.x, t.y, x - t.x, 4.), 2., BLUE);
        if self.hot == Some(a) {
            self.s.dot(x, t.cy(), 13., 0x45729dff);
        }
        self.s.dot(x, t.cy() + 1., 8., 0x40202732);
        self.s.dot(x, t.cy(), 7.5, 0xfff8faff);
        let number = r(b.right() - 75., row.cy() - 14., 56., 28.);
        self.s.round(number, 6., 0xff161a22);
        self.s.text(number, num, Font::ui(15, true), 0xffc9d9ff, 1);
        self.hit(a, r(t.x - 10., row.cy() - 20., t.w + 20., 40.), t);
    }
    fn tabs(&mut self, b: R, items: &[(A, &str)], selected: A, enabled: bool) {
        self.s.round(b, 9., 0xff121620);
        let w = (b.w - 6.) / items.len() as f32;
        for (i, &(a, label)) in items.iter().enumerate() {
            let tb = r(b.x + 3. + i as f32 * w, b.y + 3., w, b.h - 6.);
            if a == selected {
                self.s
                    .round(tb, 6., if enabled { 0xff364769 } else { 0xff303643 });
            } else if self.hot == Some(a) && enabled {
                self.s.round(tb, 6., HOVER);
            }
            self.txt(
                tb,
                label,
                14,
                a == selected,
                if !enabled {
                    DIM
                } else if a == selected {
                    TEXT
                } else {
                    MUTE
                },
                1,
            );
            if enabled {
                self.hit(a, tb, tb);
            }
        }
    }
    pub fn render(&mut self) -> anyhow::Result<()> {
        self.s.clear(BASE);
        self.rail();
        let l = self.l;
        let m = self.m;
        let x = self.x;
        let w = self.cw;
        self.txt(r(x, 0., w - 220., HEAD), m.page.title(l), 24, true, TEXT, 0);
        match m.page {
            Page::Style => self.button(
                r(x + w - 112., 20., 112., 35.),
                A::Reset,
                action_label(A::Reset, l),
                Icon::Reset,
                true,
            ),
            Page::Mic => {
                self.button(
                    r(x + w - 243., 20., 112., 35.),
                    A::Reset,
                    action_label(A::Reset, l),
                    Icon::Reset,
                    !m.active() && !m.querying,
                );
                self.button(
                    r(x + w - 121., 20., 121., 35.),
                    A::Refresh,
                    l.t("刷新设备", "Refresh", "Обновить"),
                    Icon::Refresh,
                    !m.active() && !m.querying,
                );
            }
            Page::Engine => self.button(
                r(x + w - 112., 20., 112., 35.),
                A::Reset,
                action_label(A::Reset, l),
                Icon::Reset,
                !m.active(),
            ),
            Page::Files => self.txt(
                r(x + w - 150., 0., 150., HEAD),
                env!("CARGO_PKG_VERSION"),
                14,
                false,
                MUTE,
                2,
            ),
            _ => {}
        }
        let bh = self.h - HEAD - FOOT;
        self.body = true;
        self.s
            .clip(r(rail(self.w), HEAD, self.w - rail(self.w), bh));
        match m.page {
            Page::Style => self.appearance(),
            Page::Mic => self.mic(),
            Page::Engine => self.engine(),
            Page::Files => self.files(),
            Page::Keys => self.keys(),
        }
        self.max = (self.y + self.scroll - 5. - (self.h - FOOT)).max(0.);
        self.s.unclip();
        self.body = false;
        if self.max > 0. {
            let track = r(self.w - 12., HEAD, 10., bh - 8.);
            let th = (bh / (bh + self.max) * track.h).max(32.);
            let y = track.y + (track.h - th) * (self.scroll / self.max).min(1.);
            self.s.round(
                r(track.x + 1., y, 5., th),
                2.5,
                if self.hot == Some(A::Scroll) {
                    DIM
                } else {
                    0xff424a5d
                },
            );
            self.hit(
                A::Scroll,
                track,
                r(track.x, track.y + th / 2., track.w, track.h - th),
            );
        }
        self.foot();
        if let Some(a) = self.focus
            && let Some(hit) = self.hits.iter().find(|v| v.action == a)
        {
            if hit.body {
                self.s
                    .clip(r(rail(self.w), HEAD, self.w - rail(self.w), bh));
            }
            self.s.border(hit.area.inset(1.), 7., 1.5, BLUE);
            self.s.unclip();
        }
        if let Some(a) = self.hot.or(self.focus) {
            let tip = match a {
                A::Page(p) if !nav_labels(self.w) => p.title(self.l),
                A::Hide if self.w < 835. && self.m.hidden => {
                    self.l.t("显示字幕", "Show captions", "Показать")
                }
                A::Hide | A::Clear if self.w < 835. => action_label(a, self.l),
                A::CustomColor => self.l.t("自定义颜色", "Custom color", "Другой цвет"),
                _ => "",
            };
            if !tip.is_empty()
                && let Some(hit) = self.hits.iter().find(|h| h.action == a)
            {
                let width = self.s.measure(self.font(14, false), tip) + 25.;
                let b = if matches!(a, A::Page(_)) {
                    r(hit.area.right() + 7., hit.area.cy() - 16., width, 32.)
                } else {
                    r(
                        (hit.area.cx() - width / 2.).min(self.w - width - 6.),
                        hit.area.y - 38.,
                        width,
                        32.,
                    )
                };
                self.s.round(b, 7., 0xff39445a);
                self.txt(b, tip, 14, false, TEXT, 1);
            }
        }
        self.s.finish()
    }
    fn rail(&mut self) {
        let w = rail(self.w);
        let l = self.l;
        let s = self.s;
        let full = nav_labels(self.w);
        let body = self.h - FOOT;
        s.rect(r(0., 0., w, body), SIDE);
        s.rect(r(w - 1., 0., 1., body), 0xff272b35);
        let small = body < 450.;
        let x = if full { 19. } else { 12. };
        let y = if small { 13. } else { 24. };
        let tile = r(x, y, 38., 38.);
        s.gradient(tile, 11., 0xff60baff, 0xff5346e8);
        s.round(tile.inset(6.5), 7., 0xfff5faff);
        for (i, h) in [5., 10., 15., 9., 5.].into_iter().enumerate() {
            let x = tile.cx() + (i as f32 - 2.) * 3.9;
            s.line(
                0xff486fe7,
                2.1,
                x,
                tile.cy() - h / 2.,
                x,
                tile.cy() + h / 2.,
            );
        }
        if full {
            self.txt(
                r(x + 49., y - 3., w - 68., 23.),
                l.title(),
                if w < 220. {
                    14
                } else if l == Lang::Ru {
                    15
                } else {
                    17
                },
                true,
                TEXT,
                0,
            );
            s.text(
                r(x + 49., y + 18., w - 70., 21.),
                "RU  →  ZH",
                Font::ui(13, true),
                DIM,
                0,
            );
        }
        let start = if small { 64. } else { 92. };
        let row = ((body - start - 66.) / Page::ALL.len() as f32).clamp(34., 48.);
        for (i, page) in Page::ALL.iter().enumerate() {
            let b = r(
                if full { 12. } else { 8. },
                start + i as f32 * row,
                w - if full { 24. } else { 16. },
                row - 4.,
            );
            let a = A::Page(*page);
            let active = self.m.page == *page;
            if active || self.hot == Some(a) {
                s.round(b, 9., if active { 0xff223356 } else { 0xff1b202c });
            }
            let col = if active {
                0xff97b9ff
            } else if self.hot == Some(a) {
                TEXT
            } else {
                MUTE
            };
            let ico = r(if full { b.x + 11. } else { b.cx() - 11. }, b.y, 22., b.h);
            s.icon(ico, page.glyph(), 21, col);
            if full {
                self.txt(
                    r(b.x + 42., b.y, b.w - 47., b.h),
                    page.title(l),
                    if w < 220. && l != Lang::Zh { 14 } else { 15 },
                    active,
                    if active { 0xffc7d9ff } else { col },
                    0,
                );
            }
            self.hit(a, b, b);
        }
        let b = r(12., body - 53., w - 24., 35.);
        if full {
            self.tabs(
                b,
                &[
                    (A::Language("zh"), "中文"),
                    (A::Language("en"), "EN"),
                    (A::Language("ru"), "RU"),
                ],
                A::Language(l.t("zh", "en", "ru")),
                true,
            );
        } else {
            self.button(
                b,
                A::Language(l.t("en", "ru", "zh")),
                l.t("中", "EN", "RU"),
                Icon::None,
                true,
            );
        }
    }
    fn foot(&mut self) {
        let m = self.m;
        let l = self.l;
        let s = self.s;
        let y = self.h - FOOT;
        s.rect(r(0., y, self.w, FOOT), 0xff191d26);
        s.rect(r(0., y, self.w, 1.), BORDER);
        let dot = match m.phase {
            Phase::Listening => MINT,
            Phase::Idle if m.error.is_none() => DIM,
            _ => AMBER,
        };
        s.dot(28., y + 30., 10., (dot & 0xffffff) | 0x22000000);
        s.dot(28., y + 30., 5., dot);
        let right = self.w - 23.;
        let run = r(right - 168., y + 18., 168., 45.);
        let tight = self.w < 835.;
        let hide = r(
            run.x - if tight { 56. } else { 135. },
            y + 20.,
            if tight { 44. } else { 123. },
            41.,
        );
        let clear = r(
            hide.x - if tight { 54. } else { 109. },
            y + 20.,
            if tight { 44. } else { 97. },
            41.,
        );
        let info = clear.x - 59.;
        let status = m.status();
        let label = self.s.measure(self.font(15, true), status).ceil() + 7.;
        self.txt(
            r(45., y + 15., label.min(info), 28.),
            status,
            15,
            true,
            TEXT,
            0,
        );
        if m.active() && info > label + 70. {
            let t = if m.elapsed >= 3600 {
                format!(
                    "{:02}:{:02}:{:02}",
                    m.elapsed / 3600,
                    m.elapsed / 60 % 60,
                    m.elapsed % 60
                )
            } else {
                format!("{:02}:{:02}", m.elapsed / 60, m.elapsed % 60)
            };
            s.text(
                r(50. + label, y + 15., 80., 28.),
                &t,
                Font::ui(15, false),
                MUTE,
                0,
            );
        }
        if m.phase == Phase::Listening && !m.demo && info > label + 175. {
            let amp = if m.stats.level > 0. {
                (m.stats.level.log10() * 0.43 + 1.4).clamp(0., 1.)
            } else {
                0.
            };
            for i in 0..18 {
                let c = if (i as f32) < amp * 18. {
                    MINT
                } else {
                    0xff354153
                };
                s.round(r(130. + label + i as f32 * 5., y + 24., 3., 11.), 1.5, c);
            }
        }
        if let Some((msg, error)) = m.message() {
            self.txt(
                r(45., y + 40., info, 25.),
                &msg,
                14,
                false,
                if error { AMBER } else { MINT },
                0,
            );
        } else {
            let name = if m.device.gpu() {
                format!("GPU  ·  {}", m.device.name)
            } else if !m.device.device.is_empty() {
                "CPU  ·  Hy-MT3".into()
            } else if m.demo {
                l.t("不使用麦克风", "No microphone", "Без микрофона").into()
            } else if m.p.microphone_name.is_empty() {
                l.t("系统默认麦克风", "System microphone", "Системный микрофон")
                    .into()
            } else {
                m.p.microphone_name.clone()
            };
            let info_text = if m.stats.translated > 0 {
                format!(
                    "{}  ·  {} {}",
                    name,
                    m.stats.translated,
                    l.t(
                        "条字幕",
                        if m.stats.translated == 1 {
                            "caption"
                        } else {
                            "captions"
                        },
                        "субт."
                    )
                )
            } else {
                name
            };
            self.txt(r(45., y + 40., info, 25.), &info_text, 14, false, MUTE, 0);
        }
        self.button(
            clear,
            A::Clear,
            if tight { "" } else { action_label(A::Clear, l) },
            Icon::Erase,
            true,
        );
        self.button(
            hide,
            A::Hide,
            if tight {
                ""
            } else if m.hidden {
                l.t("显示字幕", "Show captions", "Показать")
            } else {
                action_label(A::Hide, l)
            },
            if m.hidden { Icon::Eye } else { Icon::EyeOff },
            true,
        );
        let hot = self.hot == Some(A::Start);
        let (title, icon) = match m.phase {
            Phase::Idle => (
                if m.demo {
                    l.t("启动演示", "Run demo", "Демо")
                } else {
                    l.t("开始监听", "Start", "Начать")
                },
                Icon::Mic,
            ),
            Phase::Stopping => (l.t("停止中", "Stopping", "Остановка"), Icon::Stop),
            Phase::Checking | Phase::Loading => (l.t("取消准备", "Cancel", "Отмена"), Icon::Cancel),
            Phase::Listening => (l.t("停止监听", "Stop", "Стоп"), Icon::Stop),
        };
        if m.active() {
            s.round(run, 10., if hot { 0xff743746 } else { 0xff4a2a36 });
            s.border(run.inset(0.5), 10., 1., 0xff764053);
        } else {
            s.gradient(
                run,
                10.,
                if hot { 0xff639dff } else { 0xff4889ff },
                0xff5059e7,
            );
        }
        let color = if m.active() { 0xffffacb9 } else { TEXT };
        s.icon(r(run.x + 12., run.y, 23., run.h), icon, 20, color);
        self.txt(r(run.x + 37., run.y, 82., run.h), title, 16, true, color, 1);
        s.round(
            r(run.right() - 40., run.cy() - 11., 29., 22.),
            5.,
            0x25ffffff,
        );
        s.text(
            r(run.right() - 40., run.cy() - 11., 29., 22.),
            "F8",
            Font::ui(13, true),
            color,
            1,
        );
        if m.phase != Phase::Stopping {
            self.hit(A::Start, run, run);
        }
    }

    fn appearance(&mut self) {
        let p = &self.m.p;
        let l = self.l;
        let s = self.s;
        let height = self.control_height();
        let b = self.card(height * if p.show_russian { 4. } else { 3. });
        self.setting(
            b,
            0.,
            A::Russian,
            l.t(
                "同时显示俄文原文",
                "Show Russian source",
                "Показывать оригинал",
            ),
            p.show_russian,
            true,
        );
        self.slider(
            b,
            height,
            A::Size,
            l.t("中文字号", "Chinese size", "Китайский шрифт"),
            (p.chinese_font_size - 16) as f32 / 56.,
            &p.chinese_font_size.to_string(),
        );
        if p.show_russian {
            self.slider(
                b,
                2. * height,
                A::RuSize,
                l.t("俄文字号", "Russian size", "Русский шрифт"),
                (p.russian_font_size - 10) as f32 / 38.,
                &p.russian_font_size.to_string(),
            );
        }
        self.setting(
            b,
            b.h - height,
            A::AutoHeight,
            l.t("随字号自动调整高度", "Automatic height", "Высота по шрифту"),
            p.window_rect.is_none_or(|r| r[3] == 0),
            true,
        );
        let b = self.card(3. * height);
        let row = self.row(
            b,
            0.,
            height,
            l.t("文字颜色", "Text color", "Цвет текста"),
            275.,
            true,
        );
        let x = b.right() - 282.;
        for (i, &col) in COLORS.iter().enumerate() {
            let cx = x + i as f32 * 38.;
            let cy = row.cy();
            let selected = if i == 0 {
                p.text_color.is_none()
            } else {
                p.text_color.is_some() && p.foreground(false) == col
            };
            if selected || self.hot == Some(A::Color(i)) {
                s.dot(cx, cy, 15., if selected { BLUE } else { DIM });
                s.dot(cx, cy, 12.8, CARD);
            }
            s.dot(cx, cy, 10.5, rgb(col));
            if i == 0 {
                s.text(
                    r(cx - 10., cy - 11., 20., 22.),
                    "A",
                    Font::ui(13, true),
                    BASE,
                    1,
                );
            } else if selected {
                s.icon(r(cx - 9., cy - 9., 18., 18.), Icon::Check, 13, BASE);
            }
            let area = r(cx - 17., cy - 17., 34., 34.);
            self.hit(A::Color(i), area, area);
        }
        let custom = r(b.right() - 65., row.cy() - 16., 46., 32.);
        self.button(custom, A::CustomColor, "", Icon::Palette, true);
        if p.text_color.is_some() && !COLORS.contains(&p.foreground(false)) {
            s.border(custom, 7., 2., rgb(p.foreground(false)));
        }
        self.slider(
            b,
            height,
            A::TextAlpha,
            l.t("文字不透明度", "Text opacity", "Видимость текста"),
            p.text_opacity as f32,
            &format!("{:.0}%", p.text_opacity * 100.),
        );
        self.slider(
            b,
            2. * height,
            A::BgAlpha,
            l.t("背景不透明度", "Background opacity", "Видимость фона"),
            p.opacity as f32,
            &format!("{:.0}%", p.opacity * 100.),
        );
        let rows = if !p.text_outline {
            2.
        } else if p.auto_outline_color {
            3.
        } else {
            4.
        };
        let b = self.card(height * rows);
        self.setting(
            b,
            0.,
            A::Double,
            l.t(
                "允许中文显示两行",
                "Allow two Chinese lines",
                "Две строки перевода",
            ),
            p.captions.layout == "double",
            true,
        );
        self.setting(
            b,
            height,
            A::Outline,
            l.t("文字描边", "Text outline", "Обводка текста"),
            p.text_outline,
            true,
        );
        if p.text_outline {
            self.setting(
                b,
                2. * height,
                A::AutoStroke,
                l.t(
                    "自动选择描边颜色",
                    "Automatic outline color",
                    "Автоцвет обводки",
                ),
                p.auto_outline_color,
                true,
            );
            if !p.auto_outline_color {
                let row = self.row(
                    b,
                    3. * height,
                    height,
                    l.t("描边颜色", "Outline color", "Цвет обводки"),
                    140.,
                    true,
                );
                let swatch = r(row.right() - 132., row.cy() - 17., 113., 34.);
                self.button(
                    swatch,
                    A::Stroke,
                    &p.outline_color.to_uppercase(),
                    Icon::None,
                    true,
                );
                s.dot(swatch.x + 11., swatch.cy(), 6., rgb(p.stroke()));
            }
        }
    }
    fn mic(&mut self) {
        let m = self.m;
        let l = self.l;
        let s = self.s;
        let b = self.card(52.);
        self.setting(
            b,
            0.,
            A::AutoStart,
            l.t(
                "打开程序时自动开始监听",
                "Start listening on launch",
                "Запускать запись при открытии",
            ),
            m.p.auto_start,
            true,
        );
        self.section(if m.active() {
            l.t(
                "输入设备 · 停止监听后可切换",
                "Inputs · stop listening to change",
                "Входы · для смены остановите запись",
            )
        } else {
            l.t("输入设备", "Input device", "Устройство ввода")
        });
        let enabled = !m.active() && !m.querying;
        let b = self.card((m.inputs.len() + 1) as f32 * 64.);
        for i in 0..=m.inputs.len() {
            let d = i.checked_sub(1).and_then(|k| m.inputs.get(k));
            let a = A::Mic(i.checked_sub(1));
            let checked = if let Some(d) = d {
                m.selected() == Some(d)
            } else {
                m.p.microphone_name.is_empty()
            };
            let row = r(b.x + 1., b.y + 64. * i as f32, b.w - 2., 64.);
            if row.y > self.h - FOOT || row.bottom() < HEAD {
                if enabled {
                    self.hit(a, row, row);
                }
                continue;
            }
            if self.hot == Some(a) && enabled {
                s.round(row.inset(3.), 9., HOVER);
            }
            if i > 0 {
                s.rect(r(b.x + 20., row.y, b.w - 40., 1.), BORDER);
            }
            let name = d.map(|d| d.name.as_str()).unwrap_or_else(|| {
                l.t(
                    "使用系统默认麦克风",
                    "Use system default",
                    "Микрофон по умолчанию",
                )
            });
            let detail = if let Some(d) = d {
                format!(
                    "#{}    {}    ·    {} Hz    ·    {} ch",
                    d.index, d.host, d.rate, d.channels
                )
            } else if m.querying {
                l.t("正在刷新…", "Refreshing…", "Обновление…").to_owned()
            } else {
                m.inputs
                    .iter()
                    .find(|d| d.default)
                    .map(|d| d.name.clone())
                    .unwrap_or_else(|| {
                        l.t(
                            "没有默认输入设备",
                            "No default input",
                            "Нет устройства по умолчанию",
                        )
                        .to_owned()
                    })
            };
            let cx = b.x + 29.;
            s.dot(cx, row.cy(), 9., if checked { BLUE } else { DIM });
            s.dot(cx, row.cy(), 7.5, CARD);
            if checked {
                s.dot(cx, row.cy(), 4.7, BLUE);
            }
            self.txt(
                r(b.x + 54., row.y + 7., b.w - 75., 25.),
                name,
                16,
                checked,
                if checked { 0xffabcbff } else { TEXT },
                0,
            );
            self.txt(
                r(b.x + 54., row.y + 32., b.w - 75., 22.),
                &detail,
                14,
                false,
                MUTE,
                0,
            );
            if enabled {
                self.hit(a, row, row);
            }
        }
        self.note(l.t(
            "仅在本机处理音频，不保存麦克风录音。",
            "Audio stays on this PC. Microphone audio is not saved.",
            "Звук обрабатывается на компьютере без записи на диск.",
        ));
    }

    fn engine(&mut self) {
        let l = self.l;
        let m = self.m;
        let p = &m.p;
        let s = self.s;
        self.section(l.t("翻译设备", "Translation device", "Устройство перевода"));
        let b = self.card(110.);
        let mode = match p.translation_mode.as_str() {
            "cpu" => "cpu",
            "shared" => "shared",
            _ => "auto",
        };
        self.tabs(
            r(b.x + 16., b.y + 15., b.w - 32., 40.),
            &[
                (
                    A::Mode("auto"),
                    l.t(
                        "自动 · 优先独显",
                        "Auto · discrete GPU",
                        "Авто · дискретный",
                    ),
                ),
                (
                    A::Mode("shared"),
                    l.t("共享显存 GPU", "Shared GPU", "Общая память"),
                ),
                (A::Mode("cpu"), l.t("仅 CPU", "CPU only", "Только ЦП")),
            ],
            A::Mode(mode),
            !m.active(),
        );
        s.dot(
            b.x + 25.,
            b.y + 82.,
            4.,
            if m.device.gpu() { MINT } else { DIM },
        );
        self.txt(
            r(b.x + 40., b.y + 65., b.w - 56., 34.),
            &m.device_status(),
            14,
            false,
            MUTE,
            0,
        );
        if m.active() {
            self.note(l.t(
                "停止监听后可以更换翻译设备。",
                "Stop listening to change the device.",
                "Для смены устройства остановите запись.",
            ));
        } else {
            self.note(l.t(
                "自动模式优先选择可用显存 ≥ 3 GiB 的独显，不可用时切换至 CPU。",
                "Auto uses a discrete GPU with 3 GiB free, falling back to CPU.",
                "Авто выбирает GPU с 3 ГиБ свободной памяти или ЦП.",
            ));
        }
        self.section(l.t("课堂字幕", "Caption engine", "Субтитры на занятии"));
        let b = self.card(104.);
        self.setting(
            b,
            0.,
            A::Smart,
            l.t("智能断句", "Smart segmentation", "Умное деление на фразы"),
            p.captions.smart_segments,
            true,
        );
        self.setting(
            b,
            52.,
            A::Pretranslate,
            l.t(
                "提前准备翻译",
                "Prepare translation early",
                "Готовить перевод заранее",
            ),
            p.captions.pretranslate,
            true,
        );
        self.note(l.t(
            "以上两项在下次开始监听时生效。",
            "These two changes apply on the next start.",
            "Оба изменения действуют со следующего запуска.",
        ));
        let b = self.card(132.);
        for (i, (name, model)) in [
            (
                l.t("语音检测", "Voice activity", "Детектор речи"),
                "Silero VAD 6.2.1",
            ),
            (
                l.t("俄语识别", "Recognition", "Распознавание"),
                "GigaAM-v4 RNNT  ·  FP32",
            ),
            (
                l.t("中文翻译", "Translation", "Перевод"),
                "Hy-MT3-1.8B  ·  Q8_0",
            ),
        ]
        .iter()
        .enumerate()
        {
            let row = self.row(b, i as f32 * 44., 44., name, 232., true);
            s.text(
                r(row.right() - 255., row.y, 236., 44.),
                model,
                Font::ui(15, false),
                MUTE,
                2,
            );
        }
    }
    fn files(&mut self) {
        let l = self.l;
        let m = self.m;
        let s = self.s;
        self.section(l.t("字幕存档", "Subtitle archive", "Архив субтитров"));
        let b = self.card(103.);
        let label = l.t("打开字幕目录", "Open folder", "Открыть папку");
        self.button(
            r(b.right() - 173., b.y + 14., 155., 35.),
            A::OpenSrt,
            label,
            Icon::Folder,
            true,
        );
        self.txt(
            r(b.x + 19., b.y + 12., b.w - 205., 35.),
            l.t(
                "双语 SRT 及俄文原稿",
                "Bilingual and Russian SRT",
                "Перевод и оригинал SRT",
            ),
            15,
            true,
            TEXT,
            0,
        );
        self.txt(
            r(b.x + 19., b.y + 55., b.w - 36., 30.),
            &m.folder,
            14,
            false,
            MUTE,
            0,
        );
        self.section(l.t("运行诊断", "Diagnostics", "Диагностика"));
        let b = self.card(162.);
        let values = [
            (m.stats.confirmed, l.t("俄文确认", "Confirmed", "Фразы")),
            (
                m.stats.translated,
                l.t("完成翻译", "Translated", "Переводы"),
            ),
            (m.stats.hits, l.t("预译复用", "Draft hits", "Готовые")),
            (
                m.stats.failed + m.stats.skipped + m.skip,
                l.t("异常与跳过", "Errors / skips", "Ошибки"),
            ),
        ];
        for (i, (n, title)) in values.into_iter().enumerate() {
            let w = b.w / 4.;
            let x = b.x + w * i as f32;
            if i != 0 {
                s.rect(r(x, b.y + 18., 1., 46.), BORDER);
            }
            s.text(
                r(x, b.y + 11., w, 32.),
                &n.to_string(),
                Font::ui(22, true),
                if i == 3 && n > 0 { AMBER } else { TEXT },
                1,
            );
            self.txt(r(x, b.y + 42., w, 22.), title, 14, false, MUTE, 1);
        }
        let x = b.x + 18.;
        let w = (b.w - 46.) * 0.5;
        let caption = if m.export {
            l.t("正在导出…", "Exporting…", "Экспорт…")
        } else {
            l.t(
                "导出今日日志 (ZIP)",
                "Export today’s logs (ZIP)",
                "Архив за сегодня (ZIP)",
            )
        };
        self.button(
            r(x, b.y + 78., w, 37.),
            A::Export,
            caption,
            Icon::Download,
            !m.export,
        );
        self.button(
            r(x + w + 10., b.y + 78., w, 37.),
            A::OpenLog,
            l.t("打开日志目录", "Open logs", "Открыть журналы"),
            Icon::Folder,
            true,
        );
        self.txt(
            r(x, b.y + 120., b.w - 36., 31.),
            l.t(
                "ZIP 含今天的日志与字幕，按录音分组，保存在下载目录。",
                "ZIP includes today’s logs and subtitles, grouped by recording.",
                "Архив журналов и субтитров по записям появится в «Загрузки».",
            ),
            14,
            false,
            MUTE,
            0,
        );
        self.section(l.t("离线组件", "Offline components", "Локальные компоненты"));
        let b = self.card(112.);
        let label = if m.verify {
            l.t("正在校验…", "Verifying…", "Проверка…")
        } else {
            l.t("重新校验", "Verify", "Проверить")
        };
        self.button(
            r(x, b.y + 15., w, 36.),
            A::Verify,
            label,
            Icon::Check,
            !m.verify,
        );
        self.button(
            r(x + w + 10., b.y + 15., w, 36.),
            A::OpenModels,
            l.t("打开模型目录", "Model folder", "Папка моделей"),
            Icon::Folder,
            true,
        );
        self.button(
            r(x, b.y + 61., 2. * w + 10., 36.),
            A::Help,
            l.t(
                "离线安装说明",
                "Offline setup guide",
                "Установка без интернета",
            ),
            Icon::Help,
            true,
        );
    }
    fn keys(&mut self) {
        let l = self.l;
        self.note(l.t(
            "快捷键仅在主窗口处于前台时生效，放映时不会占用翻页键。",
            "Shortcuts apply only while the main window has focus.",
            "Сочетания действуют, только когда главное окно активно.",
        ));
        let rows = [
            (
                l.t(
                    "开始、取消或停止监听",
                    "Start, cancel or stop",
                    "Начать или остановить",
                ),
                "F8    /    Ctrl + Space",
            ),
            (action_label(A::Clear, l), "Ctrl + L"),
            (
                l.t(
                    "隐藏或恢复字幕",
                    "Show / hide captions",
                    "Показать / скрыть субтитры",
                ),
                "Ctrl + H",
            ),
            (Page::Style.title(l), "Ctrl + ,"),
            (Page::Keys.title(l), "Ctrl + /"),
            (
                l.t("切换页面", "Switch pages", "Сменить страницу"),
                "Ctrl + Tab",
            ),
            (
                l.t("最小化主窗口", "Minimize controls", "Свернуть окно"),
                "Esc",
            ),
            (l.t("退出程序", "Quit", "Выйти"), "Ctrl + Q"),
        ];
        let b = self.card(46. * rows.len() as f32);
        for (i, (title, k)) in rows.iter().enumerate() {
            let row = self.row(b, i as f32 * 46., 46., title, 174., true);
            self.s.text(
                r(row.right() - 197., row.y, 176., row.h),
                k,
                Font::ui(15, true),
                0xffadc6fe,
                2,
            );
        }
        self.button(
            r(self.x + self.cw - 146., self.y, 146., 36.),
            A::Quit,
            l.t("退出程序", "Quit", "Выйти"),
            Icon::Exit,
            true,
        );
        self.y += 48.;
    }
}
