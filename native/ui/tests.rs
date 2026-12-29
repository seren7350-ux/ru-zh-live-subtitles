use super::{
    model::{Action, Model, Page},
    paint::{Font, Surface},
    view::{FOOT, HEAD, View},
};
use crate::config::Prefs;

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
    for classic in [false, true] {
        for (width, height, scale) in [
            (946., 707., 1.),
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
                        assert!(
                            v.hits
                                .iter()
                                .any(|h| h.action == Action::Russian
                                    && (h.area.y - HEAD).abs() < 0.5)
                        );
                        assert_eq!(
                            v.hits
                                .iter()
                                .filter(|h| h.area.y < HEAD && h.area.x >= super::view::rail(width))
                                .map(|h| h.action)
                                .collect::<Vec<_>>(),
                            vec![Action::Reset]
                        );
                        let actions: Vec<_> =
                            v.hits.iter().filter(|h| h.body).map(|h| h.action).collect();
                        assert_eq!(
                            actions.iter().filter(|&&a| a == Action::AutoHeight).count(),
                            1
                        );
                        assert_eq!(actions.last(), Some(&Action::Stroke));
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
    assert_eq!(checked, 180);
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
    assert_eq!(m.p.microphone_name, "Mic");
    assert_eq!(m.p.translation_mode, "cpu");
    assert!(!m.p.auto_start && !m.p.captions.smart_segments && !m.p.captions.pretranslate);
    m.reset_style(None);
    assert_eq!(m.window(), primary.default_rect(&Prefs::default()));
}
