//! Direct manipulation of the controls stays independent of caption timing.
use super::{A, App, Hit, Instant};
#[cfg(target_os = "macos")]
use crate::ui::input::*;
#[cfg(windows)]
use windows_sys::Win32::UI::{
    Input::KeyboardAndMouse::*,
    WindowsAndMessaging::{SPI_GETCLIENTAREAANIMATION, SystemParametersInfoW},
};

impl App {
    pub(super) fn grab(&self, mut hit: Hit, x: f32, y: f32) -> Hit {
        if hit.action == A::Scroll && self.limit > 0. {
            let thumb = hit.track.y + hit.track.h * (self.scroll / self.limit);
            hit.track.y += grab_offset(y, thumb, (hit.area.h - hit.track.h) * 0.5);
        } else if let Some(slider) = hit.action.slider(&self.m.p) {
            let thumb = hit.track.x + hit.track.w * slider.fraction();
            hit.track.x += grab_offset(x, thumb, 9.);
        }
        hit
    }

    pub(super) fn adjust(&mut self, h: Hit, x: f32, y: f32) {
        if h.action == A::Scroll {
            self.scroll = ((y - h.track.y) / h.track.h.max(1.)).clamp(0., 1.) * self.limit;
            self.dirty = true;
        } else if let Some(level) = h.action.slider(&self.m.p) {
            let value = level.at((x - h.track.x) / h.track.w);
            if h.action.set_level(&mut self.m.p, value) {
                self.mark();
            }
        }
    }

    /// A slider remains addressable after either a mouse click or keyboard focus.
    pub(super) fn adjust_key(&mut self, key: u16, shift: bool) -> bool {
        let Some(action) = self.focus else {
            return false;
        };
        let Some(level) = action.slider(&self.m.p) else {
            return false;
        };
        if !self.hits.iter().any(|h| h.action == action) {
            return false;
        }
        let step = if shift { 5 } else { 1 };
        let value = match key {
            VK_HOME => level.min,
            VK_END => level.max,
            VK_LEFT | VK_DOWN => level.value - step,
            _ => level.value + step,
        };
        if action.set_level(&mut self.m.p, value) {
            self.mark();
        }
        true
    }
}

fn grab_offset(pointer: f32, center: f32, radius: f32) -> f32 {
    let offset = pointer - center;
    if offset.abs() <= radius { offset } else { 0. }
}

pub(super) struct SwitchMotion {
    action: A,
    from: f32,
    to: f32,
    started: Instant,
}

impl SwitchMotion {
    const SECONDS: f32 = 0.14;

    pub(super) fn begin(action: A, was_on: bool, previous: Option<&Self>) -> Option<Self> {
        // Respect "Animation effects" without adding a new app preference,
        // timer or render loop. No extra paints after the transition settles.
        #[cfg(target_os = "macos")]
        if !crate::ui::animations_enabled() {
            return None;
        }
        #[cfg(windows)]
        {
            let mut enabled: i32 = 0;
            // SAFETY: SPI_GETCLIENTAREAANIMATION writes one BOOL to the supplied address.
            let ok = unsafe {
                SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, (&raw mut enabled).cast(), 0)
            };
            if ok == 0 || enabled == 0 {
                return None;
            }
        }
        let rest = if was_on { 1. } else { 0. };
        let from = previous
            .filter(|m| m.action == action)
            .map_or(rest, |m| m.sample().1);
        Some(Self {
            action,
            from,
            to: 1. - rest,
            started: Instant::now(),
        })
    }

    pub(super) fn done(&self) -> bool {
        self.started.elapsed().as_secs_f32() >= Self::SECONDS
    }

    pub(super) fn sample(&self) -> (A, f32) {
        let t = (self.started.elapsed().as_secs_f32() / Self::SECONDS).min(1.);
        (
            self.action,
            self.to + (self.from - self.to) * (1. - t).powi(3),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_thumb_keeps_the_grab_point_but_clicking_a_track_seeks() {
        assert_eq!(grab_offset(103., 97., 9.), 6.);
        assert_eq!(grab_offset(91., 97., 9.), -6.);
        assert_eq!(grab_offset(72., 97., 9.), 0.);
    }
}
