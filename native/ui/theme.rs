//! Main-window colours only. Cue text, backgrounds and outlines are independent.
use super::{model::Lang, paint::rgb, vinyl};
use crate::config::{Accent, Prefs, UiMode, luminance};

impl Accent {
    pub(super) const ALL: [Self; 7] = [
        Self::Purple,
        Self::Blue,
        Self::Teal,
        Self::Green,
        Self::Amber,
        Self::Orange,
        Self::Pink,
    ];

    pub(super) fn name(self, l: Lang) -> &'static str {
        match self {
            Self::Purple => l.t("紫色", "Purple", "Фиолетовый"),
            Self::Blue => l.t("蓝色", "Blue", "Синий"),
            Self::Teal => l.t("青色", "Teal", "Бирюзовый"),
            Self::Green => l.t("绿色", "Green", "Зелёный"),
            Self::Amber => l.t("琥珀色", "Amber", "Янтарный"),
            Self::Orange => l.t("橙色", "Orange", "Оранжевый"),
            Self::Pink => l.t("粉色", "Pink", "Розовый"),
            Self::Custom(_) => l.t("自定义", "Custom", "Свой цвет"),
        }
    }

    // Presets have a per-mode tone. Custom fills and the native RGB picker
    // always use the exact shade selected by the user.
    pub(super) fn source(self, mode: UiMode) -> u32 {
        let (dark, light) = match self {
            Self::Purple => (0xcfadff, 0x7544d6),
            Self::Blue => (0x86baff, 0x0068d8),
            Self::Teal => (0x5fdad7, 0x007f82),
            Self::Green => (0x81dfa4, 0x158047),
            Self::Amber => (0xffd36e, 0xffbc32),
            Self::Orange => (0xffa578, 0xff803c),
            Self::Pink => (0xffa1d1, 0xc32d76),
            Self::Custom(value) => return value,
        };
        if mode == UiMode::Light { light } else { dark }
    }

    /// Obtain an ink colour for small symbols and text on neutral surfaces.
    /// Adjust only as far as necessary for contrast in the selected mode.
    fn ink(self, mode: UiMode) -> u32 {
        let color = rgb(self.source(mode));
        let light = mode == UiMode::Light;
        let usable = |c| {
            if light {
                luminance(c) <= 0.135
            } else {
                luminance(c) >= 0.36
            }
        };
        if usable(color) {
            return color;
        }
        let limit = if light { 0xff000000 } else { 0xffffffff };
        let (mut lo, mut hi) = (0, 256);
        while hi - lo > 1 {
            let mid = (lo + hi) / 2;
            if usable(mix(color, limit, mid)) {
                hi = mid;
            } else {
                lo = mid;
            }
        }
        mix(color, limit, hi)
    }
}

/// Mix two opaque sRGB colours with an integer weight in 0..=256.
fn mix(a: u32, b: u32, weight: u32) -> u32 {
    let component = |shift: u32| {
        let v = ((a >> shift) & 255) * (256 - weight) + ((b >> shift) & 255) * weight;
        ((v + 128) >> 8) << shift
    };
    0xff000000 | component(16) | component(8) | component(0)
}

#[derive(Clone, Copy)]
pub(super) struct Palette {
    pub base: u32,
    pub card: u32,
    pub raised: u32,
    pub hover: u32,
    pub line: u32,
    pub border: u32,
    pub text: u32,
    pub muted: u32,
    pub dim: u32,
    pub accent: u32,
    pub fill: u32,
    pub needs_edge: bool,
    pub on_accent: u32,
    pub wash: u32,
    pub track: u32,
    pub live: u32,
    pub warn: u32,
    pub stop: u32,
    pub on_stop: u32,
    pub nav: u32,
    pub subtle: u32,
    pub segmented: u32,
    pub selected: u32,
    pub popover: u32,
    pub tip: u32,
    pub art: [u32; 2],
    pub radius: f32,
    pub button: f32,
}

