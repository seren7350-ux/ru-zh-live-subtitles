//! Convert the shaped runs of one DirectWrite line into an unscaled outline.
//! Baselines and fallback font faces come from the layout, never a manual
//! character-to-glyph mapping. No pointers supplied by DirectWrite escape.
use super::{Surface, r, rgb, transform};
use std::{cell::RefCell, ffi::c_void, rc::Rc};
use windows::{
    Win32::{
        Foundation::{E_NOTIMPL, E_POINTER},
        Graphics::{
            Direct2D::{Common::*, *},
            DirectWrite::*,
        },
    },
    core::{BOOL, IUnknown, Ref, Result, implement},
};
use windows_core::Interface;

type Parts = Rc<RefCell<Vec<Option<ID2D1Geometry>>>>;
#[implement(IDWriteTextRenderer)]
struct Outliner {
    factory: ID2D1Factory,
    parts: Parts,
}
#[allow(non_snake_case)]
impl IDWritePixelSnapping_Impl for Outliner_Impl {
    fn IsPixelSnappingDisabled(&self, _: *const c_void) -> Result<BOOL> {
        // Layout is in DIPs. The complete line is snapped when presented.
        Ok(true.into())
    }
    fn GetCurrentTransform(&self, _: *const c_void, out: *mut DWRITE_MATRIX) -> Result<()> {
        let value = unsafe { out.as_mut() }.ok_or(E_POINTER)?;
        *value = DWRITE_MATRIX {
            m11: 1.,
            m22: 1.,
            ..Default::default()
        };
        Ok(())
    }
    fn GetPixelsPerDip(&self, _: *const c_void) -> Result<f32> {
        Ok(1.)
    }
}
#[allow(non_snake_case)]
impl IDWriteTextRenderer_Impl for Outliner_Impl {
    fn DrawGlyphRun(
        &self,
        _: *const c_void,
        x: f32,
        y: f32,
        _: DWRITE_MEASURING_MODE,
        run: *const DWRITE_GLYPH_RUN,
        _: *const DWRITE_GLYPH_RUN_DESCRIPTION,
        _: Ref<'_, IUnknown>,
    ) -> Result<()> {
        // SAFETY: Draw invokes us synchronously. DirectWrite owns the font
        // face and all three parallel glyph arrays for this call only.
        unsafe {
            let run = run.as_ref().ok_or(E_POINTER)?;
            if run.glyphCount == 0 {
                return Ok(());
            }
            let face = run.fontFace.as_ref().ok_or(E_POINTER)?;
            if run.glyphIndices.is_null() {
                return Err(E_POINTER.into());
            }
            let path = self.factory.CreatePathGeometry()?;
            let sink = path.Open()?;
            face.GetGlyphRunOutline(
                run.fontEmSize,
                run.glyphIndices,
                (!run.glyphAdvances.is_null()).then_some(run.glyphAdvances),
                (!run.glyphOffsets.is_null()).then_some(run.glyphOffsets),
                run.glyphCount,
                run.isSideways.as_bool(),
                run.bidiLevel & 1 != 0,
                &sink,
            )?;
            sink.Close()?;
            let geometry = self
                .factory
                .CreateTransformedGeometry(&path, &transform(1., x, y))?;
            self.parts.borrow_mut().push(Some(geometry.cast()?));
        }
        Ok(())
    }
    fn DrawUnderline(
        &self,
        _: *const c_void,
        _: f32,
        _: f32,
        _: *const DWRITE_UNDERLINE,
        _: Ref<'_, IUnknown>,
    ) -> Result<()> {
        Err(E_NOTIMPL.into())
    }
    fn DrawStrikethrough(
        &self,
        _: *const c_void,
        _: f32,
        _: f32,
        _: *const DWRITE_STRIKETHROUGH,
        _: Ref<'_, IUnknown>,
    ) -> Result<()> {
        Err(E_NOTIMPL.into())
    }
    fn DrawInlineObject(
        &self,
        _: *const c_void,
        _: f32,
        _: f32,
        _: Ref<'_, IDWriteInlineObject>,
        _: BOOL,
        _: BOOL,
        _: Ref<'_, IUnknown>,
    ) -> Result<()> {
        Err(E_NOTIMPL.into())
    }
}

pub(super) fn trace(
    factory: &ID2D1Factory,
    layout: &IDWriteTextLayout,
) -> Result<ID2D1GeometryGroup> {
    let parts = Parts::default();
    let renderer: IDWriteTextRenderer = Outliner {
        factory: factory.clone(),
        parts: parts.clone(),
    }
    .into();
    unsafe {
        layout.Draw(None, &renderer, 0., 0.)?;
        let runs = parts.borrow();
        if runs.is_empty() {
            return Err(E_NOTIMPL.into());
        }
        factory.CreateGeometryGroup(D2D1_FILL_MODE_WINDING, &runs)
    }
}

impl Surface {
    pub(super) fn outline(
        &self,
        shape: &ID2D1GeometryGroup,
        origin: windows_numerics::Vector2,
        outside: f32,
        fill: u32,
        edge: u32,
    ) -> Result<()> {
        let opacity = (fill >> 24) as f32 / 255.;
        if opacity == 0. {
            return Ok(());
        }
        // Draw the stroke first. Cover its inner half with the original
        // fill. Composite the finished pair ONCE at the user's text opacity.

        let t = &self.target;
        unsafe {
            let layer = if opacity < 1. {
                Some(self.opacity_layer()?)
            } else {
                None
            };
            if let Some(layer) = layer {
                let bounds = shape.GetBounds(None)?;
                let b = r(
                    origin.X + bounds.left,
                    origin.Y + bounds.top,
                    bounds.right - bounds.left,
                    bounds.bottom - bounds.top,
                )
                .inset(-outside - 2.);
                let params = D2D1_LAYER_PARAMETERS {
                    contentBounds: b.raw(),
                    opacity,
                    maskTransform: transform(1., 0., 0.),
                    ..Default::default()
                };
                t.PushLayer(&params, layer);
            }
            t.SetTransform(&transform(1., origin.X, origin.Y));
            t.DrawGeometry(shape, self.brush(rgb(edge)), 2. * outside, &self.g.stroke);
            t.FillGeometry(shape, self.brush(rgb(fill)), None);
            t.SetTransform(&transform(1., 0., 0.));
            if layer.is_some() {
                t.PopLayer();
            }
        }
        Ok(())
    }
}
