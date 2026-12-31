use super::{
    model::{Action, Model, Page},
    paint::{Font, Surface},
    view::{FOOT, HEAD, View},
    vinyl,
};
use crate::config::{Accent, Prefs, UiMode};

#[test]
fn vinyl_only_pairs_unsaved_windows_on_displays_with_room() {
    use super::overlay::{Screen, rect};
    for dpi in [96, 120, 144, 168, 192] {
        let s = Screen {
            x: -3840,
            y: -40,
            w: 3840,
            h: 2160,
            dpi,
        };
        let mut p = Prefs {
            show_russian: true,
            ..Default::default()
        };
        let main = vinyl::initial_pair(s, &mut p);
        let [x, y, w, h] = main.unwrap();
        let caption = rect(s, &p);
        let gap = s.px(vinyl::GAP as i32);
        assert_eq!([x, w], [caption[0], caption[2]]);
        assert_eq!(caption[1] - (y + h), gap);
        assert!(y >= s.y + gap && caption[1] + caption[3] <= s.y + s.h - gap);
        let prior = p.window_rect;
        assert!(vinyl::initial_pair(s, &mut p).is_none());
        assert_eq!(p.window_rect, prior);
        p.window_rect = None;
        p.main_rect = main;
        assert!(vinyl::initial_pair(s, &mut p).is_none() && p.window_rect.is_none());
        p.main_rect = None;
        assert!(vinyl::initial_pair(Screen { h: 500, ..s }, &mut p).is_none());
        assert!(p.window_rect.is_none());
    }
}

#[test]
fn vinyl_window_controls_and_dock_share_the_outer_corner_centres() {
    for (width, height, rail) in [
        (675., 477., 56.),
        (896., 707., 216.),
        (1092., 742., 176.),
        (1357., 819., 216.),
    ] {
        let x = rail + vinyl::INSET;
        let cw = width - x - vinyl::INSET;
        let left = vinyl::OUTER;
        let right = width - vinyl::OUTER;
        let bottom = height - vinyl::OUTER;
        let logo = vinyl::brand();
        let close = vinyl::window_control(width, true);
        assert_eq!([logo.cx(), logo.cy()], [left, left]);
        assert_eq!([close.cx(), close.cy()], [right, left]);
        for lang in ["zh", "ru", "en"] {
            let bar = vinyl::Bar::new(width, height, x, cw, super::model::Lang::new(lang));
            let tile = bar.artwork();
            let key = vinyl::keycap(bar.run);
            assert_eq!(bar.dock.x + vinyl::PANEL, left);
            assert_eq!(bar.run.right() - vinyl::PANEL, right);
            assert_eq!(
                [tile.x + vinyl::CONTROL, tile.bottom() - vinyl::CONTROL],
                [left, bottom]
            );
            assert_eq!(
                [key.right() - vinyl::CONTROL, key.bottom() - vinyl::CONTROL],
                [right, bottom]
            );
            let mut last = 0.;
            for slot in [bar.dock, bar.clear, bar.hide, bar.run] {
                assert!((slot.x - last - vinyl::GAP).abs() < 0.001);
                assert_eq!(slot.bottom() - vinyl::PANEL, bottom);
                assert_eq!(slot.h, vinyl::BAR_HEIGHT);
                last = slot.right();
            }
            if vinyl::wide(width, cw) {
                assert_eq!(bar.clear.x, vinyl::columns(x, cw).1);
            }
        }
    }
}

