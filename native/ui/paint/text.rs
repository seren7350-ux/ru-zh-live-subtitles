//! DirectWrite is the sole source of line widths, baselines and glyph runs.
//! Text formats live for the GUI thread; shaped text and contours are bounded
//! per surface. Neither an hour-long lecture nor resizing grows an unbounded cache.
use super::{R, Surface, outline, pt};
use std::{
    cell::{OnceCell, RefCell},
    collections::HashMap,
    rc::Rc,
};
use windows::{
    Win32::{
        Foundation::E_FAIL,
        Graphics::{Direct2D::*, DirectWrite::*},
    },
    core::{BOOL, Interface, PCWSTR, Result, w},
};

#[derive(Debug, Copy, Clone, PartialEq, Eq, Hash)]
enum Face {
    Ui,
    Chinese,
}
#[derive(Debug, Copy, Clone, PartialEq, Eq, Hash)]
pub struct Font {
    face: Face,
    pub px: i32,
    weight: i32,
}
impl Font {
    pub fn with_weight(self, weight: i32) -> Self {
        Self { weight, ..self }
    }
    pub fn ui(px: i32, emphasis: bool) -> Self {
        Self {
            face: Face::Ui,
            px,
            weight: if emphasis { 600 } else { 400 },
        }
    }
    pub fn cn(px: i32, emphasis: bool) -> Self {
        Self {
            face: Face::Chinese,
            px,
            weight: if emphasis { 600 } else { 400 },
        }
    }
    pub fn russian(px: i32) -> Self {
        Self {
            face: Face::Ui,
            px,
            weight: 500,
        }
    }
    pub fn chinese(px: i32) -> Self {
        Self {
            face: Face::Chinese,
            px,
            weight: 600,
        }
    }
    pub fn edge(self) -> f32 {
        (self.px as f32 * 0.044).clamp(1., 4.8)
    }
}

