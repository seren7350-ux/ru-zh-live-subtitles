//! Pointer handling for the non-activating layered window. The stock modal
//! move loop can activate the desktop window and does not resize its DIB.
//! Use the standard non-client targets/cursors, but own the capture.
#[cfg(target_os = "macos")]
use super::input::*;
use super::{
    access,
    overlay::{Screen, nearest},
};
use std::cell::Cell;
#[cfg(windows)]
use std::ptr::null_mut;
#[cfg(windows)]
use windows_sys::Win32::{
    Foundation::{HWND, POINT, RECT},
    Graphics::Gdi::ClientToScreen,
    UI::{Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
};

#[cfg(windows)]
const TRACK: usize = 7;
const GRIP: i32 = 8;
// Keep the diagonal resize grip clear of the inset title buttons.
const CORNER: i32 = 22;
#[cfg(windows)]
fn screen_point(l: isize) -> [i32; 2] {
    [l as i16 as i32, (l >> 16) as i16 as i32]
}
#[cfg(windows)]
fn bounds(hwnd: HWND) -> Option<[i32; 4]> {
    let mut rc = RECT::default();
    (unsafe { GetWindowRect(hwnd, &mut rc) } != 0).then_some([
        rc.left,
        rc.top,
        rc.right - rc.left,
        rc.bottom - rc.top,
    ])
}
fn hit([x, y, w, h]: [i32; 4], point: [i32; 2], dpi: u32) -> u32 {
    let (dx, dy) = (point[0] - x, point[1] - y);
    if !(0..w).contains(&dx) || !(0..h).contains(&dy) {
        return HTNOWHERE;
    }
    let px = |n: i32| (n * dpi.clamp(96, 768) as i32 + 48) / 96;
    let grip = px(GRIP).min(w / 4).min(h / 4);
    let corner = px(CORNER).min(w / 3).min(h / 3);
    let (left, top) = (dx < w / 2, dy < h / 2);
    let (horizontal, vertical) = (dx.min(w - 1 - dx), dy.min(h - 1 - dy));
    if horizontal < corner && vertical < corner {
        match (left, top) {
            (true, true) => HTTOPLEFT,
            (false, true) => HTTOPRIGHT,
            (true, false) => HTBOTTOMLEFT,
            (false, false) => HTBOTTOMRIGHT,
        }
    } else if horizontal < grip {
        if left { HTLEFT } else { HTRIGHT }
    } else if vertical < grip {
        if top { HTTOP } else { HTBOTTOM }
    } else {
        HTCAPTION
    }
}

/// Keep the system move/size loop on the main window. The native title
/// strip is gone, so reserve only unoccupied header space for dragging.
#[cfg(windows)]
pub(super) fn main_hit(hwnd: HWND, l: isize) -> u32 {
    let Some(area) = bounds(hwnd) else {
        return HTCLIENT;
    };
    let pt = screen_point(l);
    let zone = hit(area, pt, super::window_dpi(hwnd));
    if zone != HTCAPTION && unsafe { IsZoomed(hwnd) } == 0 {
        return zone;
    }
    let mut draggable = false;
    access(|app| draggable = app.draggable_header(pt[0] - area[0], pt[1] - area[1]));
    if draggable { HTCAPTION } else { HTCLIENT }
}
#[cfg(windows)]
fn cursor(target: u32) -> *const u16 {
    match target {
        HTTOPLEFT | HTBOTTOMRIGHT => IDC_SIZENWSE,
        HTTOPRIGHT | HTBOTTOMLEFT => IDC_SIZENESW,
        HTLEFT | HTRIGHT => IDC_SIZEWE,
        HTTOP | HTBOTTOM => IDC_SIZENS,
        HTCAPTION => IDC_SIZEALL,
        _ => IDC_ARROW,
    }
}

#[derive(Clone, Copy)]
pub(super) struct Drag {
    area: [i32; 4],
    target: u32,
    start: [i32; 2],
    point: [i32; 2],
    previous: [i32; 2],
    #[cfg(windows)]
    physical: bool,
    auto_height: bool,
}

impl Drag {
    fn new(
        area: [i32; 4],
        target: u32,
        start: [i32; 2],
        #[cfg(windows)] physical: bool,
        auto_height: bool,
    ) -> Self {
        Self {
            area,
            target,
            start,
            point: start,
            previous: start,
            #[cfg(windows)]
            physical,
            auto_height,
        }
    }
    /// Keep the opposite edge fixed when the requested size hits a limit.
    /// The press rectangle, not the latest paint, is the reference throughout.
    pub fn geometry(
        &self,
        screens: &[Screen],
        min_height: i32,
        finish: bool,
    ) -> (usize, [i32; 4], bool) {
        let [mut x, mut y, mut w, mut h] = self.area;
        let dx = self.point[0] - self.start[0];
        let dy = self.point[1] - self.start[1];
        let moving = self.target == HTCAPTION;
        let index = nearest(screens, Some(self.area));
        let s = screens[index];
        if moving {
            x += dx;
            y += dy;
        } else {
            let (right, bottom) = (x + w, y + h);
            let min_width = 520.min(s.w);
            let min_height = min_height.min(s.h);
            if matches!(self.target, HTLEFT | HTTOPLEFT | HTBOTTOMLEFT) {
                x = (x + dx).clamp(s.x, (right - min_width).max(s.x));
                w = right - x;
            }
            if matches!(self.target, HTRIGHT | HTTOPRIGHT | HTBOTTOMRIGHT) {
                w = (w + dx).clamp(min_width, (s.x + s.w - x).max(min_width));
            }
            if matches!(self.target, HTTOP | HTTOPLEFT | HTTOPRIGHT) {
                y = (y + dy).clamp(s.y, (bottom - min_height).max(s.y));
                h = bottom - y;
            }
            if matches!(self.target, HTBOTTOM | HTBOTTOMLEFT | HTBOTTOMRIGHT) {
                h = (h + dy).clamp(min_height, (s.y + s.h - y).max(min_height));
            }
        }
        let area = [x, y, w, h];
        // Permit a continuous crossing of the seam between displays. Only
        // constrain the saved rectangle when the mouse has been released.
        let dest = if moving {
            nearest(screens, Some(area))
        } else {
            index
        };
        let auto = self.auto_height && h == self.area[3];
        (
            dest,
            if finish {
                screens[dest].fit(area)
            } else {
                area
            },
            auto,
        )
    }
}
thread_local! {
    static ACTIVE:Cell<Option<Drag>>=const {Cell::new(None)};
}

fn apply(d: Drag, finish: bool) {
    if d.point != d.start || d.previous != d.start {
        access(|a| a.caption_drag(d, finish));
    }
}
#[cfg(windows)]
fn end(hwnd: HWND, last: Option<[i32; 2]>, release: bool) {
    if let Some(mut d) = ACTIVE.take() {
        if let Some(p) = last {
            d.point = p;
        }
        unsafe {
            KillTimer(hwnd, TRACK);
            if release && GetCapture() == hwnd {
                ReleaseCapture();
            }
        }
        apply(d, true);
    }
}
#[cfg(windows)]
fn point(hwnd: HWND, msg: u32, l: isize) -> [i32; 2] {
    let [x, y] = screen_point(l);
    if matches!(msg, WM_MOUSEMOVE | WM_LBUTTONDOWN | WM_LBUTTONUP) {
        let mut p = POINT { x, y };
        unsafe {
            ClientToScreen(hwnd, &mut p);
        }
        [p.x, p.y]
    } else {
        [x, y]
    }
}
#[cfg(windows)]
fn mouse_pressed() -> bool {
    // GetAsyncKeyState reports physical buttons, including on a left-handed mouse.
    let primary = if unsafe { GetSystemMetrics(SM_SWAPBUTTON) } == 0 {
        VK_LBUTTON
    } else {
        VK_RBUTTON
    };
    unsafe { GetAsyncKeyState(primary as i32) < 0 }
}
#[cfg(windows)]
fn tick(hwnd: HWND) {
    let Some(mut d) = ACTIVE.get() else { return };
    if d.physical {
        // A non-foreground HWND can lose mouse messages outside its visible
        // area. Sample only during a physical press; never take focus.
        let mut p = POINT::default();
        if unsafe { GetCursorPos(&mut p) } != 0 {
            d.point = [p.x, p.y];
        }
        if !mouse_pressed() {
            end(hwnd, Some(d.point), true);
            return;
        }
    }
    if d.point != d.previous {
        apply(d, false);
        if ACTIVE.get().is_some() {
            d.previous = d.point;
            ACTIVE.set(Some(d));
        }
    }
}
#[cfg(windows)]
pub(super) fn dispatch(hwnd: HWND, msg: u32, w: usize, l: isize) -> Option<isize> {
    match msg {
        WM_MOUSEACTIVATE => return Some(MA_NOACTIVATE as isize),
        WM_NCHITTEST => {
            let area = bounds(hwnd)?;
            return Some(hit(area, screen_point(l), super::window_dpi(hwnd)) as isize);
        }
        WM_SETCURSOR => {
            let target = ACTIVE.get().map_or((l & 0xffff) as u32, |d| d.target);
            unsafe {
                SetCursor(LoadCursorW(null_mut(), cursor(target)));
            }
            return Some(1);
        }
        WM_NCLBUTTONDOWN | WM_LBUTTONDOWN => {
            let area = bounds(hwnd)?;
            let pt = point(hwnd, msg, l);
            let target = hit(area, pt, super::window_dpi(hwnd));
            if target == HTNOWHERE || ACTIVE.get().is_some() {
                return Some(0);
            }
            let mut auto = false;
            access(|a| auto = a.m.p.window_rect.is_none_or(|r| r[3] == 0));
            let physical = mouse_pressed();
            let drag = Drag::new(area, target, pt, physical, auto);
            unsafe {
                SetCapture(hwnd);
                if SetTimer(hwnd, TRACK, 16, None) == 0 {
                    if GetCapture() == hwnd {
                        ReleaseCapture();
                    }
                    return Some(0);
                }
                SetCursor(LoadCursorW(null_mut(), cursor(target)));
            }
            ACTIVE.set(Some(drag));
        }
        WM_MOUSEMOVE | WM_NCMOUSEMOVE => {
            if let Some(mut d) = ACTIVE.get() {
                d.point = point(hwnd, msg, l);
                ACTIVE.set(Some(d));
            }
        }
        WM_TIMER if w == TRACK => tick(hwnd),
        WM_LBUTTONUP | WM_NCLBUTTONUP => end(hwnd, Some(point(hwnd, msg, l)), true),
        WM_CAPTURECHANGED => end(hwnd, None, false),
        WM_CANCELMODE | WM_DISPLAYCHANGE | WM_DESTROY => end(hwnd, None, true),
        WM_SHOWWINDOW if w == 0 => end(hwnd, None, true),
        // No non-client system menu or title-bar double-click actions.
        WM_CONTEXTMENU | WM_NCRBUTTONDOWN | WM_NCRBUTTONUP | WM_NCLBUTTONDBLCLK | WM_CLOSE
        | WM_KEYDOWN | WM_SYSKEYDOWN => {}
        WM_SYSCOMMAND
            if matches!(
                w as u32 & 0xfff0,
                SC_CLOSE | SC_MOVE | SC_SIZE | SC_MAXIMIZE | SC_MINIMIZE | SC_MOUSEMENU
            ) => {}
        _ => return None,
    }
    Some(0)
}

#[cfg(target_os = "macos")]
pub(super) fn mac_drag(kind: i32, area: [i32; 4], point: [i32; 2]) {
    ACTIVE.with(|active| {
        if kind == 0 {
            let mut auto = false;
            access(|a| auto = a.m.p.window_rect.is_none_or(|r| r[3] == 0));
            active.set(Some(Drag::new(area, hit(area, point, 96), point, auto)));
        } else if let Some(mut d) = active.take() {
            d.previous = d.point;
            d.point = point;
            apply(d, kind == 2);
            if kind != 2 {
                active.set(Some(d));
            }
        }
    });
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;
    const LEFT: Screen = Screen {
        x: -1920,
        y: -80,
        w: 1920,
        h: 1040,
        dpi: 144,
    };
    const PRIMARY: Screen = Screen {
        x: 0,
        y: 0,
        w: 1920,
        h: 1040,
        dpi: 96,
    };

    #[test]
    fn screen_coordinates_are_signed_and_targets_scale() {
        let area = [-1500, -30, 900, 180];
        let packed = ((-15i32 as u16 as isize) << 16) | (-1490i32 as u16 as isize);
        assert_eq!(screen_point(packed), [-1490, -15]);
        assert_eq!(hit(area, screen_point(packed), 144), HTTOPLEFT);
        assert_eq!(hit(area, [-1490, 60], 96), HTCAPTION);
        assert_eq!(hit(area, [-1490, 60], 144), HTLEFT);
        assert_eq!(hit(area, [-1490, 60], 192), HTLEFT);
        assert_eq!(hit(area, [-600, 60], 144), HTNOWHERE);
        assert_eq!(hit(area, [-1450, 149], 144), HTBOTTOM);
        assert_eq!(hit(area, [-602, 145], 144), HTBOTTOMRIGHT);
        assert_eq!(hit(area, [-1050, 60], 144), HTCAPTION);
    }
    #[test]
    fn grips_use_native_directional_cursors() {
        for (a, b, pointer) in [
            (HTTOP, HTBOTTOM, IDC_SIZENS),
            (HTLEFT, HTRIGHT, IDC_SIZEWE),
            (HTTOPLEFT, HTBOTTOMRIGHT, IDC_SIZENWSE),
            (HTTOPRIGHT, HTBOTTOMLEFT, IDC_SIZENESW),
        ] {
            assert_eq!(cursor(a), pointer);
            assert_eq!(cursor(b), pointer);
        }
        assert_eq!(cursor(HTCAPTION), IDC_SIZEALL);
    }
    #[test]
    fn minimum_size_keeps_the_opposite_corner_stationary() {
        for (target, expected) in [
            (HTTOPLEFT, [480, 240, 520, 60]),
            (HTBOTTOMRIGHT, [100, 100, 520, 60]),
            (HTTOPRIGHT, [100, 240, 520, 60]),
            (HTBOTTOMLEFT, [480, 100, 520, 60]),
        ] {
            let mut d = Drag::new([100, 100, 900, 200], target, [0, 0], false, true);
            d.point = [
                if expected[0] == 480 { 1500 } else { -1500 },
                if expected[1] == 240 { 900 } else { -900 },
            ];
            assert_eq!(d.geometry(&[PRIMARY], 60, true), (0, expected, false));
        }
    }
    #[test]
    fn move_between_displays_and_keep_auto_height() {
        let mut d = Drag::new([100, 200, 900, 160], HTCAPTION, [120, 220], false, true);
        d.point = [-500, 220];
        assert_eq!(
            d.geometry(&[PRIMARY, LEFT], 60, false).1,
            [-520, 200, 900, 160]
        );
        d.point = [-1800, 0];
        assert_eq!(
            d.geometry(&[PRIMARY, LEFT], 60, true),
            (1, [-1820, -20, 900, 160], true)
        );
        d.point = [-2250, 0];
        assert_eq!(
            d.geometry(&[PRIMARY, LEFT], 60, true),
            (1, [-1920, -20, 900, 160], true)
        );
    }
    #[test]
    fn horizontal_only_drag_does_not_override_auto_height() {
        for target in [HTRIGHT, HTTOPRIGHT, HTBOTTOMRIGHT] {
            let mut d = Drag::new([90, 20, 640, 76], target, [700, 25], false, true);
            d.point = [780, 25];
            assert_eq!(
                d.geometry(&[PRIMARY], 60, true),
                (0, [90, 20, 720, 76], true)
            );
        }
    }
}
