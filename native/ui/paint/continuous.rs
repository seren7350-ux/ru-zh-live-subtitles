//! Continuous-curvature corners for Vinyl. A cubic superellipse has zero
//! curvature where it meets a straight edge. Larger radii are *parallel
//! offsets*, not scaled copies: changing the radius by d moves the outline
//! by d at the diagonal as well as at the two tangent points.
use super::{
    D2D1_BEZIER_SEGMENT, D2D1_FIGURE_BEGIN_FILLED, D2D1_FIGURE_END_CLOSED, ID2D1PathGeometry, R,
    Surface, Vector2, pt,
};
use crate::ui::vinyl;
use std::{cell::RefCell, collections::HashMap, rc::Rc};

struct Point {
    x: f32,
    y: f32,
    dx: f32,
    dy: f32,
}

fn point(t: f32, r: f32, base: f32) -> Point {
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

#[derive(Default)]
pub(super) struct Curves {
    shapes: RefCell<HashMap<[u32; 5], ID2D1PathGeometry>>,
    mask: RefCell<Option<(usize, Rc<[u8]>)>>,
}

impl Curves {
    pub(super) fn mask(&self, r: usize) -> Rc<[u8]> {
        if let Some((key, data)) = self.mask.borrow().as_ref()
            && *key == r
        {
            return data.clone();
        }
        let data = mask(r);
        *self.mask.borrow_mut() = Some((r, data.clone()));
        data
    }
}

/// Numerically integrate horizontal coverage at 16 sub-pixel heights.
/// Only calculated at allocation or scale change; the four corners mirror it.
fn mask(r: usize) -> Rc<[u8]> {
    const SAMPLES: usize = 16;
    let radius = r as f32;
    let base = radius * (vinyl::CONTROL / vinyl::OUTER);
    let mut coverage = vec![0f32; r * r];
    for y in 0..r * SAMPLES {
        let ordinate = radius - (y as f32 + 0.5) / SAMPLES as f32;
        let (mut lo, mut hi) = (0., 1.);
        for _ in 0..20 {
            let t = (lo + hi) * 0.5;
            if point(t, radius, base).y > ordinate {
                lo = t;
            } else {
                hi = t;
            }
        }
        let edge = radius - point((lo + hi) * 0.5, radius, base).x;
        let start = y / SAMPLES * r;
        for (i, c) in coverage[start..start + r].iter_mut().enumerate() {
            *c += (i as f32 + 1. - edge).clamp(0., 1.);
        }
    }
    coverage
        .into_iter()
        .map(|v| (255. * v / SAMPLES as f32).round() as u8)
        .collect()
}

impl Surface {
    pub(super) fn contour(&self, b: R, rad: f32) -> Option<ID2D1PathGeometry> {
        if rad < 4. || b.w < 8. || b.h < 8. {
            return None;
        }
        let rad = rad.min(b.w * 0.5).min(b.h * 0.5);
        let key = [b.x, b.y, b.w, b.h, rad].map(f32::to_bits);
        let mut paths = self.curves.shapes.borrow_mut();
        if let Some(path) = paths.get(&key) {
            return Some(path.clone());
        }
        let path = self.make_contour(b, rad).ok()?;
        if paths.len() >= 192 {
            paths.clear();
        }
        paths.insert(key, path.clone());
        Some(path)
    }

    fn make_contour(&self, b: R, radius: f32) -> windows::core::Result<ID2D1PathGeometry> {
        // Cubic Hermite spans, rotated through all corners. Preserve the
        // flat tangent at either end, including on small window controls.
        const SEGMENTS: usize = 12;
        let step = 1. / SEGMENTS as f32;
        let curve: [Point; SEGMENTS + 1] =
            std::array::from_fn(|i| point(i as f32 * step, radius, vinyl::CONTROL));
        let place = |corner: usize, p: &Point, offset: f32| -> Vector2 {
            let (x, y) = (p.x + offset * p.dx, p.y + offset * p.dy);
            match corner {
                0 => pt(b.right() - radius + x, b.y + radius - y),
                1 => pt(b.right() - radius + y, b.bottom() - radius + x),
                2 => pt(b.x + radius - x, b.bottom() - radius + y),
                _ => pt(b.x + radius - y, b.y + radius - x),
            }
        };
        // SAFETY: the geometry sink only consumes owned values on the UI thread.
        unsafe {
            let path = self.g.factory.CreatePathGeometry()?;
            let sink = path.Open()?;
            sink.BeginFigure(pt(b.x + radius, b.y), D2D1_FIGURE_BEGIN_FILLED);
            for corner in 0..4 {
                sink.AddLine(place(corner, &curve[0], 0.));
                for span in curve.windows(2) {
                    sink.AddBezier(&D2D1_BEZIER_SEGMENT {
                        point1: place(corner, &span[0], step / 3.),
                        point2: place(corner, &span[1], -step / 3.),
                        point3: place(corner, &span[1], 0.),
                    });
                }
            }
            sink.EndFigure(D2D1_FIGURE_END_CLOSED);
            sink.Close()?;
            Ok(path)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn nested_contours_are_equidistant_over_the_entire_turn() {
        for (r, inset) in [(vinyl::OUTER, vinyl::INSET), (vinyl::PANEL, vinyl::INNER)] {
            for i in 0..=256 {
                let t = i as f32 / 256.;
                let a = point(t, r, vinyl::CONTROL);
                let b = point(t, r - inset, vinyl::CONTROL);
                let (dx, dy) = (a.x - b.x, a.y - b.y);
                assert!((dx.hypot(dy) - inset).abs() < 0.0001);
                assert!((dx * a.dx + dy * a.dy).abs() < 0.002);
            }
        }
    }
}
