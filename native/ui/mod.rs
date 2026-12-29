mod app;
mod gesture;
mod model;
mod overlay;
mod paint;
mod view;
use crate::{assets, config::Options, logs};
use anyhow::{Result, ensure};
use app::App;
use paint::{bgr, wide};
use sha2::{Digest, Sha256};
use std::{
    cell::{Cell, RefCell},
    ptr::{null, null_mut},
    thread,
    time::{Duration, Instant},
};
use windows_sys::Win32::{
    Foundation::*,
    Graphics::{Dwm::*, Gdi::*},
    System::{LibraryLoader::GetModuleHandleW, Threading::CreateMutexW},
    UI::{HiDpi::*, Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
};

const ACTIVATE: u32 = WM_APP + 31;
const MAIN: &str = "RuZh.Native.Main";
const CAPTION: &str = "RuZh.Native.Caption";
thread_local! {
    static APP:RefCell<Option<App>>=const {RefCell::new(None)};
    static CLOSE_REQUEST:Cell<bool>=const {Cell::new(false)};
    static RESIZED:Cell<bool>=const {Cell::new(false)};
}
fn access(f: impl FnOnce(&mut App)) {
    APP.with(|cell| {
        if let Ok(mut slot) = cell.try_borrow_mut()
            && let Some(a) = slot.as_mut()
        {
            f(a);
        }
    });
}
// No pointer to App is installed in either HWND. A nested window message
// cannot borrow mutable application state already in use by an outer call.
unsafe extern "system" fn caption(hwnd: HWND, msg: u32, w: usize, l: isize) -> isize {
    gesture::dispatch(hwnd, msg, w, l).unwrap_or_else(|| unsafe { DefWindowProcW(hwnd, msg, w, l) })
}
unsafe extern "system" fn main_proc(hwnd: HWND, msg: u32, w: usize, l: isize) -> isize {
    // Win32 never calls a window procedure concurrently for the same thread.
    // All pointers below are message-scoped and not retained after return.
    unsafe {
        match msg {
            WM_GETMINMAXINFO => {
                if let Some(info) = (l as *mut MINMAXINFO).as_mut() {
                    let dpi = GetDpiForWindow(hwnd).max(96) as f32 / 96.;
                    let mut mi = MONITORINFO {
                        cbSize: size_of::<MONITORINFO>() as u32,
                        ..Default::default()
                    };
                    GetMonitorInfoW(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), &mut mi);
                    let (w, h) = (
                        mi.rcWork.right - mi.rcWork.left,
                        mi.rcWork.bottom - mi.rcWork.top,
                    );
                    info.ptMinTrackSize = POINT {
                        x: ((675. * dpi) as i32).min(w.max(480)),
                        y: ((477. * dpi) as i32).min(h.max(320)),
                    };
                }
            }
            WM_PAINT => {
                let mut ps = PAINTSTRUCT::default();
                let dc = BeginPaint(hwnd, &mut ps);
                access(|app| app.blit(dc));
                EndPaint(hwnd, &ps);
            }
            WM_ERASEBKGND => return 1,
            WM_CLOSE => {
                CLOSE_REQUEST.set(true);
                access(|a| a.close());
            }
            WM_QUERYENDSESSION => return 1,
            WM_ENDSESSION if w != 0 => {
                access(|a| a.close());
            }
            WM_DESTROY => {
                PostQuitMessage(0);
            }
            WM_SIZE | WM_MOVE => {
                if msg != WM_SIZE || w as u32 != SIZE_MINIMIZED {
                    RESIZED.set(true);
                }
            }
            WM_DISPLAYCHANGE | WM_SETTINGCHANGE => {
                access(|a| a.monitors());
                RESIZED.set(true);
            }
            WM_DPICHANGED => {
                if let Some(rc) = (l as *const RECT).as_ref() {
                    SetWindowPos(
                        hwnd,
                        null_mut(),
                        rc.left,
                        rc.top,
                        rc.right - rc.left,
                        rc.bottom - rc.top,
                        SWP_NOZORDER | SWP_NOACTIVATE,
                    );
                }
                RESIZED.set(true);
                access(|a| a.monitors());
            }
            WM_TIMER => {
                let mut done = false;
                access(|app| {
                    if CLOSE_REQUEST.get() {
                        app.close();
                    }
                    if RESIZED.replace(false) {
                        app.resize();
                    }
                    app.tick();
                    done = app.done();
                });
                if done {
                    KillTimer(hwnd, 1);
                    DestroyWindow(hwnd);
                }
            }
            WM_SETCURSOR if (l & 65535) as u32 == HTCLIENT => {
                let mut hand = false;
                access(|a| hand = a.hand());
                SetCursor(LoadCursorW(
                    null_mut(),
                    if hand { IDC_HAND } else { IDC_ARROW },
                ));
                return 1;
            }
            WM_MOUSEMOVE | WM_LBUTTONDOWN | WM_LBUTTONUP => {
                let x = l as i16 as i32;
                let y = (l >> 16) as i16 as i32;
                if msg == WM_MOUSEMOVE {
                    let mut track = TRACKMOUSEEVENT {
                        cbSize: size_of::<TRACKMOUSEEVENT>() as u32,
                        dwFlags: TME_LEAVE,
                        hwndTrack: hwnd,
                        dwHoverTime: 0,
                    };
                    TrackMouseEvent(&mut track);
                }
                access(|a| a.mouse(msg, x, y));
            }
            0x02a3 => access(|a| a.leave()), // WM_MOUSELEAVE
            WM_CAPTURECHANGED | WM_CANCELMODE => access(|a| a.cancel()),
            WM_MOUSEWHEEL => access(|a| a.wheel((w >> 16) as i16)),
            WM_KEYDOWN => {
                let key = w as u16;
                if l & (1 << 30) == 0
                    || matches!(
                        key,
                        VK_LEFT | VK_RIGHT | VK_UP | VK_DOWN | VK_TAB | VK_PRIOR | VK_NEXT
                    )
                {
                    let ctrl = GetKeyState(VK_CONTROL as i32) < 0;
                    let shift = GetKeyState(VK_SHIFT as i32) < 0;
                    access(|a| a.key(key, ctrl, shift));
                }
            }
            ACTIVATE => {
                if !CLOSE_REQUEST.get() {
                    if IsIconic(hwnd) != 0 {
                        ShowWindow(hwnd, SW_RESTORE);
                    } else {
                        ShowWindow(hwnd, SW_SHOW);
                    }
                    SetForegroundWindow(hwnd);
                }
            }
            _ => return DefWindowProcW(hwnd, msg, w, l),
        }
        let mut query = None;
        access(|a| {
            if let Some(d) = a.dialog.take() {
                query = Some((d, a.m.lang()));
            }
        });
        // Native pickers have their own modal loop. Drop the RefCell borrow
        // before entering it so captions and SRT continue to advance.
        if let Some((d, lang)) = query {
            let result = app::dialog(hwnd, d, lang);
            access(|a| a.result(d, result));
        }
    }
    0
}
/// Small and large shell icons are different raster sizes in the same ICO.
/// Loading one 32px handle for both slots softens the title bar on most DPIs.
struct WindowIcons {
    dpi: u32,
    small: HICON,
    big: HICON,
}
impl WindowIcons {
    fn install(hwnd: HWND, dpi: u32) -> Option<Self> {
        // SAFETY: LoadImage without LR_SHARED transfers both image handles
        // to us. SendMessage is synchronous; only after it returns do we drop
        // the previous, per-window icons. Shared class icons are never freed.
        unsafe {
            let instance = GetModuleHandleW(null());
            let load = |x, y| {
                LoadImageW(
                    instance,
                    1usize as _,
                    IMAGE_ICON,
                    GetSystemMetricsForDpi(x, dpi),
                    GetSystemMetricsForDpi(y, dpi),
                    LR_DEFAULTCOLOR,
                )
            };
            let icons = Self {
                dpi,
                small: load(SM_CXSMICON, SM_CYSMICON),
                big: load(SM_CXICON, SM_CYICON),
            };
            if icons.small.is_null() || icons.big.is_null() {
                return None;
            }
            SendMessageW(hwnd, WM_SETICON, ICON_SMALL as usize, icons.small as isize);
            SendMessageW(hwnd, WM_SETICON, ICON_BIG as usize, icons.big as isize);
            Some(icons)
        }
    }
}
impl Drop for WindowIcons {
    fn drop(&mut self) {
        for icon in [self.small, self.big] {
            if !icon.is_null() {
                unsafe {
                    DestroyIcon(icon);
                }
            }
        }
    }
}
struct Lease(HANDLE);
impl Drop for Lease {
    fn drop(&mut self) {
        unsafe {
            CloseHandle(self.0);
        }
    }
}
fn lease(name: &str) -> Result<(Lease, bool)> {
    unsafe {
        let h = CreateMutexW(null(), 0, wide(name).as_ptr());
        let exists = GetLastError() == ERROR_ALREADY_EXISTS;
        ensure!(!h.is_null(), "could not acquire application mutex");
        Ok((Lease(h), exists))
    }
}
fn placement(opts: &Options) -> [i32; 4] {
    use overlay::*;
    let list = screens();
    let s = list[nearest(&list, opts.prefs.main_rect.or(opts.prefs.window_rect))];
    if let Some(mut area) = opts.prefs.main_rect {
        area[2] = area[2].max(s.px(675));
        area[3] = area[3].max(s.px(477));
        return s.fit(area);
    }
    let [_, top, _, h] = rect(s, &opts.prefs);
    let gap = s.px(12);
    let mut y = s.y + gap;
    let mut available = s.h - 2 * gap;
    let above = top - s.y - 2 * gap;
    let below = s.y + s.h - top - h - 2 * gap;
    if above.max(below) >= s.px(477) {
        available = above.max(below);
        if below > above {
            y = top + h + gap;
        }
    }
    let width = s.px(962).min((s.w - 2 * gap).max(s.px(675)));
    let height = s.px(746).min(available.max(s.px(477)));
    s.fit([
        s.x + (s.w - width) / 2,
        y + (available - height) / 2,
        width,
        height,
    ])
}

