//! Logical drawing and hit-test coordinates shared by both renderers.
pub fn rgb(c: u32) -> u32 {
    0xff000000 | c
}
pub fn alpha(c: u32, a: f64) -> u32 {
    c & 0xffffff | (((a.clamp(0., 1.) * 255.).round() as u32) << 24)
}

#[repr(C)]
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
}
