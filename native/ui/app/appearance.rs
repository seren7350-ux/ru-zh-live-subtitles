use super::{A, App, Dialog, Duration, Instant};
use crate::config::{Accent, UiMode};
#[cfg(target_os = "macos")]
use crate::ui::input::*;
#[cfg(windows)]
use windows_sys::Win32::UI::Input::KeyboardAndMouse::*;

impl App {
    pub(crate) fn dismiss_theme(&mut self, keyboard: bool) {
        if self.m.theme_open {
            self.m.theme_open = false;
            self.focus = keyboard.then_some(A::Theme);
            self.hot = None;
            self.press = None;
            self.dirty = true;
        }
    }

    /// A change of chrome must never reflow the current caption, reset its
    /// reading clock, clear a notice or restart a worker.
    pub(super) fn change_ui(&mut self, mode: Option<UiMode>, accent: Option<Accent>) {
        let p = &mut self.m.p;
        if mode.unwrap_or(p.ui_mode) == p.ui_mode && accent.unwrap_or(p.ui_accent) == p.ui_accent {
            return;
        }
        if let Some(mode) = mode
            && mode != p.ui_mode
        {
            p.ui_mode = mode;
            crate::ui::frame_colors(self.hwnd, p);
        }
        if let Some(accent) = accent {
            p.ui_accent = accent;
        }
        self.save_at = Some(Instant::now() + Duration::from_millis(500));
        self.dirty = true;
    }

    pub(super) fn theme_action(&mut self, a: A) {
        match a {
            A::Theme if self.m.theme_open => self.dismiss_theme(false),
            A::Theme => {
                self.m.theme_open = true;
                self.focus = self.focus.map(|_| A::UiMode(self.m.p.ui_mode));
                self.hot = None;
                self.dirty = true;
            }
            A::UiMode(mode) => self.change_ui(Some(mode), None),
            A::Accent(accent) => self.change_ui(None, Some(accent)),
            A::CustomAccent => {
                self.dismiss_theme(self.focus.is_some());
                self.dialog = Some(Dialog::Accent(self.m.p.ui_accent.source(self.m.p.ui_mode)));
            }
            _ => {}
        }
    }

    fn accent_action(&self) -> A {
        match self.m.p.ui_accent {
            Accent::Custom(_) => A::CustomAccent,
            preset => A::Accent(preset),
        }
    }

    pub(super) fn theme_key(&mut self, key: u16, shift: bool) -> bool {
        let mode = A::UiMode(self.m.p.ui_mode);
        let focus = self.focus.unwrap_or(mode);
        let color = self.accent_action();
        self.hot = None;
        let next = match key {
            VK_ESCAPE => {
                self.dismiss_theme(self.focus.is_some());
                return true;
            }
            VK_TAB => {
                // Tab between groups. Arrow keys select within a group.
                match (focus, shift) {
                    (A::UiMode(_), true) => A::CustomAccent,
                    (A::UiMode(_), false) => color,
                    (A::Accent(_), false) => A::CustomAccent,
                    (A::CustomAccent, true) if color != A::CustomAccent => color,
                    _ => mode,
                }
            }
            VK_UP | VK_DOWN => {
                if matches!(focus, A::UiMode(_)) {
                    color
                } else {
                    mode
                }
            }
            VK_LEFT | VK_RIGHT => {
                let action = if matches!(focus, A::UiMode(_)) {
                    A::UiMode(if key == VK_LEFT {
                        UiMode::Light
                    } else {
                        UiMode::Dark
                    })
                } else {
                    let choices = Accent::ALL;
                    let len = choices.len();
                    let current = choices.iter().position(|&c| focus == A::Accent(c));
                    let index = if key == VK_LEFT {
                        (current.unwrap_or(0) + len - 1) % len
                    } else {
                        (current.unwrap_or(len - 1) + 1) % len
                    };
                    A::Accent(choices[index])
                };
                self.theme_action(action);
                action
            }
            VK_RETURN | VK_SPACE => {
                self.theme_action(focus);
                return true;
            }
            VK_PRIOR | VK_NEXT | VK_HOME | VK_END => return true,
            _ => return false,
        };
        self.focus = Some(next);
        self.dirty = true;
        true
    }
}