pub fn run(opts: Options) -> Result<()> {
    unsafe {
        SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    }
    let _running = lease(r"Local\RuZhLiveSubtitles.Running")?;
    let hash = format!(
        "{:x}",
        Sha256::digest(assets::data().to_string_lossy().to_lowercase().as_bytes())
    );
    let (_lock, exists) = lease(&format!(r"Local\RuZhLiveSubtitles.Native.{}", &hash[..24]))?;
    let main_class = wide(&format!("{MAIN}.{}", &hash[..12]));
    let overlay_class = wide(CAPTION);
    if exists {
        let started = Instant::now();
        while started.elapsed() < Duration::from_secs(4) {
            unsafe {
                let hwnd = FindWindowW(main_class.as_ptr(), null());
                if !hwnd.is_null() {
                    let mut pid = 0;
                    GetWindowThreadProcessId(hwnd, &mut pid);
                    AllowSetForegroundWindow(pid);
                    PostMessageW(hwnd, ACTIVATE, 0, 0);
                    return Ok(());
                }
            }
            thread::sleep(Duration::from_millis(40));
        }
        anyhow::bail!("another session is closing");
    }
    let area = placement(&opts);
    let title = wide(model::Lang::new(&opts.prefs.ui_language).title());
    let interval = opts.interval;
    unsafe {
        let instance = GetModuleHandleW(null());
        let icon = LoadIconW(instance, 1usize as _);
        for (name, func) in [
            (
                &main_class,
                Some(main_proc as unsafe extern "system" fn(_, _, _, _) -> _),
            ),
            (
                &overlay_class,
                Some(caption as unsafe extern "system" fn(_, _, _, _) -> _),
            ),
        ] {
            let class = WNDCLASSEXW {
                cbSize: size_of::<WNDCLASSEXW>() as u32,
                hInstance: instance,
                lpfnWndProc: func,
                hIcon: icon,
                hIconSm: icon,
                hCursor: LoadCursorW(null_mut(), IDC_ARROW),
                lpszClassName: name.as_ptr(),
                ..Default::default()
            };
            ensure!(
                RegisterClassExW(&class) != 0,
                "window class registration failed"
            );
        }
        // Both are top-level windows. A WM_SIZE/SIZE_MINIMIZED request for
        // the main window must never be inherited by the caption surface.
        let main = CreateWindowExW(
            WS_EX_APPWINDOW,
            main_class.as_ptr(),
            title.as_ptr(),
            WS_OVERLAPPED
                | WS_CAPTION
                | WS_SYSMENU
                | WS_MINIMIZEBOX
                | WS_THICKFRAME
                | WS_CLIPCHILDREN,
            area[0],
            area[1],
            area[2],
            area[3],
            null_mut(),
            null_mut(),
            instance,
            null(),
        );
        ensure!(!main.is_null(), "main window creation failed");
        let overlay = CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED,
            overlay_class.as_ptr(),
            wide("RU → ZH").as_ptr(),
            WS_POPUP,
            0,
            0,
            1,
            1,
            null_mut(),
            null_mut(),
            instance,
            null(),
        );
        ensure!(!overlay.is_null(), "caption window creation failed");
        for (key, value) in [
            (DWMWA_USE_IMMERSIVE_DARK_MODE, 1u32),
            (DWMWA_CAPTION_COLOR, bgr(0x10131a)),
            (DWMWA_TEXT_COLOR, bgr(0xe7edf9)),
        ] {
            DwmSetWindowAttribute(main, key as u32, (&value as *const u32).cast(), 4);
        }
        let mut app = App::create(main, overlay, opts)?;
        app.paint();
        ensure!(
            SetTimer(main, 1, interval, None) != 0,
            "window timer unavailable"
        );
        APP.with(|s| *s.borrow_mut() = Some(app));
        ShowWindow(main, SW_SHOWNORMAL);
        UpdateWindow(main);
        logs::log("", "Rust desktop started");
        let mut msg = MSG::default();
        loop {
            let status = GetMessageW(&mut msg, null_mut(), 0, 0);
            if status <= 0 {
                break;
            }
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        APP.with(|s| {
            s.borrow_mut().take();
        });
        DestroyWindow(overlay);
    }
    logs::log("", "Rust desktop exited");
    Ok(())
}
pub fn error(text: &str) {
    unsafe {
        MessageBoxW(
            null_mut(),
            wide(text).as_ptr(),
            wide("Live Subtitles").as_ptr(),
            MB_OK | MB_ICONERROR,
        );
    }
}
#[cfg(test)]
mod tests;
