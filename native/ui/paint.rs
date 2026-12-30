//! Direct2D renders into a full-resolution BGRA back buffer. Win32 only
//! presents the finished pixels (BitBlt / UpdateLayeredWindow). There is no
//! resampling of the client area when the window changes monitor or DPI.
mod continuous;
mod icons;
mod outline;
mod text;
pub use icons::Icon;
pub use text::Font;

use anyhow::{Result, ensure};
use std::{
    cell::{Cell, OnceCell, RefCell},
    ptr::null_mut,
    rc::{Rc, Weak},
};
use windows::Win32::{
    Foundation::RECT,
    Graphics::{
        Direct2D::{Common::*, *},
        DirectWrite::*,
        Dxgi::Common::DXGI_FORMAT_B8G8R8A8_UNORM,
        Gdi::HDC as BoundDC,
    },
};
use windows_numerics::{Matrix3x2, Vector2};
use windows_sys::Win32::{
    Foundation::{HWND, POINT, SIZE},
    Graphics::Gdi::*,
    UI::WindowsAndMessaging::{ULW_ALPHA, UpdateLayeredWindow},
};

pub fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}
pub fn rgb(c: u32) -> u32 {
    0xff000000 | c
}
pub fn alpha(c: u32, a: f64) -> u32 {
    c & 0xffffff | (((a.clamp(0., 1.) * 255.).round() as u32) << 24)
}
pub fn bgr(c: u32) -> u32 {
    (c & 255) << 16 | c & 0xff00 | ((c >> 16) & 255)
}
fn rgba(argb: u32) -> D2D1_COLOR_F {
    let [a, r, g, b] = argb.to_be_bytes().map(|v| v as f32 / 255.);
    D2D1_COLOR_F { r, g, b, a }
}
fn pt(x: f32, y: f32) -> Vector2 {
    Vector2 { X: x, Y: y }
}
fn transform(scale: f32, x: f32, y: f32) -> Matrix3x2 {
    Matrix3x2 {
        M11: scale,
        M22: scale,
        M31: x,
        M32: y,
        ..Default::default()
    }
}

#[derive(Debug, Copy, Clone, Default, PartialEq)]
pub struct R {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
}
pub fn r(x: f32, y: f32, w: f32, h: f32) -> R {
    R { x, y, w, h }
}
impl R {
    pub fn inset(self, v: f32) -> R {
        r(self.x + v, self.y + v, self.w - 2. * v, self.h - 2. * v)
    }
    pub fn right(self) -> f32 {
        self.x + self.w
    }
    pub fn bottom(self) -> f32 {
        self.y + self.h
    }
    pub fn cy(self) -> f32 {
        self.y + self.h * 0.5
    }
    pub fn cx(self) -> f32 {
        self.x + self.w * 0.5
    }
    pub fn contains(self, x: f32, y: f32) -> bool {
        x >= self.x && y >= self.y && x < self.right() && y < self.bottom()
    }
    fn raw(self) -> D2D_RECT_F {
        D2D_RECT_F {
            left: self.x,
            top: self.y,
            right: self.right(),
            bottom: self.bottom(),
        }
    }
    fn rounded(self, radius: f32) -> D2D1_ROUNDED_RECT {
        let radius = radius.min(self.w.min(self.h) * 0.5).max(0.);
        D2D1_ROUNDED_RECT {
            rect: self.raw(),
            radiusX: radius,
            radiusY: radius,
        }
    }
}