#[test]
fn scaled_windows_have_disjoint_controls_and_working_scroll() {
    let mut m = Model::new(Prefs::default(), "C:/Subtitles".into(), false);
    m.p.text_outline = true;
    m.p.show_russian = true;
    m.p.window_rect = Some([20, 20, 900, 230]);
    m.inputs = (0..14)
        .map(|i| crate::audio::Device {
            index: i,
            name: format!("Микрофон {i}"),
            ..Default::default()
        })
        .collect();
    let mut checked = 0;
    // Cover every shape of the appearance cards, including collapsed rows.
    for (russian, outline, automatic) in [
        (false, false, false),
        (true, false, false),
        (false, true, true),
        (true, true, false),
    ] {
        m.p.show_russian = russian;
        m.p.text_outline = outline;
        m.p.auto_outline_color = automatic;
        for (classic, mode) in [
            (false, UiMode::Dark),
            (true, UiMode::Dark),
            (false, UiMode::Light),
            (true, UiMode::Light),
        ] {
            m.p.ui_mode = mode;
            for (width, height, scale) in [
                (946., 707., 1.),
                (660., 438., 1.),
                (1092., 742., 1.5),
                (1170., 760., 1.),
                (800., 580., 1.25),
                (780., 504., 1.),
                (835., 550., 1.75),
                (685., 445., 1.5),
                (960., 730., 2.),
            ] {
                let mut surface =
                    Surface::new((width * scale) as i32, (height * scale) as i32, scale).unwrap();
                if classic {
                    surface.use_classic_fonts();
                }
                // DirectWrite returns logical units even when the DIB uses physical pixels.
                let glyph = surface.measure(Font::cn(20, true), "字");
                assert!((5.0..=28.0).contains(&glyph), "measured {glyph} at {scale}");
                for language in ["zh", "ru", "en"] {
                    m.p.ui_language = language.into();
                    for page in Page::ALL {
                        m.page = page;
                        let mut v = View::new(&surface, &m, None, None, None, 0.);
                        v.render().unwrap();
                        let truncated = surface.trimmed();
                        for a in [Action::Minimize, Action::CloseWindow] {
                            let mut items = v.hits.iter().filter(|h| h.action == a);
                            let item = items.next().unwrap();
                            assert!(!item.body && item.area.y >= 8. && item.area.bottom() < HEAD);
                            assert!(items.next().is_none());
                        }
                        assert!(
                            truncated.is_empty(),
                            "{language} {page:?} {width} at {scale}: {truncated:?}"
                        );
                        for a in [Action::Start, Action::Clear, Action::Hide] {
                            assert!(
                                v.hits
                                    .iter()
                                    .any(|hit| hit.action == a && hit.area.y >= height - FOOT - 1.)
                            );
                        }
                        for (i, h) in v.hits.iter().enumerate() {
                            let b = h.area;
                            assert!(
                                b.w > 0. && b.h > 0. && b.x >= 0. && b.right() <= width + 1.,
                                "{page:?} {:?}",
                                h.action
                            );
                            if h.body {
                                assert!(
                                    b.y >= HEAD - 1. && b.bottom() <= height - FOOT + v.max + 1.,
                                    "{:?} beyond scroll range",
                                    h.action
                                );
                            } else {
                                assert!(b.y >= 0. && b.bottom() <= height + 1.);
                            }
                            for k in &v.hits[..i] {
                                if h.body == k.body {
                                    let b2 = k.area;
                                    let dx = b.right().min(b2.right()) - b.x.max(b2.x);
                                    let dy = b.bottom().min(b2.bottom()) - b.y.max(b2.y);
                                    assert!(
                                        dx <= 0.5 || dy <= 0.5,
                                        "{page:?} {scale} {:?} overlaps {:?}",
                                        h.action,
                                        k.action
                                    );
                                }
                            }
                        }
                        let languages = v
                            .hits
                            .iter()
                            .filter(|hit| matches!(hit.action, Action::Language(_)))
                            .count();
                        assert_eq!(languages, if width < vinyl::FULL_RAIL { 1 } else { 3 });
                        for a in [
                            Action::Page(Page::Style),
                            Action::Page(Page::Mic),
                            Action::Page(Page::Engine),
                            Action::Page(Page::Files),
                            Action::Page(Page::Keys),
                        ] {
                            assert_eq!(v.hits.iter().filter(|hit| hit.action == a).count(), 1);
                        }
                        if page == Page::Style {
                            if height >= 707. {
                                assert_eq!(v.max, 0., "all style options fit at default height");
                            }
                            // Style controls begin directly below the header. There
                            // is no sample card or separate test-display command.
                            assert_eq!(
                                v.hits.iter().filter(|h| h.body).map(|h| h.action).next(),
                                Some(Action::Russian)
                            );
                            assert!(v.hits.iter().any(|h| h.action == Action::Russian
                                && (HEAD..=HEAD + 40.).contains(&h.area.y)));
                            assert_eq!(
                                v.hits
                                    .iter()
                                    .filter(|h| h.area.y < HEAD && h.area.x >= v.content().x)
                                    .map(|h| h.action)
                                    .collect::<Vec<_>>(),
                                vec![Action::Reset, Action::Minimize, Action::CloseWindow]
                            );
                            let actions: Vec<_> =
                                v.hits.iter().filter(|h| h.body).map(|h| h.action).collect();
                            let last = if !outline {
                                Action::Outline
                            } else if automatic {
                                Action::AutoStroke
                            } else {
                                Action::Stroke
                            };
                            assert_eq!(actions.last(), Some(&last));
                            for action in [
                                Action::Russian,
                                Action::Double,
                                Action::AutoHeight,
                                Action::Size,
                                Action::RuSize,
                                Action::Outline,
                                Action::TextAlpha,
                                Action::BgAlpha,
                                Action::AutoStroke,
                                Action::Stroke,
                                Action::CustomColor,
                            ] {
                                let visible = match action {
                                    Action::RuSize => russian,
                                    Action::AutoStroke => outline,
                                    Action::Stroke => outline && !automatic,
                                    _ => true,
                                };
                                assert_eq!(
                                    actions.iter().filter(|&&a| a == action).count(),
                                    usize::from(visible)
                                );
                            }
                            assert_eq!(
                                actions
                                    .iter()
                                    .filter(|a| matches!(a, Action::Color(_)))
                                    .count(),
                                6
                            );
                        }
                        if page == Page::Mic {
                            assert_eq!(
                                v.hits
                                    .iter()
                                    .filter(|h| matches!(h.action, Action::Mic(_)))
                                    .count(),
                                15
                            );
                        }
                        checked += 1;
                    }
                }
            }
        }
    }
    assert_eq!(checked, 2160);
}

