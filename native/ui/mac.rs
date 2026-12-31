//! AppKit owns both windows and calls this adapter on the main thread.
//! The controller, reading clock, themes, settings, hit targets and layout
//! are shared with the v1.5.2 Windows desktop.
#[path = "app.rs"]
mod app;
#[path = "corner.rs"]
mod corner;
#[path = "geometry.rs"]
mod geometry;
#[path = "gesture.rs"]
mod gesture;
#[path = "mac_input.rs"]
mod input;
#[path = "model.rs"]
mod model;
#[path = "overlay.rs"]
mod overlay;
#[path = "mac_paint.rs"]
mod paint;
#[path = "theme.rs"]
mod theme;
#[path = "typography.rs"]
mod typography;
#[path = "view.rs"]
mod view;
#[path = "vinyl.rs"]
mod vinyl;

use crate::{
    assets,
    config::{Options, Prefs, UiMode},
};
use anyhow::{Result, ensure};
use app::{App, Dialog};
use model::Lang;
use overlay::Screen;
use std::{
    cell::{Cell, RefCell},
    ffi::{CString, c_char, c_void},
    fs::{self, File},
    path::Path,
};
type Window = *mut c_void;
thread_local! {
    static APP:RefCell<Option<App>>=const {RefCell::new(None)};
    static DIALOG:Cell<Option<Dialog>>=const {Cell::new(None)};
    static QUIT:Cell<bool>=const {Cell::new(false)};
}

unsafe extern "C" {
    fn rz_prepare();
    fn rz_create(rect: *const i32, main: *mut Window, caption: *mut Window);
    fn rz_run(interval: u32);
    fn rz_activate_existing();
    fn rz_error(message: *const c_char);
    fn rz_screens(out: *mut i32, count: i32) -> i32;
    fn rz_locale() -> i32;
    fn rz_animation() -> i32;
    fn rz_mic(request: i32) -> i32;
    fn rz_frame(win: Window, area: *mut i32) -> i32;
    fn rz_size(win: Window, size: *mut i32) -> i32;
    fn rz_move(win: Window, area: *const i32);
    fn rz_title(win: Window, s: *const c_char);
    fn rz_mode(win: Window, dark: i32, base: u32);
    fn rz_visibility(win: Window, op: i32);
    fn rz_open(path: *const c_char, reveal: i32) -> i32;
    fn rz_prompt(
        reset: i32,
        initial: u32,
        title: *const c_char,
        question: *const c_char,
        ok: *const c_char,
        cancel: *const c_char,
    );
}
fn string(s: &str) -> CString {
    CString::new(s).unwrap_or_default()
}
pub fn error(s: &str) {
    unsafe {
        rz_error(string(s).as_ptr());
    }
}
pub fn preferred_language() -> i32 {
    unsafe { rz_locale() }
}
fn animations_enabled() -> bool {
    unsafe { rz_animation() != 0 }
}
fn microphone_access(request: bool) -> i32 {
    unsafe { rz_mic(request.into()) }
}
fn screens() -> Vec<Screen> {
    let mut data = [[0i32; 4]; 32];
    // SAFETY: four coordinates per entry. The bridge honours the supplied capacity.
    let n = unsafe { rz_screens(data.as_mut_ptr().cast(), data.len() as i32) };
    let mut list: Vec<_> = data
        .into_iter()
        .take(n.max(0) as usize)
        .filter(|r| r[2] > 0 && r[3] > 0)
        .map(|[x, y, w, h]| Screen {
            x,
            y,
            w,
            h,
            dpi: 96,
        })
        .collect();
    if list.is_empty() {
        list.push(Screen {
            x: 0,
            y: 0,
            w: 1280,
            h: 800,
            dpi: 96,
        });
    }
    list
}
fn main_frame(win: Window) -> Option<[i32; 4]> {
    let mut rect = [0; 4];
    (unsafe { rz_frame(win, rect.as_mut_ptr()) } != 0).then_some(rect)
}
fn client_size(win: Window) -> Option<(i32, i32, f32)> {
    let mut size = [0; 2];
    (unsafe { rz_size(win, size.as_mut_ptr()) } != 0).then_some((size[0], size[1], 1.))
}
fn title(win: Window, text: &str) {
    unsafe { rz_title(win, string(text).as_ptr()) }
}
fn frame_colors(win: Window, p: &Prefs) {
    unsafe {
        rz_mode(
            win,
            (p.ui_mode == UiMode::Dark).into(),
            theme::Palette::new(p).base,
        )
    }
}
fn hide_window(win: Window) {
    unsafe { rz_visibility(win, 0) }
}
fn show_caption(win: Window) {
    unsafe { rz_visibility(win, 1) }
}
fn minimize(win: Window) {
    unsafe { rz_visibility(win, 2) }
}
fn move_window(win: Window, rect: [i32; 4]) {
    unsafe { rz_move(win, rect.as_ptr()) }
}
fn open_path(path: &Path, reveal: bool) -> bool {
    if let Ok(p) = CString::new(path.as_os_str().as_encoded_bytes()) {
        unsafe { rz_open(p.as_ptr(), reveal.into()) != 0 }
    } else {
        false
    }
}