/// Immutable factory resources are shared on the GUI thread. Resizing the
/// caption window replaces the target, never the font collection or the icons.
struct Graphics {
    factory: ID2D1Factory,
    stroke: ID2D1StrokeStyle,
    fonts: text::Fonts,
    icons: icons::Paths,
}
impl Graphics {
    fn get() -> Result<Rc<Self>> {
        // Never retain a COM factory into process detach. The last actual
        // window releases the shared graphics resources in the GUI loop.
        thread_local! {static GRAPHICS:RefCell<Weak<Graphics>>=const{RefCell::new(Weak::new())};}
        GRAPHICS.with(|slot| {
            if let Some(g) = slot.borrow().upgrade() {
                return Ok(g);
            }
            // SAFETY: this factory is thread local. The Windows bindings own
            // each returned COM reference, including on initialization errors.
            let (factory, write, stroke) = unsafe {
                let f: ID2D1Factory = D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, None)?;
                let w: IDWriteFactory = DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED)?;
                let props = D2D1_STROKE_STYLE_PROPERTIES {
                    startCap: D2D1_CAP_STYLE_ROUND,
                    endCap: D2D1_CAP_STYLE_ROUND,
                    dashCap: D2D1_CAP_STYLE_ROUND,
                    lineJoin: D2D1_LINE_JOIN_ROUND,
                    miterLimit: 2.,
                    ..Default::default()
                };
                let style = f.CreateStrokeStyle(&props, None)?;
                (f, w, style)
            };
            let g = Rc::new(Self {
                icons: icons::Paths::new(&factory)?,
                factory,
                stroke,
                fonts: text::Fonts::new(write)?,
            });
            slot.replace(Rc::downgrade(&g));
            Ok(g)
        })
    }
}

struct Dib {
    dc: HDC,
    bitmap: HBITMAP,
    original: HGDIOBJ,
    pixels: *mut u32,
}
impl Dib {
    fn new(width: i32, height: i32) -> Result<Self> {
        let mut d = Self {
            dc: null_mut(),
            bitmap: null_mut(),
            original: null_mut(),
            pixels: null_mut(),
        };
        // SAFETY: the 32-bit top-down DIB is selected into exactly one DC.
        // Drop reselects its original object before releasing either handle.
        unsafe {
            d.dc = CreateCompatibleDC(null_mut());
            ensure!(!d.dc.is_null(), "display DC");
            let header = BITMAPINFOHEADER {
                biSize: size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: width,
                biHeight: -height,
                biPlanes: 1,
                biBitCount: 32,
                ..Default::default()
            };
            let info = BITMAPINFO {
                bmiHeader: header,
                ..Default::default()
            };
            let mut bits = null_mut();
            d.bitmap = CreateDIBSection(d.dc, &info, DIB_RGB_COLORS, &mut bits, null_mut(), 0);
            ensure!(!d.bitmap.is_null() && !bits.is_null(), "DIB allocation");
            d.original = SelectObject(d.dc, d.bitmap);
            ensure!(!d.original.is_null(), "DIB selection");
            d.pixels = bits.cast();
        }
        Ok(d)
    }
}
impl Drop for Dib {
    fn drop(&mut self) {
        unsafe {
            if !self.original.is_null() {
                SelectObject(self.dc, self.original);
            }
            if !self.bitmap.is_null() {
                DeleteObject(self.bitmap);
            }
            if !self.dc.is_null() {
                DeleteDC(self.dc);
            }
        }
    }
}