#[test]
fn progress_names_the_current_stage_and_disappears_while_listening() {
    let mut m = Model::new(Prefs::default(), "subtitles".into(), false);
    assert_eq!(m.preparation_label(), None);
    m.phase = super::model::Phase::Loading;
    m.verified_percent = 37;
    for lang in ["zh", "ru", "en"] {
        m.p.ui_language = lang.into();
        for (stage, step) in [("assets", "1/3"), ("mt", "2/3"), ("asr", "3/3")] {
            m.stage = stage.into();
            let text = m.preparation_label().unwrap();
            assert!(text.starts_with(step));
            assert_eq!(text.contains("37%"), stage == "assets");
        }
    }
    m.phase = super::model::Phase::Listening;
    assert_eq!(m.preparation_label(), None);
}

#[test]
fn theme_controls_are_on_screen_and_isolate_all_underlying_settings() {
    let mut m = Model::new(Prefs::default(), "subtitles".into(), false);
    for (w, h, scale) in [
        (675., 477., 1.),
        (685., 445., 1.5),
        (780., 504., 1.25),
        (1092., 742., 1.75),
        (960., 730., 2.),
    ] {
        let s = Surface::new((w * scale) as i32, (h * scale) as i32, scale).unwrap();
        for lang in ["zh", "en", "ru"] {
            m.p.ui_language = lang.into();
            for mode in [UiMode::Light, UiMode::Dark] {
                m.p.ui_mode = mode;
                m.theme_open = false;
                let mut closed = View::new(&s, &m, None, None, None, 0.);
                closed.render().unwrap();
                assert!(closed.hits.iter().any(|hit| hit.action == Action::Theme));
                assert!(!closed.hits.iter().any(|hit| hit.action.theme_option()));
                m.theme_open = true;
                for tone in [Accent::Green, Accent::Custom(0xffffff)] {
                    m.p.ui_accent = tone;
                    let mut v = View::new(&s, &m, None, Some(Action::CustomAccent), None, 0.);
                    v.render().unwrap();
                    assert!(s.trimmed().is_empty(), "truncated {lang} at {w} x {h}");
                    let menu = super::view::theme_bounds(s.size().1);
                    assert!(menu.y > HEAD && menu.right() < w && menu.bottom() < h - FOOT);
                    assert_eq!(
                        v.hits
                            .iter()
                            .filter(|hit| hit.action.theme_option())
                            .count(),
                        Accent::ALL.len() + 3
                    );
                    for (index, hit) in v.hits.iter().enumerate() {
                        assert!(!hit.body);
                        let area = hit.area;
                        if hit.action.theme_option() {
                            assert!(area.x >= menu.x && area.right() <= menu.right());
                            assert!(area.y >= menu.y && area.bottom() <= menu.bottom());
                        } else {
                            assert!(matches!(
                                hit.action,
                                Action::Minimize | Action::CloseWindow | Action::Theme
                            ));
                        }
                        for earlier in &v.hits[..index] {
                            assert!(!earlier.area.contains(area.cx(), area.cy()));
                        }
                    }
                }
            }
        }
    }
}

#[test]
fn slider_steps_round_trip_and_clamp_at_both_ends() {
    let mut p = Prefs::default();
    for action in [
        Action::Size,
        Action::RuSize,
        Action::TextAlpha,
        Action::BgAlpha,
    ] {
        let level = action.slider(&p).unwrap();
        for value in level.min..=level.max {
            action.set_level(&mut p, value);
            let current = action.slider(&p).unwrap();
            assert_eq!(current.value, value);
            assert_eq!(current.at(current.fraction()), value);
            assert!(!action.set_level(&mut p, value));
        }
        assert_eq!(level.at(-0.5), level.min);
        assert_eq!(level.at(1.5), level.max);
    }
}

