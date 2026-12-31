//! Logical-pixel layout shared by the Direct2D canvas, pointer handling and
//! keyboard focus. Vinyl geometry is shared with the caption renderer.
#[cfg_attr(target_os = "macos", path = "view/appearance.rs")]
mod appearance;
#[cfg_attr(target_os = "macos", path = "view/chrome.rs")]
mod chrome;
#[cfg_attr(target_os = "macos", path = "view/controls.rs")]
mod controls;
#[cfg_attr(target_os = "macos", path = "view/pages.rs")]
mod pages;
#[cfg_attr(target_os = "macos", path = "view/theme_menu.rs")]
mod theme_menu;
pub(super) use theme_menu::theme_bounds;

use super::{
    model::{Action as A, Hit, Lang, Model, Page, Phase},
    paint::*,
    theme::Palette,
    vinyl,
};
pub(super) use vinyl::FOOT;

pub const COLORS: [u32; 6] = [0xffffff, 0xffffff, 0xffdf75, 0x99f2ca, 0x96d7ff, 0xffb5c7];
pub const HEAD: f32 = 76.;

fn action_label(a: A, l: Lang) -> &'static str {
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
    s: &'a Surface,
    m: &'a Model,
    p: Palette,
    l: Lang,
    pub hits: Vec<Hit>,
    hot: Option<A>,
    focus: Option<A>,
    down: Option<A>,
    pub(super) switch_position: Option<(A, f32)>,
    scroll: f32,
    pub max: f32,
    w: f32,
    h: f32,
    rail: f32,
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
        let l = m.lang();
        let rail = vinyl::rail(w, l);
        let x = rail + vinyl::INSET;
        let cw = w - x - vinyl::INSET;
        Self {
            s,
            m,
            p: Palette::new(&m.p),
            l,
            hits: vec![],
            hot,
            focus,
            down,
            switch_position: None,
            scroll,
            max: 0.,
            w,
            h,
            rail,
            x,
            cw,
            y: HEAD - scroll,
            body: false,
        }
    }
    fn font(&self, px: i32, bold: bool) -> Font {
        let f = if self.l == Lang::Zh {
            Font::cn(px, bold)
        } else {
            Font::ui(px, bold)
        };
        if bold {
            f.with_weight(if px < 17 { 560 } else { 680 })
        } else {
            f
        }
    }
    fn txt(&self, b: R, label: &str, size: i32, bold: bool, color: u32, align: i32) {
        self.s.text(b, label, self.font(size, bold), color, align);
    }
    fn fit(&self, b: R, label: &str, mut font: Font, color: u32, align: i32) {
        while font.px > 13 && self.s.measure(font, label) > b.w {
            font.px -= 1;
        }
        self.s.text(b, label, font, color, align);
    }
    fn hit(&mut self, action: A, area: R, track: R) {
        self.hits.push(Hit {
            action,
            area,
            track,
            body: self.body,
        });
    }
    pub(super) fn content(&self) -> R {
        r(self.rail, HEAD, self.w - self.rail, self.h - HEAD - FOOT)
    }
    pub fn render(&mut self) -> anyhow::Result<()> {
        self.s.clear_window(self.p.base, self.s.scale);
        self.navigation();
        self.header();
        let content = self.content();
        self.body = true;
        self.s.clip(content);
        match self.m.page {
            Page::Style => self.appearance(),
            Page::Mic => self.mic(),
            Page::Engine => self.engine(),
            Page::Files => self.files(),
            Page::Keys => self.keys(),
        }
        let tail = match self.m.page {
            Page::Style => 0.,
            Page::Mic => 12.,
            Page::Keys => vinyl::INNER,
            _ => vinyl::GAP,
        };
        self.max = (self.y + self.scroll - tail - content.bottom()).max(0.);
        self.s.unclip();
        self.body = false;
        if self.max > 0. {
            let track = r(content.right() - 13., HEAD, 11., content.h - 8.);
            let th = (content.h / (content.h + self.max) * track.h).max(34.);
            let y = track.y + (track.h - th) * (self.scroll / self.max).min(1.);
            self.s.round(
                r(track.x + 3., y, 5., th),
                2.5,
                if self.hot == Some(A::Scroll) {
                    self.p.dim
                } else {
                    self.p.track
                },
            );
            self.hit(
                A::Scroll,
                track,
                r(track.x, track.y + th / 2., track.w, track.h - th),
            );
        }
        if cfg!(windows) {
            self.window_buttons();
        }
        self.footer();
        if self.m.theme_open {
            // Never pass clicks on the popover to settings underneath it.
            self.hits
                .retain(|h| matches!(h.action, A::Theme | A::Minimize | A::CloseWindow));
            self.theme_menu();
        }
        self.hints();
        self.s.finish()
    }

    fn hints(&self) {
        if let Some(h) = self.hits.iter().find(|h| Some(h.action) == self.focus) {
            if h.body {
                self.s.clip(self.content());
            }
            let radius = match h.action {
                A::Start
                | A::Clear
                | A::Hide
                | A::Theme
                | A::Page(_)
                | A::Minimize
                | A::CloseWindow
                | A::Reset
                | A::Refresh => vinyl::PANEL - 1.,
                A::Language(_) => vinyl::PANEL - 5.,
                A::Mode(_) => vinyl::CONTROL - 5.,
                A::UiMode(_) => vinyl::CONTROL - 1.,
                _ => vinyl::CONTROL - 1.,
            };
            // Sliders and colour swatches draw their own circular focus cue.
            if !h.action.drag() && !matches!(h.action, A::Accent(_) | A::CustomAccent | A::Color(_))
            {
                let ink = if h.action == A::Start {
                    if self.m.active() {
                        self.p.on_stop
                    } else {
                        self.p.on_accent
                    }
                } else {
                    self.p.accent
                };
                self.s.border(h.area.inset(1.), radius, 1.5, ink);
            }
            self.s.unclip();
        }
        let Some(h) = self
            .hits
            .iter()
            .find(|h| Some(h.action) == self.hot.or(self.focus))
        else {
            return;
        };
        let l = self.l;
        let tip = match h.action {
            A::Theme if self.rail < 80. && !self.m.theme_open => {
                l.t("界面外观", "Theme", "Оформление").to_owned()
            }
            A::Page(page) if self.rail < 80. => page.title(l).to_owned(),
            A::Hide if self.compact_footer() && self.m.hidden => {
                l.t("显示字幕", "Show captions", "Показать").to_owned()
            }
            A::Clear | A::Hide if self.compact_footer() => action_label(h.action, l).to_owned(),
            A::CustomColor => l.t("自定义颜色", "Custom color", "Другой цвет").to_owned(),
            A::Color(0) => l
                .t("默认双色", "Default colors", "Цвета по умолчанию")
                .to_owned(),
            _ => return,
        };
        let width = self.s.measure(self.font(14, false), &tip).ceil() + 24.;
        let b = if matches!(h.action, A::Page(_) | A::Theme) {
            r(h.area.right() + 6., h.area.cy() - 16., width, 32.)
        } else {
            r(
                (h.area.cx() - width / 2.).clamp(6., self.w - width - 6.),
                (h.area.y - 38.).max(5.),
                width,
                32.,
            )
        };
        self.s.round(b, vinyl::CONTROL, self.p.tip);
        self.txt(b, &tip, 14, false, 0xffffffff, 1);
    }
}