pub(super) struct Fonts {
    write: IDWriteFactory,
    collection: IDWriteFontCollection,
    ui: &'static str,
    chinese: &'static str,
    formats: RefCell<HashMap<Font, IDWriteTextFormat>>,
}
fn family(collection: &IDWriteFontCollection, candidates: &[&'static str]) -> Option<&'static str> {
    candidates.iter().copied().find(|name| {
        let mut index = 0;
        let mut found = BOOL::default();
        unsafe {
            collection
                .FindFamilyName(PCWSTR(super::wide(name).as_ptr()), &mut index, &mut found)
                .is_ok()
                && found.as_bool()
        }
    })
}
impl Fonts {
    pub fn new(write: IDWriteFactory) -> Result<Self> {
        let mut fonts = None;
        unsafe {
            write.GetSystemFontCollection(&mut fonts, false)?;
        }
        let collection = fonts.ok_or(E_FAIL)?;
        let ui = family(
            &collection,
            &["Segoe UI Variable Text", "Segoe UI", "Arial"],
        )
        .unwrap_or("Segoe UI");
        let chinese = family(
            &collection,
            &[
                "Noto Sans SC",
                "Source Han Sans SC",
                "Noto Sans CJK SC",
                "Microsoft YaHei UI",
                "Microsoft YaHei",
                "DengXian",
                "Microsoft JhengHei UI",
                "SimHei",
            ],
        )
        .unwrap_or(ui);
        Ok(Self {
            write,
            collection,
            ui,
            chinese,
            formats: Default::default(),
        })
    }
    pub(super) fn rendering_params(
        &self,
        monitor: windows::Win32::Graphics::Gdi::HMONITOR,
    ) -> Result<IDWriteRenderingParams> {
        // Keep each display's physical RGB/BGR order, contrast and gamma.
        // Reduce color separation for small bright labels on a dark surface.
        unsafe {
            let params = if monitor.0.is_null() {
                self.write.CreateRenderingParams()?
            } else {
                self.write
                    .CreateMonitorRenderingParams(monitor)
                    .or_else(|_| self.write.CreateRenderingParams())?
            };
            self.write
                .CreateCustomRenderingParams(
                    params.GetGamma(),
                    params.GetEnhancedContrast(),
                    params.GetClearTypeLevel().min(0.42),
                    params.GetPixelGeometry(),
                    DWRITE_RENDERING_MODE_NATURAL_SYMMETRIC,
                )
                .or(Ok(params))
        }
    }
    /// Explicit Han runs prevent the language switcher and Chinese device
    /// names in another UI locale from silently using a different CJK face.
    fn chinese_ranges(&self, layout: &IDWriteTextLayout, s: &str) -> Result<()> {
        let mut offset = 0;
        let mut start = None;
        let mut family = Vec::new();
        for ch in s.chars().chain(['\0']) {
            if matches!(ch as u32,0x3000..=0x303f|0x3400..=0x9fff|0xf900..=0xfaff|0xff01..=0xff60|0x20000..=0x323af)
            {
                start.get_or_insert(offset);
            } else if let Some(first) = start.take() {
                if family.is_empty() {
                    family = super::wide(self.chinese);
                }
                let range = DWRITE_TEXT_RANGE {
                    startPosition: first,
                    length: offset - first,
                };
                unsafe {
                    layout.SetFontFamilyName(PCWSTR(family.as_ptr()), range)?;
                    layout.SetLocaleName(w!("zh-CN"), range)?;
                }
            }
            offset += ch.len_utf16() as u32;
        }
        Ok(())
    }
    fn format(&self, f: Font) -> Result<IDWriteTextFormat> {
        if let Some(fmt) = self.formats.borrow().get(&f) {
            return Ok(fmt.clone());
        }
        let (name, lang) = match f.face {
            Face::Chinese => (self.chinese, w!("zh-CN")),
            Face::Ui => (self.ui, w!("en-US")),
        };
        let fmt = unsafe {
            let wide = super::wide(name);
            let fmt = self.write.CreateTextFormat(
                PCWSTR(wide.as_ptr()),
                &self.collection,
                DWRITE_FONT_WEIGHT(f.weight),
                DWRITE_FONT_STYLE_NORMAL,
                DWRITE_FONT_STRETCH_NORMAL,
                f.px as f32,
                lang,
            )?;
            fmt.SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP)?;
            // Ask variable fonts for the actual weight, not the nearest
            // static instance (which may turn 600 into bold or 500 into 600).
            if let Ok(variable) = fmt.cast::<IDWriteTextFormat3>() {
                let _ = variable.SetFontAxisValues(&[DWRITE_FONT_AXIS_VALUE {
                    axisTag: DWRITE_FONT_AXIS_TAG_WEIGHT,
                    value: f.weight as f32,
                }]);
            }
            fmt
        };
        let mut formats = self.formats.borrow_mut();
        if formats.len() >= 160 {
            formats.clear();
        }
        formats.insert(f, fmt.clone());
        Ok(fmt)
    }
    fn layout(&self, font: Font, s: &str, limit: Option<f32>) -> Result<Line> {
        let fmt = self.format(font)?;
        let text = s.encode_utf16().collect::<Vec<_>>();
        // All formatted rows are single lines. Keep the full paragraph for
        // shaping and fallback, including non-BMP characters and punctuation.
        let mut metrics = DWRITE_TEXT_METRICS::default();
        let layout = unsafe {
            let layout =
                self.write
                    .CreateTextLayout(&text, &fmt, limit.unwrap_or(1_000_000.), 65535.)?;
            if font.face == Face::Ui && !s.is_ascii() {
                self.chinese_ranges(&layout, s)?;
            }
            if let Some(width) = limit {
                let sign = self.write.CreateEllipsisTrimmingSign(&fmt)?;
                let trim = DWRITE_TRIMMING {
                    granularity: DWRITE_TRIMMING_GRANULARITY_CHARACTER,
                    ..Default::default()
                };
                layout.SetTrimming(&trim, &sign)?;
                layout.SetMaxWidth(width)?;
            }
            layout.GetMetrics(&mut metrics)?;
            layout
        };
        Ok(Line {
            layout,
            width: metrics.widthIncludingTrailingWhitespace,
            height: metrics.height,
            outline: OnceCell::new(),
        })
    }
}

struct Line {
    layout: IDWriteTextLayout,
    width: f32,
    height: f32,
    outline: OnceCell<Option<ID2D1GeometryGroup>>,
}
#[derive(Default)]
pub(super) struct Layouts {
    #[cfg(test)]
    trimmed: RefCell<Vec<String>>,
    entries: RefCell<HashMap<(Font, String, u32), Rc<Line>>>,
}
impl Surface {
    #[cfg(test)]
    pub fn use_classic_fonts(&mut self) {
        let mut fonts = Fonts::new(self.g.fonts.write.clone()).unwrap();
        let lookup = |choices: &[&'static str]| family(&fonts.collection, choices);
        fonts.ui = lookup(&["Segoe UI", "Arial"]).unwrap_or(fonts.ui);
        fonts.chinese = lookup(&["Microsoft YaHei UI", "Microsoft YaHei"]).unwrap_or(fonts.chinese);
        self.g = Rc::new(super::Graphics {
            factory: self.g.factory.clone(),
            stroke: self.g.stroke.clone(),
            icons: super::icons::Paths::new(&self.g.factory).unwrap(),
            fonts,
        });
        self.text.entries.get_mut().clear();
    }
    #[cfg(test)]
    pub fn trimmed(&self) -> Vec<String> {
        self.text.trimmed.take()
    }
    fn shape(&self, f: Font, s: &str, limit: Option<f32>) -> Result<Rc<Line>> {
        let key = (f, s.to_owned(), limit.map_or(0, f32::to_bits));
        let mut cache = self.text.entries.borrow_mut();
        if let Some(line) = cache.get(&key) {
            return Ok(line.clone());
        }
        let line = Rc::new(self.g.fonts.layout(f, s, limit)?);
        let capacity = if self.layers { 64 } else { 256 };
        if cache.len() >= capacity {
            cache.clear();
        }
        cache.insert(key, line.clone());
        Ok(line)
    }
    pub fn measure(&self, f: Font, text: &str) -> f32 {
        if text.is_empty() {
            return 0.;
        }
        self.shape(f, text, None)
            .map_or(f.px as f32 * text.chars().count() as f32, |line| line.width)
    }
    pub fn height(&self, f: Font) -> f32 {
        let test = if f.face == Face::Chinese {
            "国語，Ag"
        } else {
            "ДуgÉ"
        };
        self.shape(f, test, None)
            .map_or(f.px as f32 * 1.5, |s| s.height.ceil())
    }
    pub fn text(&self, b: R, text: &str, font: Font, color: u32, align: i32) {
        if text.is_empty() || b.w <= 0. || b.h <= 0. || color >> 24 == 0 {
            return;
        }
        let Ok(mut line) = self.shape(font, text, None) else {
            return;
        };
        if line.width > b.w + 0.5
            && let Ok(trimmed) = self.shape(font, text, Some(b.w))
        {
            #[cfg(test)]
            self.text.trimmed.borrow_mut().push(text.to_owned());
            line = trimmed;
        }
        let dx = (b.w - line.width).max(0.);
        let x = b.x
            + match align {
                1 => dx / 2.,
                2 => dx,
                _ => 0.,
            };
        let origin = pt(self.snap(x), self.snap(b.cy() - line.height * 0.5));
        unsafe {
            self.target.DrawTextLayout(
                origin,
                &line.layout,
                self.brush(color),
                D2D1_DRAW_TEXT_OPTIONS_NONE,
            );
        }
    }
    pub fn caption(&self, b: R, text: &str, font: Font, color: u32, stroke: Option<u32>) {
        if text.is_empty() || color >> 24 == 0 {
            return;
        }
        let Ok(line) = self.shape(font, text, None) else {
            return;
        };
        let origin = pt(self.snap(b.x), self.snap(b.cy() - line.height / 2.));
        if let Some(edge) = stroke
            && edge >> 24 != 0
        {
            let geometry = line
                .outline
                .get_or_init(|| outline::trace(&self.g.factory, &line.layout).ok());
            if let Some(shape) = geometry
                && self
                    .outline(shape, origin, font.edge(), color, edge)
                    .is_ok()
            {
                return;
            }
        }
        // If an unusual fallback font has no vector contours, still display
        // its shaped text. Never truncate a caption to fit a UI label.
        unsafe {
            self.target.DrawTextLayout(
                origin,
                &line.layout,
                self.brush(color),
                D2D1_DRAW_TEXT_OPTIONS_NONE,
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn shapes_are_bounded_and_surrogate_pairs_keep_their_offsets() {
        let s = Surface::overlay(620, 160).unwrap();
        for i in 0..400 {
            let _ = s.measure(Font::ui(16, false), &format!("Mic {i}"));
        }
        assert!(s.text.entries.borrow().len() <= 64);
        let sample = "A😀中文 USB";
        let line = s.shape(Font::ui(16, false), sample, None).unwrap();
        let mut locale = [0u16; 32];
        unsafe {
            line.layout.GetLocaleName(3, &mut locale, None).unwrap();
        }
        assert!(String::from_utf16_lossy(&locale[..5]).eq_ignore_ascii_case("zh-CN"));
    }
    #[test]
    fn actual_fonts_and_runs() {
        let s = Surface::overlay(900, 180).unwrap();
        let fonts = &s.g.fonts;
        println!("Families: {} / {}", fonts.ui, fonts.chinese);
        for f in [
            Font::ui(15, false),
            Font::ui(15, true),
            Font::russian(32),
            Font::chinese(45),
        ] {
            let fmt = fonts.format(f).unwrap();
            if let Ok(variable) = fmt.cast::<IDWriteTextFormat3>() {
                unsafe {
                    let mut axes = vec![
                        DWRITE_FONT_AXIS_VALUE::default();
                        variable.GetFontAxisValueCount() as usize
                    ];
                    variable.GetFontAxisValues(&mut axes).unwrap();
                    let weight = axes
                        .iter()
                        .find(|v| v.axisTag == DWRITE_FONT_AXIS_TAG_WEIGHT)
                        .unwrap();
                    assert_eq!(weight.value, f.weight as f32);
                }
            }
        }
        for (text, f) in [
            ("Ёжик, объект и ключ", Font::russian(38)),
            ("函数 f(x) = x²，значение", Font::chinese(44)),
        ] {
            let layout = s.shape(f, text, None).unwrap();
            assert!(layout.width > 0. && layout.height > 0.);
            let geometry = outline::trace(&s.g.factory, &layout.layout).unwrap();
            let bounds = unsafe { geometry.GetBounds(None).unwrap() };
            assert!(bounds.right > bounds.left && bounds.right < layout.width + f.px as f32);
        }
    }
}