impl Palette {
    pub fn new(p: &Prefs) -> Self {
        let accent = p.ui_accent.ink(p.ui_mode);
        let fill = rgb(p.ui_accent.source(p.ui_mode));
        let brightness = luminance(fill);
        let on_accent = if brightness <= 0.18 {
            0xffffffff
        } else if brightness < 0.23 {
            0xff000000
        } else {
            0xff19171f
        };
        let needs_edge = match p.ui_mode {
            UiMode::Light => brightness > 0.32,
            UiMode::Dark => brightness < 0.12,
        };
        let art = if p.ui_accent == Accent::Purple {
            [0xffe8cafa, 0xff8551c2]
        } else {
            let hue = p.ui_accent.ink(UiMode::Dark);
            [mix(hue, 0xffffffff, 96), mix(hue, 0xff101020, 82)]
        };
        match p.ui_mode {
            UiMode::Dark => Self {
                base: 0xff0b0b0d,
                card: 0xff18181b,
                raised: 0xff26262b,
                hover: 0xff303036,
                line: 0xff2b2b2f,
                border: 0xff39393f,
                text: 0xfff7f7f8,
                muted: 0xffb4b4bf,
                dim: 0xff9999a5,
                accent,
                fill,
                needs_edge,
                on_accent,
                wash: mix(0xff18181b, accent, 40),
                track: 0xff48484f,
                live: 0xff83e1bc,
                warn: 0xffffc587,
                stop: 0xffff909c,
                on_stop: 0xff32121b,
                nav: 0xff252529,
                subtle: 0x10ffffff,
                segmented: 0x43000000,
                selected: 0xff35353b,
                popover: 0xff222226,
                tip: 0xff393941,
                art,
                radius: vinyl::PANEL,
                button: vinyl::CONTROL,
            },
            UiMode::Light => Self {
                base: 0xfff0f1f5,
                card: 0xffffffff,
                raised: 0xffe6e8ee,
                hover: 0xffdce0e8,
                line: 0xffe6e7ed,
                border: 0xffd6d8e0,
                text: 0xff1c1c21,
                muted: 0xff575864,
                dim: 0xff686a78,
                accent,
                fill,
                needs_edge,
                on_accent,
                wash: mix(0xffffffff, accent, 24),
                track: 0xffd1d3dc,
                live: 0xff126743,
                warn: 0xff9b4c00,
                stop: 0xffc22b46,
                on_stop: 0xffffffff,
                nav: 0xffffffff,
                subtle: 0x0f171724,
                segmented: 0x10101428,
                selected: 0xffffffff,
                popover: 0xfffdfdff,
                tip: 0xff34343c,
                art,
                radius: vinyl::PANEL,
                button: vinyl::CONTROL,
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn contrast(a: u32, b: u32) -> f64 {
        let (a, b) = (luminance(a), luminance(b));
        (a.max(b) + 0.05) / (a.min(b) + 0.05)
    }

    #[test]
    fn ink_is_legible_without_replacing_the_selected_fill() {
        let mut p = Prefs::default();
        for mode in [UiMode::Dark, UiMode::Light] {
            p.ui_mode = mode;
            let extremes = [
                0, 0xffffff, 0xfffb41, 0x111121, 0x777777, 0x838383, 0x00fe00, 0x0400ff,
            ];
            for tone in Accent::ALL.into_iter().chain(extremes.map(Accent::Custom)) {
                p.ui_accent = tone;
                let colors = Palette::new(&p);
                assert_eq!(colors.fill, rgb(tone.source(mode)));
                for (ink, surface) in [
                    (colors.on_accent, colors.fill),
                    (colors.on_stop, colors.stop),
                    (colors.accent, colors.card),
                    (colors.accent, colors.wash),
                    (colors.text, colors.base),
                    (colors.muted, colors.base),
                    (colors.muted, colors.popover),
                    (colors.live, colors.card),
                    (colors.warn, colors.card),
                ] {
                    assert!(
                        contrast(ink, surface) >= 4.5,
                        "{mode:?} {tone:?}: {ink:08x} on {surface:08x}"
                    );
                }
            }
        }
    }
}