#[test]
fn actual_main_frames_preserve_opaque_text_and_clear_corners() {
    use std::io::Write;
    let mut m = Model::new(Prefs::default(), "subtitles".into(), false);
    m.p.ui_language = "zh".into();
    m.p.show_russian = true;
    m.p.text_outline = true;
    for scale in [1., 1.25, 1.5, 2.] {
        let (w, h) = ((1092. * scale) as usize, (742. * scale) as usize);
        let s = Surface::new(w as i32, h as i32, scale).unwrap();
        let r = (vinyl::OUTER * scale).round() as usize;
        let mut view = View::new(&s, &m, None, None, None, 0.);
        view.render().unwrap();
        let pixels = s.read_pixels();
        let mut mask = Vec::new();
        for (i, row) in pixels.chunks_exact(w).enumerate() {
            let start = if i < r || i >= h - r { r } else { 0 };
            assert!(
                row[start..w - start].iter().all(|c| c >> 24 == 255),
                "{scale} row {i} has transparent interior"
            );
        }
        for y in 0..r {
            for x in 0..r {
                let a = pixels[y * w + x] >> 24;
                mask.push(a as u8);
                for i in [
                    y * w + x,
                    y * w + w - x - 1,
                    (h - 1 - y) * w + x,
                    (h - y) * w - x - 1,
                ] {
                    let pixel = pixels[i];
                    assert_eq!(pixel >> 24, a);
                    assert!(
                        pixel.to_le_bytes()[..3]
                            .iter()
                            .all(|&channel| u32::from(channel) <= a)
                    );
                }
            }
        }
        assert_eq!(mask[0], 0);
        // Coverage approaches full opacity at the tangent point.
        assert!((253..=255).contains(&mask[r - 1]));
        assert_eq!(pixels[r] >> 24, 255);
        assert!(
            mask.chunks_exact(r)
                .all(|row| row.windows(2).all(|w| w[0] <= w[1]))
        );
        assert!(mask.iter().any(|a| *a > 0 && *a < 255));
        if scale == 1.5
            && let Some(folder) = std::env::var_os("RU_ZH_DEMO_LAYERS")
        {
            let filename = "corner.a8";
            std::fs::File::create_new(std::path::Path::new(&folder).join(filename))
                .unwrap()
                .write_all(&mask)
                .unwrap();
        }
    }
}

#[test]
fn style_reset_repositions_on_main_display_and_keeps_session_options() {
    use super::overlay::Screen;
    let primary = Screen {
        x: 0,
        y: 0,
        w: 1920,
        h: 1040,
        dpi: 96,
    };
    let left = Screen {
        x: -1600,
        y: -120,
        w: 1600,
        h: 860,
        dpi: 120,
    };
    let original_main = [20, 40, 930, 640];
    let mut p = Prefs {
        show_russian: true,
        chinese_font_size: 60,
        russian_font_size: 45,
        text_color: Some("#ffdf75".into()),
        text_outline: true,
        opacity: 0.,
        text_opacity: 0.6,
        auto_start: false,
        translation_mode: "cpu".into(),
        microphone_name: "Mic".into(),
        ui_mode: UiMode::Light,
        ui_accent: Accent::Teal,
        main_rect: Some(original_main),
        window_rect: Some([20, 30, 560, 400]),
        ..Default::default()
    };
    p.captions.layout = "single".into();
    p.captions.smart_segments = false;
    p.captions.pretranslate = false;
    let mut m = Model::new(p, "C:/Subtitles".into(), false);
    m.screens = vec![primary, left];
    m.hidden = true;
    m.reset_style(Some([-1480, 60, 980, 680]));
    assert_eq!(m.screen, 1);
    assert_eq!(m.window(), left.default_rect(&Prefs::default()));
    assert_eq!(m.p.window_rect.unwrap()[3], 0);
    assert!(!m.hidden && !m.p.show_russian && !m.p.text_outline);
    assert_eq!(m.p.captions.layout, "double");
    assert_eq!(m.p.text_color, None);
    assert_eq!(m.p.main_rect, Some(original_main));
    assert_eq!(m.p.ui_mode, UiMode::Light);
    assert_eq!(m.p.ui_accent, Accent::Teal);
    assert_eq!(m.p.microphone_name, "Mic");
    assert_eq!(m.p.translation_mode, "cpu");
    assert!(!m.p.auto_start && !m.p.captions.smart_segments && !m.p.captions.pretranslate);
    m.reset_style(None);
    assert_eq!(m.window(), primary.default_rect(&Prefs::default()));
}
