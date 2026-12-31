//! Independent, non-activating caption window with a draggable, resizable surface.
#[cfg(target_os = "macos")]
use super::Window;
#[cfg(target_os = "macos")]
pub(super) use super::screens;
use super::{
    model::Lang,
    paint::{Font, Surface, alpha, r},
    vinyl,
};
use crate::{
    config::Prefs,
    display::{Frame, Layout, Reading},
};
use anyhow::Result;
#[cfg(windows)]
use std::ptr::{null, null_mut};
use std::{cell::RefCell, collections::HashMap};
#[cfg(windows)]
use windows_sys::Win32::{
    Foundation::{HWND as Window, RECT},
    Graphics::Gdi::*,
    UI::{HiDpi::*, WindowsAndMessaging::*},
};

#[derive(Copy, Clone, Debug, PartialEq)]
pub struct Screen {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
    pub dpi: u32,
}
impl Screen {
    pub fn scale(self) -> f32 {
        self.dpi as f32 / 96.
    }
    pub fn px(self, v: i32) -> i32 {
        (v as f32 * self.scale()).round() as i32
    }
    pub fn fit(self, [x, y, w, h]: [i32; 4]) -> [i32; 4] {
        let w = w.clamp(1, self.w);
        let h = h.clamp(1, self.h);
        [
            x.clamp(self.x, self.x + self.w - w),
            y.clamp(self.y, self.y + self.h - h),
            w,
            h,
        ]
    }
    pub fn default_rect(self, p: &Prefs) -> [i32; 4] {
        let w = (self.w * 80 / 100).max(640).min(self.w);
        let h = height(self, p);
        self.fit([
            self.x + (self.w - w) / 2,
            self.y + self.h - h - self.px(18),
            w,
            h,
        ])
    }
}
fn height(s: Screen, p: &Prefs) -> i32 {
    let (zh, ru) = (p.chinese_font_size, p.russian_font_size);
    let lines = if p.captions.layout == "double" { 2 } else { 1 };
    let need = lines * (zh * 4 / 3 + 1) * 3 / 2
        + if p.show_russian {
            ru * 4 / 3 * 14 / 10 + 5
        } else {
            0
        };
    s.px(need + 18).clamp(s.px(48).min(s.h), s.h)
}
#[cfg(windows)]
unsafe extern "system" fn monitor(h: HMONITOR, _: HDC, _: *mut RECT, p: isize) -> i32 {
    let mut mi = MONITORINFO {
        cbSize: size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    // SAFETY: the Vec is stack-owned by screens() for this synchronous call.
    unsafe {
        if GetMonitorInfoW(h, &mut mi) != 0 {
            let r = mi.rcWork;
            let mut x = 96;
            let mut y = 96;
            GetDpiForMonitor(h, MDT_EFFECTIVE_DPI, &mut x, &mut y);
            let s = Screen {
                x: r.left,
                y: r.top,
                w: r.right - r.left,
                h: r.bottom - r.top,
                dpi: super::effective_dpi(x),
            };
            let list = &mut *(p as *mut Vec<Screen>);
            if s.w > 0 && s.h > 0 {
                if mi.dwFlags & 1 != 0 {
                    list.insert(0, s);
                } else {
                    list.push(s);
                }
            }
        }
    }
    1
}
#[cfg(windows)]
pub fn screens() -> Vec<Screen> {
    let mut v = Vec::new();
    unsafe {
        EnumDisplayMonitors(
            null_mut(),
            null(),
            Some(monitor),
            (&mut v as *mut Vec<Screen>) as isize,
        );
        if v.is_empty() {
            v.push(Screen {
                x: 0,
                y: 0,
                w: GetSystemMetrics(SM_CXSCREEN).max(1),
                h: GetSystemMetrics(SM_CYSCREEN).max(1),
                dpi: super::effective_dpi(GetDpiForSystem()),
            });
        }
    }
    v
}
pub fn nearest(screens: &[Screen], rect: Option<[i32; 4]>) -> usize {
    let Some([x, y, w, h]) = rect else { return 0 };
    screens
        .iter()
        .enumerate()
        .max_by_key(|(i, s)| {
            let dx = ((s.x + s.w).min(x + w) - s.x.max(x)).max(0);
            let dy = ((s.y + s.h).min(y + h.max(1)) - s.y.max(y)).max(0);
            (i64::from(dx) * i64::from(dy), std::cmp::Reverse(*i))
        })
        .map_or(0, |(i, _)| i)
}
pub fn rect(s: Screen, p: &Prefs) -> [i32; 4] {
    let [x, y, w, h] = p.window_rect.unwrap_or_else(|| s.default_rect(p));
    let h = if h == 0 {
        height(s, p)
    } else {
        h.max(minimum_height(s, p))
    };
    s.fit([x, y, w.max(520), h])
}
pub fn minimum_height(s: Screen, p: &Prefs) -> i32 {
    s.px(34
        + if p.captions.layout == "double" { 26 } else { 0 }
        + if p.show_russian { 20 } else { 0 })
}

struct Typeset {
    font: Font,
    ru: Font,
    zh_h: f32,
    ru_h: f32,
    pad: f32,
    rows: usize,
    zh_width: i32,
    edge_budget: i32,
    gap: f32,
}
impl Typeset {
    fn new(s: &Surface, p: &Prefs, screen: Screen) -> Self {
        let rows = if p.captions.layout == "double" { 2 } else { 1 };
        let pad = screen.px(vinyl::PAD as i32) as f32;
        let gap = screen.px(vinyl::INNER as i32) as f32;
        let mut z = p.chinese_font_size;
        let mut r = p.russian_font_size;
        loop {
            let font = Font::chinese((z as f32 * screen.scale() * 4. / 3.).round() as i32);
            let ru = Font::russian((r as f32 * screen.scale() * 4. / 3.).round() as i32);
            let zh_h = s.height(font);
            let ru_h = if p.show_russian {
                s.height(ru) + gap
            } else {
                0.
            };
            let need = ru_h + rows as f32 * zh_h + (rows - 1) as f32 * gap;
            if need + screen.px(8) as f32 <= s.height as f32 || z <= 12 && r <= 8 {
                return Self {
                    font,
                    ru,
                    zh_h,
                    ru_h,
                    pad,
                    rows,
                    zh_width: s.width - 2 * pad as i32,
                    edge_budget: if p.text_outline {
                        2 * (font.edge().ceil() as i32).max(2)
                    } else {
                        4
                    },
                    gap,
                };
            }
            z = (z - 1).max(12);
            r = (r - 1).max(8);
        }
    }
}
pub struct Overlay {
    hwnd: Window,
    surface: Surface,
    style: Typeset,
    frame: Frame,
    source_at: f64,
    source_shift: i32,
    screen: Screen,
    rect: [i32; 4],
    dirty: bool,
    visible: bool,
    scroll_width: f32,
    width_cache: RefCell<HashMap<String, i32>>,
}
impl Overlay {
    pub fn new(hwnd: Window, p: &Prefs, screen: Screen) -> Result<Self> {
        let area = rect(screen, p);
        let surface = Surface::overlay(area[2], area[3])?;
        let style = Typeset::new(&surface, p, screen);
        Ok(Self {
            hwnd,
            surface,
            style,
            screen,
            rect: area,
            frame: Frame::default(),
            dirty: true,
            visible: false,
            source_at: 0.,
            source_shift: 0,
            scroll_width: 0.,
            width_cache: RefCell::default(),
        })
    }
    pub fn change(&mut self, p: &Prefs, screen: Screen, q: &mut Reading, now: f64) -> Result<()> {
        self.configure(rect(screen, p), p, screen, q, now)
    }
    pub(super) fn place(
        &mut self,
        area: [i32; 4],
        p: &Prefs,
        screen: Screen,
        q: &mut Reading,
        now: f64,
    ) -> Result<()> {
        if self.rect[2..] == area[2..] && self.screen.dpi == screen.dpi {
            #[cfg(target_os = "macos")]
            if self.rect[..2] != area[..2] {
                super::move_window(self.hwnd, area);
            }
            #[cfg(windows)]
            if self.rect[..2] != area[..2]
                && unsafe {
                    SetWindowPos(
                        self.hwnd,
                        null_mut(),
                        area[0],
                        area[1],
                        0,
                        0,
                        SWP_NOACTIVATE | SWP_NOZORDER | SWP_NOSIZE | SWP_NOOWNERZORDER,
                    )
                } == 0
            {
                return Err(std::io::Error::last_os_error().into());
            }
            self.screen = screen;
            self.rect = area;
            return Ok(());
        }
        self.configure(area, p, screen, q, now)
    }
    fn configure(
        &mut self,
        area: [i32; 4],
        p: &Prefs,
        screen: Screen,
        q: &mut Reading,
        now: f64,
    ) -> Result<()> {
        if area[2] != self.rect[2] || area[3] != self.rect[3] {
            self.surface = Surface::overlay(area[2], area[3])?;
        }
        self.screen = screen;
        self.rect = area;
        let style = Typeset::new(&self.surface, p, screen);
        // Width-only drags repeatedly measure the same Chinese substrings.
        if self.style.font != style.font || self.style.edge_budget != style.edge_budget {
            self.width_cache.get_mut().clear();
        }
        self.style = style;
        self.dirty = true;
        self.layout(|layout| q.reflow(layout, now));
        Ok(())
    }
    fn layout(&self, f: impl FnOnce(Layout)) {
        let style = &self.style;
        let measure = |s: &str| {
            let mut cache = self.width_cache.borrow_mut();
            if let Some(n) = cache.get(s) {
                return *n;
            }
            if cache.len() >= 512 {
                cache.clear();
            }
            // Leave the stroke inside the same pixel budget as the glyphs.
            let n = self.surface.measure(style.font, s).ceil() as i32 + style.edge_budget;
            cache.insert(s.to_owned(), n);
            n
        };
        f(Layout {
            width: style.zh_width,
            rows: style.rows,
            measure: &measure,
        });
    }
    pub fn hide(&mut self) {
        if self.visible {
            #[cfg(target_os = "macos")]
            super::hide_window(self.hwnd);
            #[cfg(windows)]
            unsafe {
                ShowWindow(self.hwnd, SW_HIDE);
            }
            self.visible = false;
        }
    }
    pub fn update(&mut self, q: &mut Reading, p: &Prefs, now: f64, hidden: bool) -> Result<()> {
        self.layout(|l| q.tick(now, l));
        // Visibility belongs to the user, not to the speech pipeline. Keep
        // advancing the reading clock even while the overlay is hidden.
        if hidden || (p.opacity == 0. && p.text_opacity == 0.) {
            self.hide();
            self.frame = Frame::default();
            return Ok(());
        }
        let mut frame = q.frame();
        if !p.show_russian {
            frame.ru.clear();
        }
        if frame.index != self.frame.index
            || frame.ru != self.frame.ru
                && (!frame.ru.starts_with(&self.frame.ru) || self.frame.ru.is_empty())
        {
            self.source_at = now;
        }
        if self.dirty || frame.ru != self.frame.ru {
            self.scroll_width = self.surface.measure(self.style.ru, &frame.ru);
        }
        let extra = (self.scroll_width - self.style.zh_width as f32).max(0.) as f64;
        let speed = 42. * self.screen.scale() as f64;
        let shift = if p.show_russian && extra > 0. && p.text_opacity > 0. {
            (((now - self.source_at) % (extra / speed + 2.4) - 1.2) * speed)
                .clamp(0., extra)
                .round() as i32
        } else {
            0
        };
        if !self.dirty && frame == self.frame && shift == self.source_shift && self.visible {
            return Ok(());
        }
        self.source_shift = shift;
        self.frame = frame;
        self.draw(p);
        if let Err(e) = self.surface.publish(self.hwnd, self.rect[0], self.rect[1]) {
            self.dirty = true;
            self.surface = Surface::overlay(self.rect[2], self.rect[3])?;
            return Err(e);
        }
        if !self.visible {
            #[cfg(target_os = "macos")]
            super::show_caption(self.hwnd);
            #[cfg(windows)]
            unsafe {
                SetWindowPos(
                    self.hwnd,
                    HWND_TOPMOST,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW,
                );
            }
            self.visible = true;
        }
        self.dirty = false;
        Ok(())
    }
    fn draw(&self, p: &Prefs) {
        let s = &self.surface;
        let style = &self.style;
        let (w, h) = s.size();
        let frame = &self.frame;
        // Preserve hit testing in fully transparent margins of the layered HWND.
        s.clear_window(0x01000000, self.screen.scale());
        s.rect(r(0., 0., w, h), alpha(0x10131a, p.opacity));
        if p.text_opacity <= 0. {
            return;
        }
        let stroke = p.text_outline.then(|| alpha(p.stroke(), p.text_opacity));
        // Presentation only: this text never enters Reading, IPC or either SRT.
        if let Some(text) = waiting_text(p, frame) {
            let mut font = style.font;
            let width = s.measure(font, text);
            if width > style.zh_width as f32 {
                font.px = (font.px as f32 * style.zh_width as f32 / width)
                    .floor()
                    .max(1.) as i32;
            }
            let x = ((w - s.measure(font, text)) / 2.).round();
            s.caption(
                r(x, 0., w - x, h),
                text,
                font,
                alpha(p.foreground(false), p.text_opacity),
                stroke,
            );
            return;
        }
        let russian = p.show_russian && !frame.ru.is_empty();
        // Vinyl centres the currently visible pair as a block. A partially
        // revealed clause keeps its reserved band until the final arrives.
        let visible_rows = if frame.anchor {
            style.rows
        } else {
            frame.full.len()
        };
        let zh_block =
            visible_rows as f32 * style.zh_h + visible_rows.saturating_sub(1) as f32 * style.gap;
        let ru_block = if russian {
            style.ru_h - if visible_rows == 0 { style.gap } else { 0. }
        } else {
            0.
        };
        let top = (h - zh_block - ru_block) / 2.;
        if russian {
            let x = ((w - self.scroll_width) / 2.).max(style.pad) - self.source_shift as f32;
            let margin = (style.pad - style.ru.edge().ceil() - 2.).max(0.);
            s.clip(r(margin, 0., w - 2. * margin, h));
            s.caption(
                r(
                    x.round(),
                    top.round(),
                    self.scroll_width + 12.,
                    style.ru_h - style.gap,
                ),
                &frame.ru,
                style.ru,
                alpha(p.foreground(true), p.text_opacity),
                stroke,
            );
            s.unclip();
        }
        let mut y = top + ru_block;
        for (i, (text, row)) in frame.lines.iter().zip(&frame.full).enumerate() {
            let x = if i == 0 && frame.anchor {
                style.pad
            } else {
                ((w - s.measure(style.font, row)) / 2.).max(style.pad)
            };
            s.caption(
                r(x.round(), y.round(), w - x, style.zh_h),
                text,
                style.font,
                alpha(p.foreground(false), p.text_opacity),
                stroke,
            );
            y += style.zh_h + style.gap;
        }
    }
}
fn waiting_text(p: &Prefs, frame: &Frame) -> Option<&'static str> {
    (p.opacity == 0. && frame.ru.is_empty() && frame.lines.is_empty()).then(|| {
        Lang::new(&p.ui_language).t("等待语音输入…", "Waiting for speech…", "Ожидание речи…")
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// PrintWindow flattens layered HWNDs onto black. Supply alpha from the
    /// same renderer for the three built-in demo states. The capture tool
    /// checks every BGR byte against the live HWND before accepting the DIB.
    #[cfg(windows)]
    #[test]
    fn demo_layer_pixels() -> Result<()> {
        use std::io::Write;
        let dest = std::env::var_os("RU_ZH_DEMO_LAYERS").map(std::path::PathBuf::from);
        let display = Screen {
            x: 0,
            y: 0,
            w: 2048,
            h: 1200,
            dpi: 144,
        };
        for (name, bilingual, waiting) in [
            ("dual", true, false),
            ("mono", false, false),
            ("waiting", true, true),
        ] {
            let mut p = Prefs {
                ui_language: "zh".into(),
                show_russian: bilingual,
                text_outline: true,
                window_rect: Some([0, 0, 1638, 0]),
                ..Prefs::default()
            };
            if waiting {
                p.opacity = 0.;
            }
            if !bilingual {
                p.captions.layout = "single".into();
            }
            let mut overlay = Overlay::new(null_mut(), &p, display)?;
            if !waiting {
                let zh = "今天我们来学习线性算子。";
                overlay.frame = Frame {
                    index: 1,
                    ru: if bilingual {
                        "Сегодня мы изучим линейные операторы.".into()
                    } else {
                        String::new()
                    },
                    lines: vec![zh.into()],
                    full: vec![zh.into()],
                    anchor: false,
                };
                overlay.scroll_width = overlay.surface.measure(overlay.style.ru, &overlay.frame.ru);
            }
            overlay.draw(&p);
            overlay.surface.finish()?;
            let pixels = overlay.surface.read_pixels();
            assert_eq!(pixels[0] >> 24, 1);
            assert!(pixels.iter().any(|v| v >> 24 == 255));
            p.ui_mode = crate::config::UiMode::Light;
            p.ui_accent = crate::config::Accent::Custom(0xffbb00);
            overlay.draw(&p);
            overlay.surface.finish()?;
            assert!(
                pixels == overlay.surface.read_pixels(),
                "UI palette leaked into {name} captions"
            );
            if let Some(path) = &dest {
                let mut file = std::fs::File::create_new(path.join(format!("{name}.bgra")))?;
                file.write_all(
                    &pixels
                        .into_iter()
                        .flat_map(u32::to_le_bytes)
                        .collect::<Vec<_>>(),
                )?;
            }
        }
        Ok(())
    }

    #[test]
    fn waiting_message_only_before_visible_speech_on_a_clear_background() {
        let mut p = Prefs {
            opacity: 0.,
            ui_language: "zh".into(),
            ..Default::default()
        };
        let mut q = Reading::default();
        assert_eq!(waiting_text(&p, &q.frame()), Some("等待语音输入…"));
        q.preview("Начинаем".into());
        assert!(waiting_text(&p, &q.frame()).is_none());
        let final_frame = Frame {
            lines: vec!["开始".into()],
            ..Default::default()
        };
        assert!(waiting_text(&p, &final_frame).is_none());
        q.clear();
        assert!(waiting_text(&p, &q.frame()).is_some());
        assert_eq!(q.frame(), Frame::default());
        p.opacity = 0.01;
        assert!(waiting_text(&p, &q.frame()).is_none());
    }
    #[cfg(windows)]
    #[test]
    fn empty_overlay_has_no_added_border_background_or_sample() {
        let display = Screen {
            x: 0,
            y: 0,
            w: 1200,
            h: 800,
            dpi: 96,
        };
        for opacity in [0., 0.35, 0.88] {
            let p = Prefs {
                opacity,
                ui_language: "zh".into(),
                text_outline: true,
                show_russian: true,
                ..Prefs::default()
            };
            let overlay = Overlay::new(null_mut(), &p, display).unwrap();
            overlay.draw(&p);
            let s = &overlay.surface;
            s.finish().unwrap();
            let pixels = s.read_pixels();
            let w = s.width as usize;
            let h = s.height as usize;
            let middle = pixels[h / 2 * w + 16];
            if opacity == 0. {
                // The transparent margin stays draggable; only the centered text is visible.
                assert_eq!(middle, 0x01000000);
                assert!(pixels.iter().any(|&p| p >> 24 > 200));
                assert!(pixels.iter().enumerate().all(|(i, &v)| {
                    let (x, y) = (i % w, i / w);
                    (x > w / 5 && x < w * 4 / 5 && y > h / 4 && y < h * 3 / 4) || v == middle
                }));
            } else {
                // With a nonzero background only the configured fill remains.
                for row in pixels.chunks_exact(w).skip(12).take(h - 24) {
                    assert!(row[12..w - 12].iter().all(|v| *v == middle));
                }
            }
        }
    }
    #[test]
    fn negative_monitors_and_unplug() {
        let screen = Screen {
            x: 0,
            y: 0,
            w: 1920,
            h: 1040,
            dpi: 120,
        };
        let left = Screen { x: -1920, ..screen };
        let mut p = Prefs {
            window_rect: Some([-1600, 800, 1200, 0]),
            ..Default::default()
        };
        assert_eq!(nearest(&[screen, left], p.window_rect), 1);
        assert_eq!(nearest(&[screen], p.window_rect), 0);
        assert_eq!(rect(screen, &p)[0], 0);
        p.window_rect = Some(left.default_rect(&p));
        assert!(rect(left, &p)[0] < 0);
    }
}
