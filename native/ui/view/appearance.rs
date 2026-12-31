//! Two columns at desktop widths, a single scrollable list on smaller screens.
use super::*;

impl View<'_> {
    pub(super) fn appearance(&mut self) {
        if vinyl::wide(self.w, self.cw) {
            self.columns();
        } else {
            self.list();
        }
    }

    fn columns(&mut self) {
        let p = &self.m.p;
        let l = self.l;
        let (width, right) = vinyl::columns(self.x, self.cw);
        let (left, top) = (self.x, self.y);
        let tone_rows = if !p.text_outline {
            2.
        } else if p.auto_outline_color {
            3.
        } else {
            4.
        };
        let lower_rows: f32 = if p.show_russian { 3. } else { 2. };
        let lower_rows = lower_rows.max(tone_rows);
        let heading = vinyl::HEADING;
        let avail = self.h - HEAD - vinyl::FOOT - 2. * heading - vinyl::PAD;
        let row = (avail / (3. + lower_rows)).clamp(44., 100.);
        let upper = (3. * row).round();
        let lower = (row * (3. + lower_rows)).floor() - upper;
        let second = top + heading + upper + vinyl::PAD;
        let (s, font, ink) = (self.s, self.font(17, true), self.p.text);
        let title = |x, y, text: &str| {
            let cy = if y == top {
                top + heading - vinyl::PANEL
            } else {
                y + (heading - vinyl::PAD) / 2.
            };
            s.text(r(x, cy - 12., width, 24.), text, font, ink, 0);
        };
        title(left, top, l.t("字幕布局", "Layout", "Расположение"));
        let layout = r(left, top + heading, width, upper);
        self.tile(layout);
        for (i, a) in [A::Russian, A::Double, A::AutoHeight]
            .into_iter()
            .enumerate()
        {
            self.style_row(
                r(left, layout.y + i as f32 * upper / 3., width, upper / 3.),
                a,
                i > 0,
            );
        }
        title(right, top, l.t("不透明度", "Opacity", "Непрозрачность"));
        let opacity = r(right, layout.y, width, upper);
        self.tile(opacity);
        for (i, a) in [A::TextAlpha, A::BgAlpha].into_iter().enumerate() {
            self.tall_slider(
                r(right, opacity.y + i as f32 * upper / 2., width, upper / 2.),
                a,
            );
        }

        title(left, second, l.t("字号", "Type size", "Размер шрифта"));
        let fonts = r(left, second + heading, width, lower);
        self.tile(fonts);
        let step = if p.show_russian { lower / 2. } else { lower };
        self.tall_slider(r(left, fonts.y, width, step), A::Size);
        if p.show_russian {
            self.tall_slider(r(left, fonts.y + step, width, step), A::RuSize);
        }
        title(
            right,
            second,
            l.t("文字颜色与描边", "Color & outline", "Цвет и обводка"),
        );
        let colors = r(right, fonts.y, width, lower);
        self.tile(colors);
        let h = lower / tone_rows;
        self.swatches(r(right + vinyl::PAD, colors.y, width - 2. * vinyl::PAD, h));
        for (i, a) in [A::Outline, A::AutoStroke, A::Stroke]
            .into_iter()
            .take(tone_rows as usize - 1)
            .enumerate()
        {
            self.style_row(r(right, colors.y + (i + 1) as f32 * h, width, h), a, true);
        }
        self.y = fonts.bottom();
    }

    fn list(&mut self) {
        use A::{
            AutoHeight, AutoStroke, BgAlpha, Color, Double, Outline, RuSize, Russian, Size, Stroke,
            TextAlpha,
        };
        let p = &self.m.p;
        let mut type_rows = vec![Russian, Size];
        if p.show_russian {
            type_rows.push(RuSize);
        }
        type_rows.push(AutoHeight);
        let mut edge_rows = vec![Double, Outline];
        if p.text_outline {
            edge_rows.push(AutoStroke);
            if !p.auto_outline_color {
                edge_rows.push(Stroke);
            }
        }
        let color_rows = vec![Color(0), TextAlpha, BgAlpha];
        let groups = [type_rows, color_rows, edge_rows];
        let gap = vinyl::GAP;
        let rows = groups.iter().map(Vec::len).sum::<usize>() as f32;
        let gaps = (groups.len() - 1) as f32;
        let available = self.h - HEAD - FOOT;
        let mut height = ((available - gaps * gap) / rows).floor().clamp(46., 58.);
        if rows * height + gaps * gap > available {
            // End the opening viewport on a whole setting wherever possible.
            // A partially visible row remains available by scrolling.
            let mut count = 0.;
            for (i, group) in groups.iter().enumerate() {
                for _ in group {
                    count += 1.;
                    let fit = (available - i as f32 * gap) / count;
                    if (44.0..=58.0).contains(&fit) {
                        height = fit;
                    }
                }
            }
        }
        for group in groups {
            let b = r(self.x, self.y, self.cw, height * group.len() as f32);
            self.tile(b);
            for (i, a) in group.iter().enumerate() {
                let row = r(b.x, b.y + i as f32 * height, b.w, height);
                self.style_row(row, *a, i > 0);
            }
            self.y = b.bottom() + gap;
        }
        self.y -= gap;
    }

    fn style_row(&mut self, row: R, a: A, rule: bool) {
        let (s, l, p, t) = (self.s, self.l, &self.m.p, self.p);
        let pad = vinyl::PAD;
        let left = row.x + pad;
        let mut name = match a {
            A::Russian => l.t(
                "同时显示俄文原文",
                "Show Russian source",
                "Показывать оригинал",
            ),
            A::AutoHeight => l.t("随字号自动调整高度", "Automatic height", "Высота по шрифту"),
            A::Double => l.t(
                "允许中文显示两行",
                "Allow two Chinese lines",
                "Две строки перевода",
            ),
            A::Outline => l.t("文字描边", "Text outline", "Обводка текста"),
            A::AutoStroke => l.t(
                "自动选择描边颜色",
                "Automatic outline color",
                "Автоцвет обводки",
            ),
            A::Stroke => l.t("描边颜色", "Outline color", "Цвет обводки"),
            A::Color(_) => l.t("文字颜色", "Text color", "Цвет текста"),
            _ => "",
        };
        if rule {
            s.rect(r(row.x + pad, row.y, row.w - 2. * pad, 1.), t.line);
        }
        if self.hot == Some(a) && !a.drag() {
            s.round(
                row.inset(4.),
                vinyl::PANEL - 4.,
                if self.down == Some(a) {
                    t.wash
                } else {
                    t.subtle
                },
            );
        }
        let mut end = row.right() - 70.;
        if a.drag() {
            let (label, v, value) = self.slider_value(a, false);
            name = label;
            let width = (row.w * 0.47)
                .min(360.)
                .min(row.right() - left - 260.)
                .max(90.);
            let offset = pad + 55. + vinyl::GAP;
            let track = r(row.right() - width - offset, row.cy() - 2., width, 4.);
            end = track.x - 16.;
            self.track(a, track, v);
            self.number(r(row.right() - pad - 55., row.cy() - 14., 55., 28.), &value);
        } else if matches!(a, A::Color(_)) {
            let width = (row.w * 0.58).clamp(238., 281.);
            end = row.right() - width - 30.;
            self.swatches(r(row.right() - pad - width, row.y, width, row.h));
        } else if a == A::Stroke {
            let b = r(row.right() - pad - 108., row.cy() - 16., 108., 32.);
            let bg = if self.hot == Some(a) {
                t.hover
            } else {
                t.raised
            };
            s.round(b, t.button, bg);
            s.border(b.inset(0.5), t.button - 0.5, 1., t.border);
            s.dot(b.x + 16., b.cy(), 8., t.track);
            s.dot(b.x + 16., b.cy(), 7., rgb(p.stroke()));
            s.text(
                r(b.x + 27., b.y, b.w - 31., b.h),
                &p.outline_color.to_uppercase(),
                Font::ui(14, true),
                t.text,
                1,
            );
            self.hit(a, b, b);
            end = b.x - 8.;
        } else {
            self.switch(row, a, true);
        }
        self.fit(
            r(left, row.y, end - left, row.h),
            name,
            self.font(15, true),
            t.text,
            0,
        );
    }

    fn swatches(&mut self, b: R) {
        let (s, m, p) = (self.s, self.m, self.p);
        let custom = 42.;
        let end_space = custom * 0.5 + 16.;
        let step = (b.w - end_space) / COLORS.len() as f32;
        let radius = (step * 0.31).clamp(8.5, 11.5);
        for (i, tone) in COLORS.into_iter().enumerate() {
            let a = A::Color(i);
            let selected = if i == 0 {
                m.p.text_color.is_none()
            } else {
                m.p.text_color.is_some() && m.p.foreground(false) == tone
            };
            let cx = b.x + 16. + i as f32 * step;
            let width = step.min(36.);
            let area = r(cx - width / 2., b.cy() - 18., width, 36.);
            let (x, y) = (area.cx(), area.cy());
            if self.focus == Some(a) {
                s.dot(x, y, radius + 5., p.text);
                s.dot(x, y, radius + 2., p.card);
            } else if selected || self.hot == Some(a) {
                s.dot(x, y, radius + 4., if selected { p.accent } else { p.dim });
                s.dot(x, y, radius + 2., p.card);
            }
            s.dot(
                x,
                y,
                radius + 1.,
                alpha(p.text, if tone == 0xffffff { 0.32 } else { 0.24 }),
            );
            let pressed = self.down == Some(a) && self.hot == Some(a);
            s.dot(x, y, if pressed { radius - 1. } else { radius }, rgb(tone));
            if i == 0 {
                s.text(area, "A", Font::ui(13, true), 0xff17171b, 1);
            } else if selected {
                s.icon(area, Icon::Check, 13, 0xff14151b);
            }
            self.hit(a, area, area);
        }
        let pick = r(b.right() - custom, b.cy() - 16., custom, 32.);
        self.button(pick, A::CustomColor, "", Icon::Palette, true);
        if m.p.text_color.is_some() && !COLORS.contains(&m.p.foreground(false)) {
            s.border(
                pick.inset(1.),
                self.p.button,
                2.,
                rgb(m.p.foreground(false)),
            );
        }
    }
    fn slider_value(&self, a: A, compact: bool) -> (&'static str, f32, String) {
        let l = self.l;
        let level = a.slider(&self.m.p).expect("slider action");
        let label = match (a, compact) {
            (A::Size, true) => l.t("中文", "Chinese", "Китайский"),
            (A::Size, false) => l.t("中文字号", "Chinese size", "Китайский шрифт"),
            (A::RuSize, true) => l.t("俄文", "Russian", "Русский"),
            (A::RuSize, false) => l.t("俄文字号", "Russian size", "Русский шрифт"),
            (A::TextAlpha, true) => l.t("文字", "Text", "Текст"),
            (A::TextAlpha, false) => l.t("文字不透明度", "Text opacity", "Видимость текста"),
            (A::BgAlpha, true) => l.t("背景", "Background", "Фон"),
            (A::BgAlpha, false) => l.t("背景不透明度", "Background opacity", "Видимость фона"),
            _ => unreachable!(),
        };
        let value = if matches!(a, A::TextAlpha | A::BgAlpha) {
            format!("{}%", level.value)
        } else {
            level.value.to_string()
        };
        (label, level.fraction(), value)
    }
    fn number(&self, b: R, value: &str) {
        let p = self.p;
        self.s.round(b, vinyl::CONTROL, p.raised);
        self.s.text(b, value, Font::ui(14, true), p.text, 1);
    }
    fn tall_slider(&mut self, b: R, a: A) {
        let (label, v, value) = self.slider_value(a, true);
        let centre = b.cy();
        let half = (b.h * 0.19).clamp(16., 23.);
        self.txt(
            r(b.x + vinyl::PAD, centre - half - 15., b.w - 112., 30.),
            label,
            15,
            true,
            self.p.text,
            0,
        );
        self.number(
            r(b.right() - vinyl::PAD - 56., centre - half - 14., 56., 28.),
            &value,
        );
        let pad = vinyl::PAD + 7.;
        self.track(a, r(b.x + pad, centre + half - 2., b.w - 2. * pad, 4.), v);
    }
    fn track(&mut self, a: A, t: R, v: f32) {
        let (s, p) = (self.s, self.p);
        let x = t.x + t.w * v.clamp(0., 1.);
        let y = t.cy();
        let active = self.hot == Some(a) || self.down == Some(a) || self.focus == Some(a);
        let thickness = 6.;
        let bar = r(t.x, y - thickness / 2., t.w, thickness);
        s.round(bar, 3., p.track);
        let filled = r(bar.x, bar.y, x - t.x, bar.h);
        if p.needs_edge {
            s.round(filled, 3., p.accent);
            s.round(filled.inset(1.), 2., p.fill);
        } else {
            s.round(filled, 3., p.fill);
        }
        if active {
            s.dot(x, y, 13., alpha(p.accent, 0.22));
        }
        if self.focus == Some(a) {
            s.dot(x, y, 11., p.accent);
            s.dot(x, y, 9.5, p.card);
        }
        if self.m.p.ui_mode == crate::config::UiMode::Light {
            s.dot(x, y + 1., 8.5, 0x14101930);
            s.dot(x, y, 8., 0xffb6bac6);
            s.dot(x, y, 7.2, 0xffffffff);
        } else {
            s.dot(x, y, 7., p.text);
        }
        self.hit(a, r(t.x - 10., y - 18., t.w + 20., 36.), t);
    }
}
