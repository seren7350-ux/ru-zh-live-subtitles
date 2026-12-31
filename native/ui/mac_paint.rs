//! Core Graphics drawing in logical points. The bitmap is allocated at display
//! resolution by canvas.m; Core Text performs both measurement and drawing.
#[path = "paint/icons.rs"]
mod icons;
use super::{Window, corner, typography::Face, vinyl};
pub use super::{
    geometry::{R, alpha, r, rgb},
    typography::Font,
};
use anyhow::{Result, ensure};
pub use icons::Icon;
use std::{ffi::c_void, ptr::NonNull};

type Canvas = *mut c_void;
#[repr(C)]
#[derive(Clone, Copy)]
struct Typeface {
    size: i32,
    weight: i32,
    chinese: i32,
}
impl From<Font> for Typeface {
    fn from(f: Font) -> Self {
        Self {
            size: f.px,
            weight: f.weight,
            chinese: (f.face == Face::Chinese).into(),
        }
    }
}
unsafe extern "C" {
    fn rz_canvas_new(w: i32, h: i32) -> Canvas;
    fn rz_canvas_release(c: Canvas);
    fn rz_clear(c: Canvas, color: u32, radius: f32);
    fn rz_clip(c: Canvas, area: R);
    fn rz_unclip(c: Canvas);
    fn rz_shape(c: Canvas, area: R, radius: f32, color: u32, mode: i32, width: f32, second: u32);
    fn rz_dot(c: Canvas, x: f32, y: f32, radius: f32, color: u32);
    fn rz_line(c: Canvas, x: f32, y: f32, u: f32, v: f32, width: f32, color: u32);
    fn rz_font_height(f: Typeface) -> f32;
    fn rz_width(f: Typeface, text: *const u8, n: usize) -> f32;
    fn rz_label(
        c: Canvas,
        area: R,
        f: Typeface,
        text: *const u8,
        n: usize,
        color: u32,
        align: i32,
        edge: f32,
        stroke: u32,
    );
    fn rz_publish(c: Canvas, w: Window, position: i32, x: i32, y: i32) -> i32;
    fn rz_icon_begin(c: Canvas, rect: R, size: i32);
    fn rz_icon_point(c: Canvas, kind: i32, x: f32, y: f32);
    fn rz_icon_curve(c: Canvas, coords: *const f32);
    fn rz_icon_end(c: Canvas, color: u32, fill: i32, width: f32);
}
#[unsafe(no_mangle)]
extern "C" fn rz_corner(t: f32, radius: f32) -> corner::Point {
    corner::point(t, radius, vinyl::CONTROL)
}

pub struct Surface {
    pub width: i32,
    pub height: i32,
    pub scale: f32,
    ctx: NonNull<c_void>,
    overlay: bool,
}

