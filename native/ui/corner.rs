//! The same continuous profile and parallel offsets in points on either platform.
#[repr(C)]
pub(super) struct Point {
    pub x: f32,
    pub y: f32,
    pub dx: f32,
    pub dy: f32,
}

pub(super) fn point(t: f32, r: f32, base: f32) -> Point {
    let (a, b) = (t, 1. - t);
    let (a2, b2) = (a * a, b * b);
    let cube = (a * a2 + b * b2).cbrt();
    let norm = (a2 * a2 + b2 * b2).sqrt();
    let inner = base.min(r);
    let distance = r - inner;
    let pos = inner / cube;
    let offset = distance / norm;
    let tangent = inner / cube.powi(4) + distance * (2. * a * b) / norm.powi(3);
    Point {
        x: pos * a + offset * a2,
        y: pos * b + offset * b2,
        dx: b2 * tangent,
        dy: -a2 * tangent,
    }
}
