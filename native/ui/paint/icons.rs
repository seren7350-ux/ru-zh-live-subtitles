//! Resolution-independent control symbols on a common 24-unit grid.
//! No private-use font characters or icon bitmaps are required.
#[cfg(windows)]
use super::{R, Surface};
#[cfg(windows)]
use super::{pt, transform};
#[cfg(windows)]
use windows::{
    Win32::Graphics::Direct2D::{Common::*, *},
    core::Result,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(usize)]
pub enum Icon {
    Captions,
    Mic,
    Translate,
    Folder,
    Keyboard,
    Reset,
    Refresh,
    Erase,
    Eye,
    EyeOff,
    Stop,
    Cancel,
    Check,
    Palette,
    Download,
    Help,
    Exit,
    Wave,
    Sun,
    Moon,
    ChevronUp,
    ChevronDown,
    None,
}

#[cfg(windows)]
struct Path(ID2D1GeometrySink);
#[cfg(windows)]
impl Path {
    fn begin(&self, x: f32, y: f32) {
        unsafe { self.0.BeginFigure(pt(x, y), D2D1_FIGURE_BEGIN_FILLED) }
    }
    fn line(&self, x: f32, y: f32) {
        unsafe { self.0.AddLine(pt(x, y)) }
    }
    fn cubic(&self, a: [f32; 6]) {
        unsafe {
            self.0.AddBezier(&D2D1_BEZIER_SEGMENT {
                point1: pt(a[0], a[1]),
                point2: pt(a[2], a[3]),
                point3: pt(a[4], a[5]),
            });
        }
    }
    fn end(&self, closed: bool) {
        unsafe {
            self.0.EndFigure(if closed {
                D2D1_FIGURE_END_CLOSED
            } else {
                D2D1_FIGURE_END_OPEN
            })
        }
    }
}
#[cfg(target_os = "macos")]
use super::IconPath as Path;
impl Path {
    fn poly(&self, coords: &[(f32, f32)]) {
        self.begin(coords[0].0, coords[0].1);
        for &(x, y) in &coords[1..] {
            self.line(x, y);
        }
        self.end(false);
    }
    fn dash(&self, x: f32, y: f32, w: f32) {
        self.poly(&[(x, y), (x + w, y)])
    }
    fn rect(&self, x: f32, y: f32, w: f32, h: f32, r: f32) {
        let k = 0.552285 * r;
        let right = x + w;
        let bottom = y + h;
        self.begin(x + r, y);
        self.line(right - r, y);
        self.cubic([right - r + k, y, right, y + r - k, right, y + r]);
        self.line(right, bottom - r);
        self.cubic([
            right,
            bottom - r + k,
            right - r + k,
            bottom,
            right - r,
            bottom,
        ]);
        self.line(x + r, bottom);
        self.cubic([x + r - k, bottom, x, bottom - r + k, x, bottom - r]);
        self.line(x, y + r);
        self.cubic([x, y + r - k, x + r - k, y, x + r, y]);
        self.end(true);
    }
    fn circle(&self, x: f32, y: f32, r: f32) {
        self.rect(x - r, y - r, r * 2., r * 2., r)
    }
    pub(super) fn draw(&self, symbol: Icon) {
        use Icon::*;
        match symbol {
            Captions => {
                self.rect(2., 4., 20., 16., 3.);
                self.dash(5.5, 10., 4.);
                self.dash(13., 10., 5.5);
                self.dash(5.5, 14.5, 7.);
                self.dash(16., 14.5, 2.5);
            }
            Mic => {
                self.rect(8.6, 2., 6.8, 12., 3.4);
                self.begin(5., 10.75);
                self.cubic([5., 20., 19., 20., 19., 10.75]);
                self.end(false);
                self.poly(&[(12., 18.), (12., 22.)]);
                self.dash(9., 22., 6.);
            }
            Translate => {
                self.dash(2., 6., 13.);
                self.poly(&[(8.5, 2.5), (8.5, 6.)]);
                self.begin(12., 6.);
                self.cubic([11., 12., 7., 15.5, 3., 17.5]);
                self.end(false);
                self.begin(5.5, 9.);
                self.cubic([6.5, 12., 8.5, 14., 11., 15.]);
                self.end(false);
                self.poly(&[(12., 21.), (17., 9.), (22., 21.)]);
                self.dash(13.6, 17., 6.8);
            }
            Folder => {
                self.begin(2., 8.);
                self.line(2., 6.);
                self.cubic([2., 4.5, 3., 4., 4.5, 4.]);
                self.line(9., 4.);
                self.line(12., 7.);
                self.line(19.5, 7.);
                self.cubic([21., 7., 22., 8., 22., 9.5]);
                self.line(22., 17.5);
                self.cubic([22., 19., 21., 20., 19.5, 20.]);
                self.line(4.5, 20.);
                self.cubic([3., 20., 2., 19., 2., 17.5]);
                self.end(true);
                self.dash(2., 10., 19.5);
            }
            Keyboard => {
                self.rect(1.7, 5., 20.6, 14., 2.5);
                for y in [9., 12.3] {
                    for x in [5.6, 9.8, 14., 18.2] {
                        self.dash(x, y, 0.3);
                    }
                }
                self.dash(8., 15.5, 8.);
            }
            Reset => {
                self.begin(4., 9.);
                self.cubic([6., 1., 20., 1., 20., 12.]);
                self.cubic([20., 21.5, 7., 23., 4., 15.]);
                self.end(false);
                self.poly(&[(3.5, 3.5), (3.5, 9.5), (9.5, 9.5)]);
            }
            Refresh => {
                self.begin(3., 10.);
                self.cubic([4.5, 2., 15., 0.5, 20., 8.]);
                self.end(false);
                self.poly(&[(20., 3.), (20., 8.), (15., 8.)]);
                self.begin(21., 14.);
                self.cubic([19.5, 22., 9., 23.5, 4., 16.]);
                self.end(false);
                self.poly(&[(4., 21.), (4., 16.), (9., 16.)]);
            }
            Erase => {
                self.begin(7., 20.);
                self.line(2.8, 15.8);
                self.cubic([2., 15., 2., 14., 2.8, 13.2]);
                self.line(12.3, 3.7);
                self.cubic([13.2, 2.8, 14.2, 2.8, 15.1, 3.7]);
                self.line(20.3, 8.9);
                self.cubic([21.1, 9.7, 21.1, 10.7, 20.3, 11.5]);
                self.line(11.8, 20.);
                self.end(true);
                self.poly(&[(6.5, 9.5), (14.3, 17.3)]);
                self.dash(7., 20., 14.5);
            }
            Eye => {
                self.begin(1.8, 12.);
                self.cubic([7., 2.8, 17., 2.8, 22.2, 12.]);
                self.cubic([17., 21.2, 7., 21.2, 1.8, 12.]);
                self.end(true);
                self.circle(12., 12., 3.2);
            }
            EyeOff => {
                self.poly(&[(3., 3.), (21., 21.)]);
                self.begin(6.5, 6.5);
                self.cubic([4., 8., 3., 10., 1.8, 12.]);
                self.cubic([5., 18., 11., 21.5, 17.5, 17.5]);
                self.end(false);
                self.begin(10., 5.5);
                self.cubic([15., 4., 20., 8., 22.2, 12.]);
                self.line(20., 15.);
                self.end(false);
                self.begin(9.7, 9.7);
                self.cubic([7., 13., 11., 17., 14.3, 14.3]);
                self.end(false);
            }
            Stop => self.rect(4.5, 4.5, 15., 15., 3.2),
            Cancel => {
                self.poly(&[(5., 5.), (19., 19.)]);
                self.poly(&[(5., 19.), (19., 5.)]);
            }
            Check => self.poly(&[(3.8, 12.), (9., 17.), (20., 6.)]),
            Palette => {
                self.begin(12., 2.);
                self.cubic([6., 2., 2., 6., 2., 12.]);
                self.cubic([2., 17., 6., 22., 12., 22.]);
                self.cubic([16., 22., 12., 17., 15., 16.]);
                self.cubic([17., 15., 22., 17., 22., 11.]);
                self.cubic([22., 6., 17., 2., 12., 2.]);
                self.end(true);
                for (x, y) in [(7., 10.), (11.5, 6.8), (16.5, 9.), (7.8, 15.2)] {
                    self.dash(x, y, 0.55);
                }
            }
            Download => {
                self.poly(&[(12., 3.), (12., 15.)]);
                self.poly(&[(7., 10.), (12., 15.), (17., 10.)]);
                self.begin(3., 16.);
                self.line(3., 18.);
                self.cubic([3., 20., 4., 21., 6., 21.]);
                self.line(18., 21.);
                self.cubic([20., 21., 21., 20., 21., 18.]);
                self.line(21., 16.);
                self.end(false);
            }
            Help => {
                self.circle(12., 12., 9.5);
                self.begin(9., 9.);
                self.cubic([9., 4.8, 16., 5., 15., 9.5]);
                self.cubic([14.5, 11.4, 12., 11.5, 12., 13.5]);
                self.end(false);
                self.dash(11.9, 17., 0.2);
            }
            Exit => {
                self.begin(10., 3.);
                self.line(5., 3.);
                self.cubic([3.5, 3., 3., 4., 3., 5.5]);
                self.line(3., 18.5);
                self.cubic([3., 20., 4., 21., 5., 21.]);
                self.line(10., 21.);
                self.end(false);
                self.dash(9., 12., 12.);
                self.poly(&[(16., 7.), (21., 12.), (16., 17.)]);
            }
            Wave => {
                for (x, half) in [(3., 2.), (7.5, 6.), (12., 9.), (16.5, 5.), (21., 2.)] {
                    self.poly(&[(x, 12. - half), (x, 12. + half)]);
                }
            }
            Sun => {
                self.circle(12., 12., 4.5);
                for i in 0..8 {
                    let (y, x) = (i as f32 * std::f32::consts::FRAC_PI_4).sin_cos();
                    self.poly(&[
                        (12. + 7.5 * x, 12. + 7.5 * y),
                        (12. + 10. * x, 12. + 10. * y),
                    ]);
                }
            }
            Moon => {
                self.begin(20.9, 14.3);
                self.cubic([15.1, 16.8, 8.1, 10.4, 10.1, 3.2]);
                self.cubic([5.9, 4.1, 2.9, 7.9, 3.0, 12.3]);
                self.cubic([3.2, 22.6, 17.8, 24.8, 20.9, 14.3]);
                self.end(true);
            }
            ChevronUp => self.poly(&[(5., 15.), (12., 8.), (19., 15.)]),
            ChevronDown => self.poly(&[(5., 9.), (12., 16.), (19., 9.)]),
            None => {}
        }
    }
}
#[cfg(windows)]
pub(super) struct Paths(Vec<ID2D1PathGeometry>);
#[cfg(windows)]
impl Paths {
    pub fn new(factory: &ID2D1Factory) -> Result<Self> {
        use Icon::*;
        let mut paths = vec![];
        for symbol in [
            Captions,
            Mic,
            Translate,
            Folder,
            Keyboard,
            Reset,
            Refresh,
            Erase,
            Eye,
            EyeOff,
            Stop,
            Cancel,
            Check,
            Palette,
            Download,
            Help,
            Exit,
            Wave,
            Sun,
            Moon,
            ChevronUp,
            ChevronDown,
        ] {
            let path = unsafe { factory.CreatePathGeometry()? };
            let sink = Path(unsafe { path.Open()? });
            sink.draw(symbol);
            unsafe {
                sink.0.Close()?;
            }
            debug_assert_eq!(paths.len(), symbol as usize);
            paths.push(path);
        }
        Ok(Self(paths))
    }
}
#[cfg(windows)]
impl Surface {
    pub fn icon(&self, b: R, icon: Icon, size: i32, c: u32) {
        let Some(path) = self.g.icons.0.get(icon as usize) else {
            return;
        };
        let length = self.snap(size as f32);
        let factor = length / 24.;
        let left = self.snap(b.cx() - length / 2.);
        let top = self.snap(b.cy() - length / 2.);
        let thickness = if icon == Icon::Check { 2.6 } else { 1.95 };
        unsafe {
            self.target.SetTransform(&transform(factor, left, top));
            if icon == Icon::Stop {
                self.target.FillGeometry(path, self.brush(c), None);
            } else {
                self.target
                    .DrawGeometry(path, self.brush(c), thickness, &self.g.stroke);
            }
            self.target.SetTransform(&transform(1., 0., 0.));
        }
    }
}