pub struct Surface {
    // Target-dependent objects are dropped before the bound memory DC.
    ink: ID2D1SolidColorBrush,
    caption_layer: OnceCell<ID2D1Layer>,
    target: ID2D1DCRenderTarget,
    buffer: Dib,
    g: Rc<Graphics>,
    layers: bool,
    drawing: Cell<bool>,
    corner_radius: Cell<u32>,
    curves: continuous::Curves,
    clipping: Cell<bool>,
    monitor: Cell<HMONITOR>,
    text: text::Layouts,
    pub width: i32,
    pub height: i32,
    pub scale: f32,
}
impl Surface {
    pub fn new(width: i32, height: i32, scale: f32) -> Result<Self> {
        Self::create(width, height, scale, false)
    }
    pub fn overlay(width: i32, height: i32) -> Result<Self> {
        Self::create(width, height, 1., true)
    }
    fn create(width: i32, height: i32, scale: f32, layers: bool) -> Result<Self> {
        ensure!(
            width > 0
                && height > 0
                && i64::from(width) * i64::from(height) < 100_000_000
                && scale.is_finite()
                && scale > 0.,
            "invalid surface size"
        );
        let g = Graphics::get()?;
        let buffer = Dib::new(width, height)?;
        let props = D2D1_RENDER_TARGET_PROPERTIES {
            r#type: D2D1_RENDER_TARGET_TYPE_DEFAULT,
            pixelFormat: D2D1_PIXEL_FORMAT {
                format: DXGI_FORMAT_B8G8R8A8_UNORM,
                // Both HWNDs are presented by UpdateLayeredWindow. The main
                // surface is cleared to opaque before any ClearType text.
                alphaMode: D2D1_ALPHA_MODE_PREMULTIPLIED,
            },
            dpiX: scale * 96.,
            dpiY: scale * 96.,
            ..Default::default()
        };
        let (target, ink) = unsafe {
            let target = g.factory.CreateDCRenderTarget(&props)?;
            target.BindDC(
                BoundDC(buffer.dc),
                &RECT {
                    left: 0,
                    top: 0,
                    right: width,
                    bottom: height,
                },
            )?;
            target.SetDpi(scale * 96., scale * 96.);
            target.SetAntialiasMode(D2D1_ANTIALIAS_MODE_PER_PRIMITIVE);
            target.SetTextAntialiasMode(if layers {
                D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE
            } else {
                D2D1_TEXT_ANTIALIAS_MODE_CLEARTYPE
            });
            if !layers
                && let Ok(params) = g
                    .fonts
                    .rendering_params(windows::Win32::Graphics::Gdi::HMONITOR(null_mut()))
            {
                target.SetTextRenderingParams(&params);
            }
            let ink = target.CreateSolidColorBrush(&rgba(0xffffffff), None)?;
            (target, ink)
        };
        Ok(Self {
            g,
            buffer,
            ink,
            caption_layer: OnceCell::new(),
            target,
            scale,
            width,
            height,
            layers,
            drawing: Cell::new(false),
            corner_radius: Cell::new(0),
            curves: continuous::Curves::default(),
            clipping: Cell::new(false),
            monitor: Cell::new(null_mut()),
            text: Default::default(),
        })
    }
    pub fn sync_monitor(&self, hwnd: HWND) {
        let monitor = unsafe { MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST) };
        if self.monitor.get() != monitor
            && !monitor.is_null()
            && let Ok(params) = self
                .g
                .fonts
                .rendering_params(windows::Win32::Graphics::Gdi::HMONITOR(monitor))
        {
            unsafe {
                self.target.SetTextRenderingParams(&params);
            }
            self.monitor.set(monitor);
        }
    }
    pub fn blit(&self, dc: HDC) {
        // Both the paint and WM_PRINTCLIENT paths use the final native DIB.
        unsafe {
            BitBlt(
                dc,
                0,
                0,
                self.width,
                self.height,
                self.buffer.dc,
                0,
                0,
                SRCCOPY,
            );
        }
    }
    pub fn size(&self) -> (f32, f32) {
        (
            self.width as f32 / self.scale,
            self.height as f32 / self.scale,
        )
    }
    fn snap(&self, value: f32) -> f32 {
        (value * self.scale).round() / self.scale
    }
    fn snap_rect(&self, b: R) -> R {
        let x = self.snap(b.x);
        let y = self.snap(b.y);
        r(x, y, self.snap(b.right()) - x, self.snap(b.bottom()) - y)
    }
    fn opacity_layer(&self) -> windows_core::Result<&ID2D1Layer> {
        if let Some(layer) = self.caption_layer.get() {
            return Ok(layer);
        }
        let layer = unsafe { self.target.CreateLayer(None)? };
        Ok(self.caption_layer.get_or_init(|| layer))
    }
    fn brush(&self, color: u32) -> &ID2D1SolidColorBrush {
        unsafe {
            self.ink.SetColor(&rgba(color));
        }
        &self.ink
    }
    pub fn clear(&self, color: u32) {
        debug_assert!(!self.drawing.get());
        unsafe {
            self.target.BeginDraw();
            self.target.Clear(Some(&rgba(color)));
        }
        self.drawing.set(true);
    }
    pub fn clear_window(&self, color: u32, scale: f32) {
        self.clear(color);
        self.corner_radius
            .set((super::vinyl::OUTER * scale).round() as u32);
    }
    /// Only touch the four corner squares. Applying coverage after drawing
    /// prevents the footer, sidebar and full-bleed gradients from leaking
    /// through the silhouette. A fully opaque interior retains ClearType.
    fn round_window(&self, radius: u32) {
        let w = self.width as usize;
        let h = self.height as usize;
        let r = (radius as usize).min(w / 2).min(h / 2);
        if r == 0 {
            return;
        }
        let mask = self.curves.mask(r);
        // SAFETY: this is the owned top-down 32bpp DIB. EndDraw has completed
        // and GdiFlush finishes outstanding access by this UI thread. There
        // are no callbacks or further GDI calls during the slice's lifetime.
        let pixels = unsafe {
            GdiFlush();
            std::slice::from_raw_parts_mut(self.buffer.pixels, w * h)
        };
        for y in 0..r {
            for x in 0..r {
                let a = u32::from(mask[y * r + x]);
                if a == 255 {
                    break;
                }
                for i in [
                    y * w + x,
                    y * w + w - 1 - x,
                    (h - 1 - y) * w + x,
                    (h - y) * w - 1 - x,
                ] {
                    let pixel = &mut pixels[i];
                    let premultiplied = pixel
                        .to_le_bytes()
                        .map(|v| ((v as u32 * a + 127) / 255) as u8);
                    *pixel = u32::from_le_bytes(premultiplied);
                    if self.layers && *pixel >> 24 == 0 {
                        // Alpha zero would make a draggable corner pass through.
                        *pixel = 0x01000000;
                    }
                }
            }
        }
    }
    pub fn finish(&self) -> Result<()> {
        if self.drawing.replace(false) {
            self.unclip();
            unsafe {
                self.target.EndDraw(None, None)?;
            }
            self.round_window(self.corner_radius.replace(0));
        }
        Ok(())
    }
    pub fn clip(&self, b: R) {
        self.unclip();
        unsafe {
            self.target
                .PushAxisAlignedClip(&self.snap_rect(b).raw(), D2D1_ANTIALIAS_MODE_ALIASED);
        }
        self.clipping.set(true);
    }
    pub fn unclip(&self) {
        if self.clipping.replace(false) {
            unsafe {
                self.target.PopAxisAlignedClip();
            }
        }
    }
    pub fn rect(&self, b: R, c: u32) {
        unsafe {
            self.target
                .FillRectangle(&self.snap_rect(b).raw(), self.brush(c));
        }
    }
    /// Circular end caps share a centre with a circular switch thumb.
    pub fn pill(&self, b: R, c: u32) {
        let rect = self.snap_rect(b);
        unsafe {
            self.target
                .FillRoundedRectangle(&rect.rounded(b.h / 2.), self.brush(c));
        }
    }
    pub fn round(&self, b: R, rad: f32, c: u32) {
        let b = self.snap_rect(b);
        if b.w > 0. && b.h > 0. {
            unsafe {
                if let Some(path) = self.contour(b, rad) {
                    self.target.FillGeometry(&path, self.brush(c), None);
                } else {
                    self.target
                        .FillRoundedRectangle(&b.rounded(rad), self.brush(c));
                }
            }
        }
    }
    pub fn gradient(&self, b: R, rad: f32, c1: u32, c2: u32) {
        let b = self.snap_rect(b);
        unsafe {
            let gradient = self
                .target
                .CreateGradientStopCollection(
                    &[
                        D2D1_GRADIENT_STOP {
                            position: 0.,
                            color: rgba(c1),
                        },
                        D2D1_GRADIENT_STOP {
                            position: 1.,
                            color: rgba(c2),
                        },
                    ],
                    D2D1_GAMMA_2_2,
                    D2D1_EXTEND_MODE_CLAMP,
                )
                .and_then(|stops| {
                    let props = D2D1_LINEAR_GRADIENT_BRUSH_PROPERTIES {
                        startPoint: pt(b.x, b.y),
                        endPoint: pt(b.right(), b.bottom()),
                    };
                    self.target.CreateLinearGradientBrush(&props, None, &stops)
                });
            match gradient {
                Ok(brush) => {
                    if let Some(path) = self.contour(b, rad) {
                        self.target.FillGeometry(&path, &brush, None);
                    } else {
                        self.target.FillRoundedRectangle(&b.rounded(rad), &brush)
                    }
                }
                Err(_) => self.round(b, rad, c1),
            }
        }
    }
    pub fn border(&self, b: R, rad: f32, t: f32, c: u32) {
        let t = (t * self.scale).round().max(1.) / self.scale;
        let aligned = self.snap_rect(b.inset(-t / 2.)).inset(t / 2.);
        unsafe {
            if let Some(path) = self.contour(aligned, rad) {
                self.target
                    .DrawGeometry(&path, self.brush(c), t, &self.g.stroke);
                return;
            }
            self.target.DrawRoundedRectangle(
                &aligned.rounded(rad),
                self.brush(c),
                t,
                &self.g.stroke,
            );
        }
    }
    pub fn dot(&self, x: f32, y: f32, r: f32, c: u32) {
        let disc = D2D1_ELLIPSE {
            point: pt(x, y),
            radiusX: r,
            radiusY: r,
        };
        unsafe {
            self.target.FillEllipse(&disc, self.brush(c));
        }
    }
    pub fn line(&self, c: u32, t: f32, x: f32, y: f32, u: f32, v: f32) {
        unsafe {
            self.target
                .DrawLine(pt(x, y), pt(u, v), self.brush(c), t, &self.g.stroke);
        }
    }
    pub fn publish(&self, hwnd: HWND, x: i32, y: i32) -> Result<()> {
        self.present(hwnd, Some(POINT { x, y }))
    }
    pub fn publish_main(&self, hwnd: HWND) -> Result<()> {
        // Native move/resize owns the main window's position.
        self.present(hwnd, None)
    }
    fn present(&self, hwnd: HWND, position: Option<POINT>) -> Result<()> {
        self.finish()?;
        let blend = BLENDFUNCTION {
            BlendOp: 0,
            BlendFlags: 0,
            SourceConstantAlpha: 255,
            AlphaFormat: 1,
        };
        let size = SIZE {
            cx: self.width,
            cy: self.height,
        };
        let ok = unsafe {
            UpdateLayeredWindow(
                hwnd,
                null_mut(),
                position
                    .as_ref()
                    .map_or(std::ptr::null(), std::ptr::from_ref),
                &size,
                self.buffer.dc,
                &POINT::default(),
                0,
                &blend,
                ULW_ALPHA,
            )
        };
        if ok == 0 {
            return Err(std::io::Error::last_os_error().into());
        }
        Ok(())
    }
}
impl Drop for Surface {
    fn drop(&mut self) {
        let _ = self.finish();
    }
}

