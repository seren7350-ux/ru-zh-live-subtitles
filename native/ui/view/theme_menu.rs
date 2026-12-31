//! A single, anchored appearance popover drawn in the main HWND.
use super::*;
use crate::config::{Accent, UiMode};

const MENU_WIDTH: f32 = 328.;
const MENU_HEIGHT: f32 = 144.;

fn button_top(height: f32) -> f32 {
    height - FOOT - 2. * vinyl::HEADER_HEIGHT - vinyl::INNER
}

pub(in crate::ui) fn theme_bounds(height: f32) -> R {
    r(
        vinyl::INSET,
        button_top(height) - vinyl::INNER - MENU_HEIGHT,
        MENU_WIDTH,
        MENU_HEIGHT,
    )
}

impl View<'_> {
    pub(super) fn theme_button(&mut self, full: bool) {
        let (s, p, l) = (self.s, self.p, self.l);
        let b = r(
            vinyl::INSET,
            button_top(self.h),
            self.rail - vinyl::INSET,
            vinyl::HEADER_HEIGHT,
        );
        let open = self.m.theme_open;
        let hot = self.hot == Some(A::Theme);
        let fill = if open || hot && self.down == Some(A::Theme) {
            p.wash
        } else if hot {
            p.hover
        } else {
            p.card
        };
        s.round(b, vinyl::PANEL, fill);
        let icon = if self.m.p.ui_mode == UiMode::Dark {
            Icon::Moon
        } else {
            Icon::Sun
        };
        let area = if full { r(b.x + 11., b.y, 20., b.h) } else { b };
        s.icon(
            area,
            icon,
            19,
            if open || !full { p.accent } else { p.text },
        );
        if full {
            self.fit(
                r(b.x + 40., b.y, b.w - 94., b.h),
                l.t("界面外观", "Theme", "Оформление"),
                self.font(14, true),
                p.text,
                0,
            );
            if p.needs_edge {
                s.dot(b.right() - 40., b.cy(), 7., p.accent);
            }
            s.dot(b.right() - 40., b.cy(), 6., p.fill);
            s.icon(
                r(b.right() - 26., b.y, 16., b.h),
                if open {
                    Icon::ChevronDown
                } else {
                    Icon::ChevronUp
                },
                14,
                p.muted,
            );
        }
        self.hit(A::Theme, b, b);
    }

    pub(super) fn theme_menu(&mut self) {
        let (p, s, l) = (self.p, self.s, self.l);
        let mode = self.m.p.ui_mode;
        let b = theme_bounds(self.h);
        let radius = vinyl::PANEL + 4.;
        // A soft falloff, cached with the other continuous outlines.
        for step in (1..=10).rev() {
            let spread = step as f32;
            let mut shadow = b.inset(-spread);
            shadow.y += 1.5 + spread * 0.18;
            let opacity = 0.018 * (1. - spread / 12.);
            s.round(shadow, radius + spread, alpha(0x101321, opacity.into()));
        }
        s.round(b, radius, p.popover);
        s.border(b.inset(0.5), radius - 0.5, 1., p.border);
        let tabs = r(b.x + 8., b.y + 8., b.w - 16., 44.);
        s.round(tabs, radius - 8., p.segmented);
        let width = (tabs.w - 8.) / 2.;
        for (i, (value, icon, label)) in [
            (UiMode::Light, Icon::Sun, l.t("浅色", "Light", "Светлая")),
            (UiMode::Dark, Icon::Moon, l.t("深色", "Dark", "Тёмная")),
        ]
        .into_iter()
        .enumerate()
        {
            let a = A::UiMode(value);
            let current = mode == value;
            let hot = self.hot == Some(a);
            let button = r(
                tabs.x + 4. + i as f32 * width,
                tabs.y + 4.,
                width,
                tabs.h - 8.,
            );
            let fill = if hot && self.down == Some(a) {
                p.wash
            } else if current {
                p.selected
            } else {
                p.subtle
            };
            if current || hot {
                s.round(button, vinyl::CONTROL, fill);
            }
            let font = self.font(15, current);
            let text_w = s.measure(font, label).ceil();
            let x = button.cx() - (text_w + 26.) / 2.;
            s.icon(
                r(x, button.y, 18., button.h),
                icon,
                18,
                if current { p.accent } else { p.muted },
            );
            s.text(
                r(x + 26., button.y, text_w + 3., button.h),
                label,
                font,
                if current { p.text } else { p.muted },
                0,
            );
            self.hit(a, button, button);
        }
        let selected = self.m.p.ui_accent;
        let label = match self.hot.or(self.focus) {
            Some(A::Accent(c)) => c.name(l).to_owned(),
            Some(A::CustomAccent) => l.t("自定义…", "Custom…", "Свой цвет…").to_owned(),
            _ => match selected {
                Accent::Custom(c) => format!("#{c:06X}"),
                _ => selected.name(l).to_owned(),
            },
        };
        self.txt(
            r(b.x + 20., b.y + 62., 139., 24.),
            l.t("主题色", "Accent color", "Цвет акцента"),
            15,
            true,
            p.text,
            0,
        );
        self.fit(
            r(b.x + 162., b.y + 62., b.w - 182., 24.),
            &label,
            self.font(14, false),
            p.muted,
            2,
        );
        let step = (b.w - 24.) / (Accent::ALL.len() + 1) as f32;
        for (i, accent) in Accent::ALL.into_iter().map(Some).chain([None]).enumerate() {
            let a = accent.map_or(A::CustomAccent, A::Accent);
            let active = accent.map_or(matches!(selected, Accent::Custom(_)), |c| c == selected);
            let area = r(b.x + 12. + i as f32 * step, b.y + 91., step, 40.);
            let hot = self.hot == Some(a);
            let (x, y) = (area.cx(), area.cy());
            let dot = if hot && self.down == Some(a) {
                11.
            } else if hot {
                13.
            } else {
                12.
            };
            let tone = rgb(accent.unwrap_or(selected).source(mode));
            if self.focus == Some(a) {
                s.dot(x, y, 18., p.text);
                s.dot(x, y, 15., p.popover);
            } else if active {
                s.dot(x, y, 17., p.accent);
                s.dot(x, y, 15., p.popover);
            } else if hot {
                s.dot(x, y, 17., p.subtle);
            }
            if accent.is_some() || active {
                if active && p.needs_edge {
                    s.dot(x, y, dot + 0.75, alpha(p.text, 0.35));
                }
                s.dot(x, y, dot, tone);
                if active {
                    s.icon(area, Icon::Check, 14, p.on_accent);
                }
            } else {
                s.dot(x, y, dot + 1., if hot { p.hover } else { p.raised });
                s.icon(area, Icon::Palette, 17, p.text);
            }
            self.hit(a, area, area);
        }
    }
}
