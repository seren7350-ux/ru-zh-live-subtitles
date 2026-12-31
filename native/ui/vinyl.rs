//! Geometry of the Vinyl window. All measurements are logical pixels.
//! The rim, the controls alongside it, and their inset artwork share corner
//! centres. The rendering code offsets one continuous profile along its normal.
use super::{
    model::Lang,
    overlay::{Screen, rect},
    paint::{R, r},
};
use crate::config::Prefs;

pub const INSET: f32 = 16.;
pub const GAP: f32 = INSET;
pub const INNER: f32 = 8.;
pub const OUTER: f32 = 36.;
pub const PANEL: f32 = OUTER - INSET;
pub const CONTROL: f32 = PANEL - INNER;
pub const HEADER_HEIGHT: f32 = 2. * PANEL;
pub const BAR_HEIGHT: f32 = HEADER_HEIGHT + 2. * INNER;
pub const FOOT: f32 = INSET + BAR_HEIGHT + INSET;
pub const PAD: f32 = 20.;
pub const HEADING: f32 = 36.;
pub const COL_GAP: f32 = INSET;
pub const FULL_RAIL: f32 = 770.;
// On macOS the available frame excludes the menu bar and the Dock. The
// scrolling content can fit under the native title bar in a shorter window.
const MIN_FRAME_HEIGHT: i32 = if cfg!(target_os = "macos") { 444 } else { 477 };

pub fn wide(w: f32, content: f32) -> bool {
    w >= FULL_RAIL && content >= 648.
}

pub fn rail(w: f32, language: Lang) -> f32 {
    if w < FULL_RAIL {
        INSET + HEADER_HEIGHT
    } else if language == Lang::Zh {
        176.
    } else {
        216.
    }
}

/// Stack the two windows only for an unconfigured desktop with room for both.
/// Zero caption height keeps font-driven sizing; neither window follows the
/// other after launch. Never move a saved window.
pub fn initial_pair(s: Screen, prefs: &mut Prefs) -> Option<[i32; 4]> {
    if prefs.window_rect.is_some() || prefs.main_rect.is_some() {
        return None;
    }
    let gap = s.px(INSET as i32);
    let caption = rect(s, prefs)[3];
    #[cfg(target_os = "macos")]
    let gap = gap.min(((s.h - caption - s.px(MIN_FRAME_HEIGHT)) / 3).max(s.px(4)));
    let height = s.px(742).min(s.h - 3 * gap - caption);
    let width = s.px(1092).min(s.w - 2 * gap);
    if width < s.px(675) || height < s.px(MIN_FRAME_HEIGHT) {
        return None;
    }
    let x = s.x + (s.w - width) / 2;
    let y = s.y + (s.h - height - gap - caption) / 2;
    prefs.window_rect = Some([x, y + height + gap, width, 0]);
    Some([x, y, width, height])
}

pub fn keycap(run: R) -> R {
    let inner = run.inset(INNER);
    r(inner.right() - inner.h, inner.y, inner.h, inner.h)
}

pub fn brand() -> R {
    r(INSET, INSET, HEADER_HEIGHT, HEADER_HEIGHT)
}

pub fn window_control(w: f32, close: bool) -> R {
    let mut slot = brand();
    slot.x = w - INSET - slot.w - if close { 0. } else { slot.w + INNER };
    slot
}

pub fn header_right(w: f32) -> f32 {
    if cfg!(target_os = "macos") {
        w - INSET
    } else {
        window_control(w, false).x - GAP
    }
}

/// A common grid line for the right-hand column and its associated controls.
/// The two widths may differ by a fraction of a pixel, never by a whole gap.
pub fn columns(x: f32, width: f32) -> (f32, f32) {
    let col = (width - COL_GAP) / 2.;
    (col, x + col + COL_GAP)
}

#[derive(Clone, Copy, Debug)]
pub struct Bar {
    pub dock: R,
    pub clear: R,
    pub hide: R,
    pub run: R,
}
impl Bar {
    pub fn new(w: f32, h: f32, x: f32, cw: f32, language: Lang) -> Self {
        let y = h - INSET - BAR_HEIGHT;
        let right = w - INSET;
        let (_, split) = columns(x, cw);
        let compact = !wide(w, cw);
        let left = if compact {
            right - 2. * BAR_HEIGHT - 2. * GAP - 168.
        } else {
            split
        };
        let usable = right - left - 2. * GAP;
        let run_w = if compact {
            168.
        } else {
            (usable * 0.405).clamp(116., 196.)
        };
        let clear_w = if compact {
            BAR_HEIGHT
        } else {
            // Reserve space for the longer of the two localized labels.
            // Keep widths stable when the caption is shown or hidden.
            let share = match language {
                Lang::Zh => 0.46,
                Lang::En => 0.38,
                Lang::Ru => 0.50,
            };
            ((usable - run_w) * share).round()
        };
        let run = r(right - run_w, y, run_w, BAR_HEIGHT);
        let clear = r(left, y, clear_w, BAR_HEIGHT);
        let hide = r(
            clear.right() + GAP,
            y,
            run.x - clear.right() - 2. * GAP,
            BAR_HEIGHT,
        );
        let dock = r(INSET, y, left - COL_GAP - INSET, BAR_HEIGHT);
        Self {
            dock,
            clear,
            hide,
            run,
        }
    }
    pub fn artwork(self) -> R {
        let b = self.dock.inset(INNER);
        r(b.x, b.y, b.h, b.h)
    }
}

