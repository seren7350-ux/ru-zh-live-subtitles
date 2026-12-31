use super::*;

impl View<'_> {
    pub(super) fn button(&mut self, b: R, a: A, label: &str, icon: Icon, enabled: bool) {
        let p = self.p;
        let hot = enabled && self.hot == Some(a);
        let down = hot && self.down == Some(a);
        let fg = if !enabled {
            p.dim
        } else if down {
            p.accent
        } else {
            p.text
        };
        let radius = if self.body {
            vinyl::CONTROL
        } else {
            vinyl::PANEL
        };
        let fill = if down {
            p.wash
        } else if hot {
            p.hover
        } else {
            p.raised
        };
        self.s.round(b, radius, fill);
        let mut font = self.font(15, true);
        // Keep captions legible before spending space on a redundant icon.
        let icon = if !label.is_empty() && self.s.measure(font, label) + 35. > b.w {
            Icon::None
        } else {
            icon
        };
        let room = b.w - if icon == Icon::None { 12. } else { 35. };
        while self.s.measure(font, label) > room && font.px > 13 {
            font.px -= 1;
        }
        if icon == Icon::None {
            self.s.text(b, label, font, fg, 1);
        } else if label.is_empty() {
            self.s.icon(b, icon, 19, fg);
        } else {
            let tw = self.s.measure(font, label).ceil().min(room);
            let left = b.cx() - (tw + 24.) / 2.;
            self.s.icon(r(left, b.y, 17., b.h), icon, 17, fg);
            self.s
                .text(r(left + 24., b.y, tw + 2., b.h), label, font, fg, 0);
        }
        if enabled {
            self.hit(a, b, b);
        }
    }

    pub(super) fn tile(&self, b: R) {
        let p = self.p;
        // Clip the panel itself to the viewport before drawing its corners.
        // The original row coordinates still govern scrolling and hit testing.
        let content = self.content();
        let top = b.y.max(content.y);
        let bottom = b.bottom().min(content.bottom());
        if top >= bottom {
            return;
        }
        self.s
            .round(r(b.x, top, b.w, bottom - top), p.radius, p.card);
    }

    pub(super) fn card(&mut self, height: f32) -> R {
        let b = r(self.x, self.y, self.cw, height);
        self.tile(b);
        self.y += height + vinyl::GAP;
        b
    }
    pub(super) fn section(&mut self, label: &str) {
        let offset = if self.y <= HEAD - self.scroll {
            vinyl::HEADING - vinyl::PANEL - 12.
        } else {
            (vinyl::HEADING - vinyl::GAP) / 2. - 12.
        };
        self.txt(
            r(self.x, self.y + offset, self.cw, 24.),
            label,
            16,
            true,
            self.p.text,
            0,
        );
        self.y += vinyl::HEADING;
    }
    pub(super) fn note(&mut self, label: &str) {
        self.fit(
            r(self.x, self.y - 4., self.cw, 24.),
            label,
            self.font(14, false),
            self.p.muted,
            0,
        );
        self.y += 32.;
    }

    pub(super) fn row(
        &self,
        b: R,
        top: f32,
        height: f32,
        label: &str,
        reserve: f32,
        enabled: bool,
    ) -> R {
        let row = r(b.x, b.y + top, b.w, height);
        let pad = vinyl::PAD;
        if top > 0. {
            self.s
                .rect(r(b.x + pad, row.y, b.w - 2. * pad, 1.), self.p.line);
        }
        let font = self.font(15, true);
        self.fit(
            r(b.x + pad, row.y, b.w - 2. * pad - reserve, height),
            label,
            font,
            if enabled { self.p.text } else { self.p.dim },
            0,
        );
        row
    }

    pub(super) fn switch(&mut self, row: R, a: A, enabled: bool) {
        let active = a.toggle_value(&self.m.p).expect("toggle action");
        let p = self.p;
        let (width, height, knob) = (40., 24., 9.);
        let t = r(
            row.right() - width - vinyl::PAD,
            row.cy() - height / 2.,
            width,
            height,
        );
        let hot = enabled && self.hot == Some(a);
        let knob = if self.down == Some(a) && hot {
            knob - 1.
        } else if hot {
            knob + 0.65
        } else {
            knob
        };
        let progress = self
            .switch_position
            .filter(|(action, _)| *action == a)
            .map_or(if active { 1. } else { 0. }, |(_, value)| value);
        let pos = t.x + height / 2. + (width - height) * progress;
        let handle = if active && enabled {
            if p.needs_edge {
                self.s.pill(t, p.accent);
                self.s.pill(t.inset(1.), p.fill);
            } else {
                self.s.pill(t, p.fill);
            }
            p.on_accent
        } else {
            self.s.pill(t, if hot { p.dim } else { p.track });
            if enabled { 0xffffffff } else { p.muted }
        };
        self.s.dot(pos, t.cy(), knob, handle);
        self.hit_if(enabled, a, row, t);
    }

    fn hit_if(&mut self, enabled: bool, a: A, area: R, track: R) {
        if enabled {
            self.hit(a, area, track);
        }
    }
    pub(super) fn setting(&mut self, b: R, top: f32, a: A, label: &str, enabled: bool) {
        if enabled && self.hot == Some(a) {
            let hover = r(b.x, b.y + top, b.w, 52.).inset(4.);
            self.s.round(
                hover,
                vinyl::PANEL - 4.,
                if self.down == Some(a) {
                    self.p.wash
                } else {
                    self.p.subtle
                },
            );
        }
        let row = self.row(b, top, 52., label, 55., enabled);
        self.switch(row, a, enabled);
    }
    pub(super) fn tabs(&mut self, b: R, items: &[(A, &str)], selected: A, enabled: bool) {
        let p = self.p;
        let rad = if self.body {
            vinyl::CONTROL
        } else {
            vinyl::PANEL
        };
        self.s.round(b, rad, p.segmented);
        let inset = 4.;
        let inner = rad - inset;
        let width = (b.w - 2. * inset) / items.len() as f32;
        for (i, &(a, label)) in items.iter().enumerate() {
            let button = r(
                b.x + inset + i as f32 * width,
                b.y + inset,
                width,
                b.h - 2. * inset,
            );
            let picked = selected == a;
            let hot = enabled && self.hot == Some(a);
            if hot && self.down == Some(a) {
                self.s.round(button, inner, p.wash);
            } else if picked {
                self.s.round(button, inner, p.selected);
            } else if hot {
                self.s.round(button, inner, p.subtle);
            }
            self.fit(
                button.inset(1.),
                label,
                self.font(14, picked),
                if !enabled {
                    p.dim
                } else if picked {
                    p.text
                } else {
                    p.muted
                },
                1,
            );
            self.hit_if(enabled, a, button, button);
        }
    }
}