#[cfg(test)]
impl Surface {
    pub(super) fn read_pixels(&self) -> Vec<u32> {
        assert!(!self.drawing.get());
        // EndDraw has already finished; no writer can run during this copy.
        unsafe {
            GdiFlush();
            std::slice::from_raw_parts(
                self.buffer.pixels,
                self.width as usize * self.height as usize,
            )
            .to_vec()
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn opaque_and_transparent_renderers_use_separate_modes() {
        let main = Surface::new(440, 72, 1.).unwrap();
        let caption = Surface::overlay(440, 72).unwrap();
        unsafe {
            assert_eq!(
                main.target.GetTextAntialiasMode(),
                D2D1_TEXT_ANTIALIAS_MODE_CLEARTYPE
            );
            assert_eq!(
                caption.target.GetTextAntialiasMode(),
                D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE
            );
            assert_eq!(
                caption.target.GetPixelFormat().alphaMode,
                D2D1_ALPHA_MODE_PREMULTIPLIED
            );
        }
        for s in [&main, &caption] {
            s.clear(0xff000000);
            s.text(
                r(6., 3., 420., 64.),
                "Данные 14 px | 中文显示 | Aa 012345",
                Font::ui(16, false),
                0xffffffff,
                0,
            );
            s.finish().unwrap();
            let pixels = s.read_pixels();
            let count = pixels.iter().filter(|&&p| p & 0xffffff != 0).count();
            let chroma = pixels
                .iter()
                .filter(|&&p| {
                    let [_, r, g, b] = p.to_be_bytes();
                    r != g || g != b
                })
                .count();
            assert!(count > 200);
            if s.layers {
                assert_eq!(chroma, 0);
            }
            println!("layered={} ink={count} rgb edges={chroma}", s.layers);
        }
    }
    #[test]
    fn outlines_have_clean_edges_and_group_opacity() {
        let s = Surface::overlay(1000, 112).unwrap();
        let font = Font::chinese(48);
        let text = "俄语 Москва 123.45  a² ≤ 3π  (x, y)";
        let paint = |a: u32, edge: bool| {
            s.clear(0);
            s.caption(
                r(12., 0., 968., 112.),
                text,
                font,
                (a << 24) | 0xffffff,
                edge.then_some(a << 24),
            );
            s.finish().unwrap();
            s.read_pixels()
        };
        let regular = paint(255, false);
        let outlined = paint(255, true);
        let translucent = paint(128, true);
        let alpha = |p: u32| (p >> 24) as u8;
        assert!(regular.iter().any(|&p| alpha(p) > 200));
        assert!(
            outlined.iter().filter(|&&p| alpha(p) > 0).count()
                > regular.iter().filter(|&&p| alpha(p) > 0).count()
        );
        assert!(outlined.iter().filter(|&&p| p == 0xff000000).count() > 300);
        assert!(outlined.iter().any(|&p| alpha(p) > 0 && alpha(p) < 255));
        assert!(
            outlined
                .iter()
                .enumerate()
                .all(|(i, &p)| i % 1000 != 0 || alpha(p) == 0)
        );
        let peak = translucent.iter().map(|&p| alpha(p)).max().unwrap();
        println!("Half opacity peak alpha {peak}");
        assert!((127..=129).contains(&peak));
        // Reuse the layer on multiple frames. A stale glyph or accumulated
        // opacity would make the same input produce a different image.
        assert_eq!(translucent, paint(128, true));
        assert!(translucent.iter().all(|&p| {
            let [a, r, g, b] = p.to_be_bytes();
            r <= a && g <= a && b <= a
        }));
    }
    #[test]
    fn zero_background_keeps_the_drag_surface_and_clips_scrolling_text() {
        let surface = Surface::overlay(640, 100).unwrap();
        surface.clear(0x01000000);
        surface.round(r(0., 0., 640., 100.), 10., alpha(0x10131a, 0.));
        surface.clip(r(12., 0., 616., 100.));
        surface.caption(
            r(-80., 0., 1000., 100.),
            "Повторение. Очень длинная строка субтитров",
            Font::russian(41),
            0xddffffff,
            Some(0xdd101010),
        );
        surface.unclip();
        surface.finish().unwrap();
        let data = surface.read_pixels();
        assert!(data.iter().all(|&p| p >> 24 >= 1));
        assert!(
            data.iter()
                .enumerate()
                .all(|(i, &p)| (12..628).contains(&(i % 640)) || p == 0x01000000)
        );
        assert!(data.iter().any(|p| p >> 24 > 200));
    }
    #[test]
    fn vector_icons_render_at_common_dpi_settings() {
        for scale in [1., 1.25, 1.5, 2.] {
            let s = Surface::new((40. * scale) as i32, (40. * scale) as i32, scale).unwrap();
            for icon in [
                Icon::Mic,
                Icon::Folder,
                Icon::Keyboard,
                Icon::Erase,
                Icon::Translate,
                Icon::Palette,
                Icon::Eye,
                Icon::Stop,
            ] {
                s.clear(0xff000000);
                s.icon(r(0., 0., 40., 40.), icon, 20, 0xffffffff);
                s.finish().unwrap();
                let pixels = s.read_pixels();
                let n = pixels.iter().filter(|&&p| p & 255 != 0).count();
                assert!(n > 50, "{icon:?} at {scale}");
                assert!(
                    pixels
                        .iter()
                        .enumerate()
                        .all(|(i, &p)| i % s.width as usize != 0 || p & 255 == 0)
                );
            }
        }
    }
}