/// Older Mac profiles may have only the bottom, auto-height caption. The
/// Dock can change the available height between launches. Anchor the missing
/// frame to the saved top edge instead of moving the user's caption.
#[cfg(target_os = "macos")]
fn missing_main_frame(s: Screen, prefs: &Prefs) -> Option<[i32; 4]> {
    let [x, top, width, 0] = prefs.window_rect? else {
        return None;
    };
    if prefs.main_rect.is_some() {
        return None;
    }
    let mut fresh = Prefs {
        window_rect: None,
        ..prefs.clone()
    };
    let initial = initial_pair(s, &mut fresh)?;
    let [expected_x, expected_top, expected_width, _] = fresh.window_rect?;
    if x != expected_x || width != expected_width {
        return None;
    }
    if top == expected_top {
        return Some(initial);
    }
    // Allow minor shifts of the usable desktop, never infer from an
    // arbitrarily repositioned or manually resized panel.
    let inset = s.px(INSET as i32);
    if (top - expected_top).abs() > inset || top >= s.y + s.h {
        return None;
    }
    let gap = inset.min((top - s.y - s.px(MIN_FRAME_HEIGHT)) / 2);
    if gap < s.px(4) {
        return None;
    }
    let height = (top - s.y - 2 * gap).min(s.px(742));
    Some([x, top - height - gap, width, height])
}

pub(super) fn placement(opts: &mut crate::config::Options) -> [i32; 4] {
    use super::overlay::*;
    let list = screens();
    let s = list[nearest(&list, opts.prefs.main_rect.or(opts.prefs.window_rect))];
    #[cfg(target_os = "macos")]
    if let Some(area) = missing_main_frame(s, &opts.prefs) {
        return area;
    }
    if let Some(area) = initial_pair(s, &mut opts.prefs) {
        return area;
    }
    if let Some(mut area) = opts.prefs.main_rect {
        area[2] = area[2].max(s.px(675));
        area[3] = area[3].max(s.px(MIN_FRAME_HEIGHT));
        return s.fit(area);
    }
    let [_, top, _, h] = rect(s, &opts.prefs);
    let gap = s.px(12);
    let mut y = s.y + gap;
    let mut available = s.h - 2 * gap;
    let above = top - s.y - 2 * gap;
    let below = s.y + s.h - top - h - 2 * gap;
    if above.max(below) >= s.px(MIN_FRAME_HEIGHT) {
        available = above.max(below);
        if below > above {
            y = top + h + gap;
        }
    }
    let width = s.px(962).min((s.w - 2 * gap).max(s.px(675)));
    let height = s.px(746).min(available.max(s.px(MIN_FRAME_HEIGHT)));
    s.fit([
        s.x + (s.w - width) / 2,
        y + (available - height) / 2,
        width,
        height,
    ])
}

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use super::*;
    #[test]
    fn migration_recovers_the_first_pair_without_overwriting_a_custom_layout() {
        let screen = Screen {
            x: 0,
            y: 33,
            w: 1512,
            h: 885,
            dpi: 96,
        };
        let mut p = Prefs::default();
        let expected = [210, 49, 1092, 681];
        assert_eq!(initial_pair(screen, &mut p), Some(expected));
        let original = p.window_rect.unwrap();
        assert_eq!(original, [210, 746, 1092, 0]);
        assert_eq!(missing_main_frame(screen, &p), Some(expected));
        // The caption anchor stays fixed when the Dock changes its height.
        for dh in [-10, -1, 1, 9] {
            assert_eq!(
                missing_main_frame(
                    Screen {
                        h: screen.h + dh,
                        ..screen
                    },
                    &p
                ),
                Some(expected)
            );
        }
        assert_eq!(p.window_rect, Some(original));
        p.main_rect = Some([30, 110, 811, 480]);
        assert!(missing_main_frame(screen, &p).is_none());
        p.main_rect = None;
        for index in 0..4 {
            let mut custom = original;
            custom[index] += match index {
                1 => -90,
                3 => 150,
                _ => 1,
            };
            p.window_rect = Some(custom);
            assert!(missing_main_frame(screen, &p).is_none());
            assert_eq!(p.window_rect, Some(custom));
        }
    }

    #[test]
    fn the_first_caption_clears_the_controls_on_small_macs() {
        for (width, height) in [(1024, 680), (1280, 720), (1440, 825), (1728, 1050)] {
            let screen = Screen {
                x: -width,
                y: 24,
                w: width,
                h: height,
                dpi: 96,
            };
            let mut prefs = Prefs {
                show_russian: true,
                ..Prefs::default()
            };
            let [x, y, w, h] = initial_pair(screen, &mut prefs).expect("enough room");
            let subtitle = rect(screen, &prefs);
            assert_eq!((x, w), (subtitle[0], subtitle[2]));
            assert!(subtitle[1] >= y + h + 4);
            assert!(subtitle[1] + subtitle[3] <= screen.y + height);
            assert!(h >= MIN_FRAME_HEIGHT);
            let saved = prefs.window_rect;
            assert!(initial_pair(screen, &mut prefs).is_none());
            assert_eq!(prefs.window_rect, saved);
        }
    }
}