impl Surface {
    pub fn new(w: i32, h: i32, scale: f32) -> Result<Self> {
        ensure!(
            w > 0 && h > 0 && w <= 16384 && h <= 16384,
            "invalid drawing size"
        );
        // SAFETY: the canvas owns its bitmap until Drop, never leaves this thread.
        let ctx = NonNull::new(unsafe { rz_canvas_new(w, h) })
            .ok_or_else(|| anyhow::anyhow!("Core Graphics bitmap"))?;
        Ok(Self {
            width: w,
            height: h,
            scale,
            ctx,
            overlay: false,
        })
    }
    pub fn overlay(w: i32, h: i32) -> Result<Self> {
        let mut surface = Self::new(w, h, 1.)?;
        surface.overlay = true;
        Ok(surface)
    }
    pub fn size(&self) -> (f32, f32) {
        (self.width as f32, self.height as f32)
    }
    fn raw(&self) -> Canvas {
        self.ctx.as_ptr()
    }
    pub fn clear_window(&self, color: u32, _scale: f32) {
        unsafe {
            rz_clear(
                self.raw(),
                color,
                if self.overlay { vinyl::OUTER } else { 0. },
            )
        }
    }
    pub fn finish(&self) -> Result<()> {
        self.unclip();
        Ok(())
    }
    pub fn clip(&self, b: R) {
        unsafe { rz_clip(self.raw(), b) }
    }
    pub fn unclip(&self) {
        unsafe { rz_unclip(self.raw()) }
    }
    pub fn rect(&self, b: R, c: u32) {
        self.round(b, 0., c)
    }
    pub fn round(&self, b: R, r: f32, c: u32) {
        unsafe { rz_shape(self.raw(), b, r, c, 0, 0., 0) }
    }
    pub fn pill(&self, b: R, c: u32) {
        unsafe { rz_shape(self.raw(), b, b.h * 0.5, c, 1, 0., 0) }
    }
    pub fn border(&self, b: R, r: f32, t: f32, c: u32) {
        unsafe { rz_shape(self.raw(), b, r, c, 2, t, 0) }
    }
    pub fn gradient(&self, b: R, r: f32, c: u32, c2: u32) {
        unsafe { rz_shape(self.raw(), b, r, c, 3, 0., c2) }
    }
    pub fn dot(&self, x: f32, y: f32, r: f32, c: u32) {
        unsafe { rz_dot(self.raw(), x, y, r, c) }
    }
    pub fn line(&self, c: u32, width: f32, x: f32, y: f32, u: f32, v: f32) {
        unsafe { rz_line(self.raw(), x, y, u, v, width, c) }
    }
    pub fn height(&self, f: Font) -> f32 {
        unsafe { rz_font_height(f.into()) }
    }
    pub fn measure(&self, f: Font, label: &str) -> f32 {
        // All strings are borrowed UTF-8 spans, consumed synchronously in Cocoa.
        unsafe { rz_width(f.into(), label.as_ptr(), label.len()) }
    }
    pub fn text(&self, b: R, label: &str, f: Font, color: u32, align: i32) {
        unsafe {
            rz_label(
                self.raw(),
                b,
                f.into(),
                label.as_ptr(),
                label.len(),
                color,
                align,
                0.,
                0,
            )
        }
    }
    pub fn caption(&self, b: R, label: &str, f: Font, color: u32, stroke: Option<u32>) {
        unsafe {
            rz_label(
                self.raw(),
                b,
                f.into(),
                label.as_ptr(),
                label.len(),
                color,
                -1,
                f.edge(),
                stroke.unwrap_or(0),
            )
        }
    }
    pub fn icon(&self, b: R, icon: Icon, size: i32, color: u32) {
        if icon == Icon::None {
            return;
        }
        unsafe {
            rz_icon_begin(self.raw(), b, size);
        }
        IconPath(self.raw()).draw(icon);
        unsafe {
            rz_icon_end(
                self.raw(),
                color,
                (icon == Icon::Stop).into(),
                if icon == Icon::Check { 2.6 } else { 1.95 },
            );
        }
    }
    pub fn publish(&self, win: Window, x: i32, y: i32) -> Result<()> {
        self.finish()?;
        ensure!(
            unsafe { rz_publish(self.raw(), win, 1, x, y) } != 0,
            "caption presentation failed"
        );
        Ok(())
    }
    pub fn publish_main(&self, win: Window) -> Result<()> {
        ensure!(
            unsafe { rz_publish(self.raw(), win, 0, 0, 0) } != 0,
            "window presentation failed"
        );
        Ok(())
    }
}
impl Drop for Surface {
    fn drop(&mut self) {
        unsafe {
            rz_canvas_release(self.raw());
        }
    }
}
struct IconPath(Canvas);
impl IconPath {
    fn begin(&self, x: f32, y: f32) {
        unsafe { rz_icon_point(self.0, 0, x, y) }
    }
    fn line(&self, x: f32, y: f32) {
        unsafe { rz_icon_point(self.0, 1, x, y) }
    }
    fn cubic(&self, a: [f32; 6]) {
        unsafe { rz_icon_curve(self.0, a.as_ptr()) }
    }
    fn end(&self, closed: bool) {
        if closed {
            unsafe { rz_icon_point(self.0, 2, 0., 0.) }
        }
    }
}