fn access(f: impl FnOnce(&mut App)) {
    APP.with(|a| {
        if let Ok(mut slot) = a.try_borrow_mut()
            && let Some(app) = slot.as_mut()
        {
            f(app);
        }
    });
}
fn present_dialog() {
    let mut request = None;
    access(|app| request = app.dialog.take().map(|d| (d, app.m.lang())));
    if let Some((d, l)) = request {
        let initial = match d {
            Dialog::Reset => 0,
            Dialog::Color(_, v) | Dialog::Accent(v) => v,
        };
        let reset = matches!(d, Dialog::Reset);
        let question = if reset {
            l.t(
                "恢复当前页面的默认设置？",
                "Restore defaults on this page?",
                "Сбросить настройки этой страницы?",
            )
        } else {
            l.t("选取颜色", "Choose a color", "Выберите цвет")
        };
        DIALOG.set(Some(d));
        // The sheet copies these strings before returning. Releasing the app
        // borrow first allows its timer to continue while a colour is chosen.
        unsafe {
            rz_prompt(
                reset.into(),
                initial,
                string(l.title()).as_ptr(),
                string(question).as_ptr(),
                string(l.t("确定", "OK", "ОК")).as_ptr(),
                string(l.t("取消", "Cancel", "Отмена")).as_ptr(),
            );
        }
    }
}
#[unsafe(no_mangle)]
extern "C" fn rz_response(ok: i32, value: u32) {
    if let Some(d) = DIALOG.take() {
        access(|a| a.result(d, (ok != 0).then_some(value)))
    }
}
#[unsafe(no_mangle)]
extern "C" fn rz_permission(granted: i32) {
    access(|a| a.permission_result(granted != 0))
}
#[unsafe(no_mangle)]
extern "C" fn rz_tick() -> i32 {
    let mut done = false;
    access(|a| {
        if QUIT.get() {
            a.close();
        }
        a.tick();
        done = a.done();
    });
    done.into()
}
#[unsafe(no_mangle)]
extern "C" fn rz_quit() {
    QUIT.set(true);
    access(|a| a.close());
}
#[unsafe(no_mangle)]
extern "C" fn rz_resize(monitors: i32) {
    access(|a| {
        if monitors != 0 {
            a.monitors();
        }
        a.resize();
        a.paint();
    });
}
#[unsafe(no_mangle)]
extern "C" fn rz_pointer(kind: u32, x: i32, y: i32) -> i32 {
    let mut hit = 0;
    access(|a| {
        if kind == 3 {
            a.leave();
            a.paint();
            return;
        }
        if kind == 4 {
            a.cancel();
            a.dismiss_theme(false);
            a.paint();
            return;
        }
        if kind == 0 && a.draggable_header(x, y) {
            hit = 1;
            return;
        }
        a.mouse(kind, x, y);
        if a.hand() {
            hit = 2;
        }
    });
    present_dialog();
    hit
}
#[unsafe(no_mangle)]
extern "C" fn rz_scroll(delta: i32) {
    access(|a| a.wheel(delta.clamp(-2400, 2400) as i16))
}
#[unsafe(no_mangle)]
extern "C" fn rz_key(code: u16, command: i32, shift: i32) {
    use input::*;
    let cmd = command != 0;
    access(|a| match (code, cmd) {
        (13, true) => a.close(),
        (VK_RETURN, true) => a.key(VK_F8, false, false),
        _ => a.key(code, cmd, shift != 0),
    });
    present_dialog();
}
#[unsafe(no_mangle)]
extern "C" fn rz_drag(kind: i32, x: i32, y: i32) {
    let mut area = None;
    access(|a| area = Some(a.m.window()));
    if let Some(bounds) = area {
        gesture::mac_drag(kind, bounds, [x, y]);
    }
}

pub fn run(mut opts: Options) -> Result<()> {
    fs::create_dir_all(assets::data())?;
    let lock = File::options()
        .create(true)
        .write(true)
        .truncate(false)
        .open(assets::data().join("session.lock"))?;
    if let Err(e) = lock.try_lock() {
        match e {
            std::fs::TryLockError::WouldBlock => {
                unsafe {
                    rz_activate_existing();
                }
                return Ok(());
            }
            std::fs::TryLockError::Error(e) => return Err(e.into()),
        }
    }
    // SAFETY: AppKit holds both strong window references through the event loop.
    unsafe {
        rz_prepare();
    }
    let rect = vinyl::placement(&mut opts);
    let (mut main, mut cap) = (std::ptr::null_mut(), std::ptr::null_mut());
    unsafe {
        rz_create(rect.as_ptr(), &mut main, &mut cap);
    }
    ensure!(
        !main.is_null() && !cap.is_null(),
        "AppKit window creation failed"
    );
    // The frame is established before event delivery. AppKit need not emit
    // a move/resize notification if the user never touches the window.
    // Retain a normal frame even if the initial window is already zoomed.
    opts.prefs.main_rect = Some(main_frame(main).unwrap_or(rect));
    let interval = opts.interval;
    title(main, Lang::new(&opts.prefs.ui_language).title());
    frame_colors(main, &opts.prefs);
    let mut app = App::create(main, cap, opts)?;
    app.paint();
    APP.with(|s| *s.borrow_mut() = Some(app));
    crate::logs::log("", "Rust desktop started");
    unsafe {
        rz_run(interval);
    }
    APP.with(|s| s.borrow_mut().take());
    crate::logs::log("", "Rust desktop exited");
    drop(lock);
    Ok(())
}
