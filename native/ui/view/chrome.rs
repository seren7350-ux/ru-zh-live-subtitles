use super::*;

impl View<'_> {
    pub(super) fn navigation(&mut self) {
        let l = self.l;
        let body = self.h - vinyl::FOOT;
        let full = self.w >= vinyl::FULL_RAIL;
        let top = 2. * vinyl::OUTER;
        self.brand(vinyl::OUTER, full);
        let margin = vinyl::INSET;
        let inner_w = self.rail - margin;
        let step = ((body - top - 100.) / 5.).clamp(32., 48.);
        for (i, page) in Page::ALL.into_iter().enumerate() {
            let slot = r(margin, top + i as f32 * step, inner_w, (step - 4.).min(40.));
            self.nav_item(page, slot, full);
        }
        self.theme_button(full);
        let lang = r(
            margin,
            body - vinyl::HEADER_HEIGHT,
            inner_w,
            vinyl::HEADER_HEIGHT,
        );
        if full {
            self.tabs(
                lang,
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
                lang,
                A::Language(l.t("en", "ru", "zh")),
                l.t("中", "EN", "RU"),
                Icon::None,
                true,
            );
        }
    }

    fn brand(&self, cy: f32, full: bool) {
        let (s, p) = (self.s, self.p);
        let tile = vinyl::brand();
        s.round(tile, vinyl::PANEL, p.text);
        s.icon(tile, Icon::Wave, 25, p.base);
        if full {
            let name = self.l.title();
            let label = r(
                tile.right() + 10.,
                cy - 22.,
                self.rail - tile.right() - 16.,
                44.,
            );
            self.fit(label, name, self.font(18, true), p.text, 0);
        }
    }

    fn nav_item(&mut self, page: Page, b: R, full: bool) {
        let (s, p, l) = (self.s, self.p, self.l);
        let a = A::Page(page);
        let active = self.m.page == page;
        let hot = self.hot == Some(a);
        if active || hot {
            s.round(
                b,
                vinyl::PANEL,
                if self.down == Some(a) && hot {
                    p.wash
                } else if active {
                    p.nav
                } else {
                    p.subtle
                },
            );
        }
        let fg = if active || hot { p.text } else { p.muted };
        let ico = if full { r(b.x + 11., b.y, 20., b.h) } else { b };
        s.icon(ico, page.glyph(), 19, if active { p.accent } else { fg });
        if full {
            let label = r(b.x + 40., b.y, b.w - 45., b.h);
            self.fit(label, page.title(l), self.font(15, active), fg, 0);
        }
        self.hit(a, b, b);
    }

    pub(super) fn window_buttons(&mut self) {
        let s = self.s;
        for action in [A::Minimize, A::CloseWindow] {
            let close = action == A::CloseWindow;
            let slot = vinyl::window_control(self.w, close);
            let hot = self.hot == Some(action);
            let down = self.down == Some(action) && hot;
            let color = if close && hot {
                if down { 0xffad251f } else { 0xffc42b1c }
            } else if down {
                self.p.wash
            } else if hot {
                self.p.hover
            } else {
                alpha(self.p.text, 0.065)
            };
            let ink = if close && hot {
                0xffffffff
            } else if hot {
                self.p.text
            } else {
                self.p.muted
            };
            let (x, y) = (slot.cx(), slot.cy());
            s.round(slot, vinyl::PANEL, color);
            if close {
                s.line(ink, 1.5, x - 4.5, y - 4.5, x + 4.5, y + 4.5);
                s.line(ink, 1.5, x - 4.5, y + 4.5, x + 4.5, y - 4.5);
            } else {
                s.line(ink, 1.5, x - 5.5, y, x + 5.5, y);
            }
            self.hit(action, slot, slot);
        }
    }

    pub(super) fn header(&mut self) {
        let (m, p, l) = (self.m, self.p, self.l);
        let x = self.x;
        let w = vinyl::header_right(self.w) - x;
        let button =
            |offset: f32, width: f32| r(x + w - offset, vinyl::INSET, width, vinyl::HEADER_HEIGHT);
        let reserve = match m.page {
            Page::Mic => 252.,
            Page::Style | Page::Engine => 124.,
            Page::Files => 110.,
            Page::Keys => 0.,
        };
        let label = r(x, 0., w - reserve, vinyl::OUTER * 2.);
        self.fit(
            label,
            m.page.title(l),
            self.font(31, true).with_weight(740),
            p.text,
            0,
        );
        let reset = action_label(A::Reset, l);
        match m.page {
            Page::Style | Page::Engine => self.button(
                button(112., 112.),
                A::Reset,
                reset,
                Icon::Reset,
                m.page == Page::Style || !m.active(),
            ),
            Page::Mic => {
                let enabled = !m.active() && !m.querying;
                self.button(button(241., 112.), A::Reset, reset, Icon::Reset, enabled);
                self.button(
                    button(121., 121.),
                    A::Refresh,
                    l.t("刷新设备", "Refresh", "Обновить"),
                    Icon::Refresh,
                    enabled,
                );
            }
            Page::Files => self.txt(
                r(x + w - 95., 0., 95., label.h),
                env!("CARGO_PKG_VERSION"),
                14,
                false,
                p.muted,
                2,
            ),
            Page::Keys => {}
        }
    }

    pub(super) fn compact_footer(&self) -> bool {
        !vinyl::wide(self.w, self.cw)
    }

    pub(super) fn footer(&mut self) {
        let (s, m, l, p) = (self.s, self.m, self.l, self.p);
        let tight = self.compact_footer();
        let bar = vinyl::Bar::new(self.w, self.h, self.x, self.cw, self.l);
        s.round(bar.dock, vinyl::PANEL, p.card);
        let tile = bar.artwork();
        s.gradient(tile, vinyl::CONTROL, p.art[0], p.art[1]);
        s.icon(tile, Icon::Wave, 25, 0xff191721);
        self.status(
            tile.right() + 12.,
            bar.dock.right() - vinyl::PAD,
            bar.dock.cy() - 40.,
        );
        let (clear, hide, run) = (bar.clear, bar.hide, bar.run);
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
        let (title, icon) = match m.phase {
            Phase::Idle => (
                if m.demo {
                    l.t("启动演示", "Run demo", "Демо")
                } else {
                    l.t("开始监听", "Start", "Начать")
                },
                Icon::Mic,
            ),
            Phase::Checking | Phase::Loading => (l.t("取消准备", "Cancel", "Отмена"), Icon::Cancel),
            Phase::Listening if m.demo => (l.t("停止演示", "Stop demo", "Стоп"), Icon::Stop),
            Phase::Listening => (l.t("停止监听", "Stop", "Стоп"), Icon::Stop),
            Phase::Stopping => (l.t("停止中", "Stopping", "Остановка"), Icon::Stop),
        };
        let active = m.active();
        let fill = if active { p.stop } else { p.fill };
        let ink = if active { p.on_stop } else { p.on_accent };
        let radius = vinyl::PANEL;
        s.round(run, radius, fill);
        if !active && p.needs_edge {
            s.border(run.inset(0.5), radius - 0.5, 1., p.accent);
        }
        if self.hot == Some(A::Start) {
            s.round(
                run,
                radius,
                alpha(
                    if ink == 0xffffffff { 0 } else { 0xffffff },
                    if self.down == Some(A::Start) {
                        0.14
                    } else {
                        0.07
                    },
                ),
            );
        }
        let key = vinyl::keycap(run);
        let show_key = s.measure(self.font(14, true), title) + 38. <= key.x - run.x;
        let right = if show_key { key.x } else { run.right() };
        let area = r(run.x, run.y, right - run.x, run.h);
        let mut face = self.font(16, true);
        while face.px > 13 && s.measure(face, title) > area.w - 38. {
            face.px -= 1;
        }
        let tw = s.measure(face, title).ceil().min(area.w - 34.);
        let start = area.cx() - (tw + 26.) / 2.;
        s.icon(r(start, run.y, 20., run.h), icon, 20, ink);
        s.text(r(start + 26., run.y, tw + 2., run.h), title, face, ink, 0);
        if show_key {
            let cap = if ink == 0xffffffff {
                0x1a000000
            } else {
                0x36ffffff
            };
            s.round(key, vinyl::CONTROL, cap);
            s.text(key, "F8", Font::ui(13, true), ink, 1);
        }
        if m.phase != Phase::Stopping {
            self.hit(A::Start, run, run);
        }
    }

    fn status(&self, left: f32, right: f32, y: f32) {
        let (s, m, l, p) = (self.s, self.m, self.l, self.p);
        let available = right - left;
        let preparing = m.preparation_label();
        let label = preparing.as_deref().unwrap_or_else(|| m.status());
        let font = self.font(15, true);
        let w = s.measure(font, label).ceil() + 5.;
        self.fit(
            r(left, y + 16., w.min(available), 25.),
            label,
            font,
            p.text,
            0,
        );
        if preparing.is_none() && m.active() && w + 70. <= available {
            s.text(
                r(left + w + 6., y + 16., 74., 25.),
                &duration(m.elapsed),
                Font::ui(14, false),
                p.muted,
                0,
            );
        }
        if m.phase == Phase::Listening && !m.demo && available > w + 162. {
            let amp = if m.stats.level > 0. {
                (m.stats.level.log10() * 0.43 + 1.4).clamp(0., 1.)
            } else {
                0.
            };
            for i in 0..16 {
                let on = (i as f32) < amp * 16.;
                s.round(
                    r(right - 78. + i as f32 * 5., y + 23., 3., 11.),
                    1.5,
                    if on { p.live } else { p.track },
                );
            }
        }
        let note = r(left, y + 40., available, 24.);
        if let Some((msg, error)) = m.message() {
            self.fit(
                note,
                &msg,
                self.font(14, false),
                if error { p.warn } else { p.live },
                0,
            );
        } else {
            let source = if m.device.gpu() {
                format!("GPU · {}", m.device.name)
            } else if !m.device.device.is_empty() {
                "CPU · Hy-MT3".into()
            } else if m.demo {
                l.t("不使用麦克风", "No microphone", "Без микрофона").into()
            } else if m.p.microphone_name.is_empty() {
                l.t("系统默认麦克风", "System microphone", "Системный микрофон")
                    .into()
            } else {
                m.p.microphone_name.clone()
            };
            let text = if m.stats.translated > 0 {
                let count = m.stats.translated;
                let unit = l.t(
                    "条字幕",
                    if count == 1 { "caption" } else { "captions" },
                    "субт.",
                );
                format!("{source}  ·  {count} {unit}")
            } else {
                source
            };
            self.fit(note, &text, self.font(14, false), p.muted, 0);
        }
    }
}
fn duration(seconds: u64) -> String {
    if seconds >= 3600 {
        format!(
            "{:02}:{:02}:{:02}",
            seconds / 3600,
            seconds / 60 % 60,
            seconds % 60
        )
    } else {
        format!("{:02}:{:02}", seconds / 60, seconds % 60)
    }
}
