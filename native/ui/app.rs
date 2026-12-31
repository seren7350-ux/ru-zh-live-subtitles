#[cfg_attr(target_os = "macos", path = "app/appearance.rs")]
mod appearance;
#[cfg_attr(target_os = "macos", path = "app/interaction.rs")]
mod interaction;
#[cfg(target_os = "macos")]
use super::{Window, input::*};
use super::{
    model::{Action as A, Hit, Model, Notice, Page, Phase},
    overlay::{self, Overlay},
    paint::Surface,
    view::{self, View},
};
use crate::{
    archive::Archive,
    assets,
    audio::{Device, Port},
    config::Options,
    display::Reading,
    logs, process,
    worker::{Message, Worker},
};
use anyhow::Result;
use crossbeam_channel::{Receiver, Sender, unbounded};
use interaction::SwitchMotion;
use std::{
    fs, thread,
    time::{Duration, Instant},
};
#[cfg(windows)]
use windows_sys::Win32::{
    Foundation::{HWND as Window, RECT},
    Graphics::Gdi::*,
    UI::{
        Controls::Dialogs::{CC_FULLOPEN, CC_RGBINIT, CHOOSECOLORW, ChooseColorW},
        Input::KeyboardAndMouse::*,
        Shell::ShellExecuteW,
        WindowsAndMessaging::*,
    },
};
#[cfg(windows)]
use {
    super::paint::{bgr, wide},
    std::{path::PathBuf, ptr::null},
};

enum Reply {
    Inputs(Result<Vec<Device>>),
    Checked(bool),
    Export(Result<logs::Bundle>),
}
#[derive(Clone, Copy)]
pub enum Dialog {
    Color(bool, u32),
    Accent(u32),
    Reset,
}
pub struct App {
    hwnd: Window,
    opts: Options,
    pub m: Model,
    surface: Option<Surface>,
    #[cfg(windows)]
    shell_icons: Option<super::WindowIcons>,
    overlay: Overlay,
    reading: Reading,
    worker: Option<Worker>,
    archive: Option<Archive>,
    session: String,
    tx: Sender<Reply>,
    rx: Receiver<Reply>,
    time: Instant,
    since: Instant,
    notice_at: Instant,
    save_at: Option<Instant>,
    next_paint: Instant,
    pub closing: bool,
    dirty: bool,
    style_dirty: bool,
    scroll: f32,
    limit: f32,
    hits: Vec<Hit>,
    hot: Option<A>,
    focus: Option<A>,
    press: Option<Hit>,
    switch_motion: Option<SwitchMotion>,
    pub dialog: Option<Dialog>,
    last_rect: Option<[i32; 4]>,
    input_ready: bool,
}
impl App {
    pub fn create(hwnd: Window, caption: Window, opts: Options) -> Result<Self> {
        let mut m = Model::new(
            opts.prefs.clone(),
            opts.folder.to_string_lossy().into_owned(),
            opts.session.demo,
        );
        m.no_prefs = !opts.prefs_valid;
        let overlay = Overlay::new(caption, &m.p, m.area())?;
        let (tx, rx) = unbounded();
        let now = Instant::now();
        let mut app = Self {
            hwnd,
            opts,
            m,
            surface: None,
            #[cfg(windows)]
            shell_icons: None,
            overlay,
            reading: Reading::default(),
            worker: None,
            archive: None,
            session: String::new(),
            tx,
            rx,
            time: now,
            since: now,
            notice_at: now,
            save_at: None,
            next_paint: now,
            closing: false,
            dirty: true,
            style_dirty: true,
            scroll: 0.,
            limit: 0.,
            hits: vec![],
            hot: None,
            focus: None,
            press: None,
            switch_motion: None,
            dialog: None,
            last_rect: None,
            input_ready: false,
        };
        let live = !app.opts.session.demo && app.opts.session.wav.is_none();
        if live {
            app.devices();
        }
        if app.m.p.auto_start {
            app.start();
        }
        Ok(app)
    }
    fn now(&self) -> f64 {
        self.time.elapsed().as_secs_f64()
    }
    fn notify(&mut self, n: Notice) {
        self.m.notice = Some(n);
        self.notice_at = Instant::now();
        self.dirty = true;
    }
    fn mark(&mut self) {
        self.style_dirty = true;
        self.dirty = true;
        self.save_at = Some(Instant::now() + Duration::from_millis(500));
    }
    fn remember(&mut self) {
        if self.opts.session.demo || !self.opts.prefs_valid || self.opts.session.wav.is_some() {
            return;
        }
        if let Some(r) = self.last_rect {
            self.m.p.main_rect = Some(r);
        }
        self.m.no_prefs = self.m.p.save().is_err();
    }
    #[cfg(target_os = "macos")]
    pub(super) fn permission_result(&mut self, granted: bool) {
        if self.closing || self.m.phase != Phase::Checking {
            return;
        }
        if granted {
            self.devices();
        } else {
            self.m.phase = Phase::Idle;
            self.m.error = Some("mic_permission".into());
        }
        self.dirty = true;
    }
    fn devices(&mut self) {
        if self.m.querying || self.worker.is_some() {
            return;
        }
        #[cfg(target_os = "macos")]
        match super::microphone_access(self.m.phase == Phase::Checking) {
            0 => return, // Asynchronous consent, or idle with no authorization yet.
            1 => {}
            _ => {
                self.permission_result(false);
                return;
            }
        }
        self.m.querying = true;
        self.dirty = true;
        let tx = self.tx.clone();
        thread::spawn(move || {
            let _ = tx.send(Reply::Inputs(Port::new().and_then(|p| p.devices())));
        });
    }
    fn replies(&mut self) {
        while let Ok(response) = self.rx.try_recv() {
            self.dirty = true;
            match response {
                Reply::Inputs(result) => {
                    self.m.querying = false;
                    self.input_ready = result.is_ok();
                    self.m.inputs = result.unwrap_or_default();
                    if let Some(id) = self.opts.index {
                        if let Some(d) = self.m.inputs.iter().find(|d| d.index == id) {
                            self.m.p.microphone_name = d.name.clone();
                            self.m.p.microphone_host_api = d.host.clone();
                            self.m.selected_index = Some(d.index);
                            self.opts.index = None;
                        } else {
                            self.input_ready = false;
                        }
                    }
                    if !self.input_ready {
                        self.m.error = Some("microphone".into());
                    } else if self.m.error.as_deref() == Some("microphone") {
                        self.m.error = None;
                    }
                    if self.m.phase == Phase::Checking && !self.closing {
                        if self.input_ready {
                            self.launch();
                        } else {
                            self.m.phase = Phase::Idle;
                        }
                    }
                }
                Reply::Checked(ok) => {
                    self.m.verify = false;
                    if ok && self.m.error.as_deref() == Some("assets") {
                        self.m.error = None;
                    }
                    self.notify(if ok {
                        Notice::Checked
                    } else {
                        Notice::Problem("assets".into())
                    });
                }
                Reply::Export(result) => {
                    self.m.export = false;
                    if let Ok(bundle) = result {
                        self.notify(if bundle.incomplete {
                            Notice::Incomplete
                        } else if bundle.has_srt {
                            Notice::Exported
                        } else {
                            Notice::NoCaptions
                        });
                        #[cfg(target_os = "macos")]
                        if std::env::var_os("RU_ZH_DOWNLOADS").is_none() {
                            super::open_path(&bundle.path, true);
                        }
                        #[cfg(windows)]
                        if std::env::var_os("RU_ZH_DOWNLOADS").is_none()
                            && let Some(root) = std::env::var_os("SystemRoot")
                        {
                            let _ = std::process::Command::new(
                                PathBuf::from(root).join("explorer.exe"),
                            )
                            .arg("/select,")
                            .arg(bundle.path)
                            .spawn();
                        }
                    } else {
                        self.notify(Notice::Problem("export".into()));
                    }
                }
            }
        }
    }
    fn start(&mut self) {
        if self.m.active() || self.closing || self.worker.is_some() {
            return;
        }
        self.m.notice = None;
        self.m.error = None;
        // Starting a session must respect an explicit Hide before speech.
        self.m.save_error = false;
        self.m.device = Default::default();
        self.m.stats = Default::default();
        self.m.skip = 0;
        self.m.elapsed = 0;
        self.reading = Reading::default();
        self.dirty = true;
        self.since = Instant::now();
        if self.opts.session.demo || self.opts.session.wav.is_some() {
            self.launch();
        } else {
            self.m.phase = Phase::Checking;
            self.devices();
        }
    }
    fn launch(&mut self) {
        let mut cfg = self.opts.session.clone();
        if !cfg.demo && cfg.wav.is_none() && !self.m.p.microphone_name.is_empty() {
            let expected = Device {
                index: self.m.selected_index.unwrap_or(-1),
                name: self.m.p.microphone_name.clone(),
                host: self.m.p.microphone_host_api.clone(),
                ..Default::default()
            };
            match crate::audio::select(&self.m.inputs, Some(&expected)) {
                Ok(d) => {
                    self.m.selected_index = Some(d.index);
                    cfg.device = Some(d)
                }
                Err(_) => {
                    self.m.phase = Phase::Idle;
                    self.m.error = Some("microphone".into());
                    return;
                }
            }
        }
        let Ok(nonce) = process::nonce() else {
            self.m.phase = Phase::Idle;
            self.m.error = Some("worker_exit".into());
            return;
        };
        self.session = nonce[..32].to_owned();
        cfg.id = self.session.clone();
        cfg.mode = self.m.p.translation_mode.clone();
        cfg.captions = self.m.p.captions.clone();
        logs::log(&self.session, "Subtitle session preparing");
        self.archive = None;
        match Worker::start(&cfg) {
            Ok(worker) => {
                self.worker = Some(worker);
                self.m.phase = Phase::Loading;
                self.m.stage.clear();
                self.m.verified_percent = 0;
            }
            Err(_) => {
                self.m.phase = Phase::Idle;
                self.m.error = Some("worker_exit".into());
                logs::log(&self.session, "Worker launch failed");
            }
        }
    }
    fn stop(&mut self) {
        let preparing = self.m.phase == Phase::Loading;
        self.m.phase = if let Some(w) = &mut self.worker {
            w.stop(preparing, self.closing);
            Phase::Stopping
        } else {
            Phase::Idle
        };
        self.dirty = true;
    }
    pub fn close(&mut self) {
        if self.closing {
            return;
        }
        self.closing = true;
        self.stop();
        self.overlay.hide();
        self.remember();
        #[cfg(target_os = "macos")]
        super::hide_window(self.hwnd);
        #[cfg(windows)]
        unsafe {
            ShowWindow(self.hwnd, SW_HIDE);
        }
    }
    pub fn done(&self) -> bool {
        self.closing && self.worker.is_none() && !self.m.export
    }
    fn handle(&mut self, event: Message) {
        let now = self.now();
        match event {
            Message::Stage(stage) => {
                self.m.stage = stage;
                logs::log(&self.session, &format!("Preparing {}", self.m.stage));
            }
            Message::AssetProgress(percent) => self.m.verified_percent = percent,
            Message::Device(d) => {
                logs::log(
                    &self.session,
                    &format!(
                        "Translation device={} layers={}/{} reason={:?}",
                        d.device, d.gpu_layers, d.total_layers, d.reason
                    ),
                );
                self.m.device = d;
            }
            Message::Listening => {
                self.since = Instant::now();
                if self.m.phase != Phase::Stopping {
                    self.m.phase = Phase::Listening;
                }
                if !self.m.demo {
                    self.archive = Some(Archive::new(&self.opts.folder, &self.session));
                }
                logs::log(&self.session, "Listening");
            }
            Message::Source(i, cue) => {
                if let Some(a) = &mut self.archive {
                    self.m.save_error |= !a.save(i, &cue, None);
                }
                self.reading.confirm(i, &cue);
            }
            Message::Preview(text) => self.reading.preview(text),
            Message::Clause(i, s) => {
                if self.m.phase == Phase::Listening {
                    self.reading.clause(i, s);
                }
            }
            Message::Final {
                index,
                cue,
                zh,
                latency,
            } => {
                if let Some(a) = &mut self.archive {
                    self.m.save_error |= !a.save(index, &cue, Some(&zh));
                }
                self.reading.add(index, &cue, &zh, latency, now);
                if matches!(self.m.error.as_deref(), Some("translation" | "backlog")) {
                    self.m.error = None;
                }
                logs::log(
                    &self.session,
                    &format!(
                        "Translation finished; segment={index} duration_samples={} latency={latency:.3}",
                        cue.end.saturating_sub(cue.start)
                    ),
                );
            }
            Message::Miss(i, reason) => {
                self.reading.miss(i);
                logs::log(
                    &self.session,
                    &format!("Segment failed; index={i} reason={reason}"),
                );
                self.m.error = Some(reason);
            }
            Message::Error(kind) => {
                logs::log(&self.session, &format!("Worker error: {kind}"));
                self.m.error = Some(kind);
            }
            Message::Trace(..) => {}
            Message::Meter(stats) => {
                self.m.stats = stats;
                if self.next_paint > Instant::now() {
                    return;
                }
                self.next_paint = Instant::now() + Duration::from_millis(120);
            }
            Message::Stopped(stats) => {
                self.m.stats = stats;
                self.reading.finish();
            }
        }
        self.dirty = true;
    }
    pub fn tick(&mut self) {
        self.replies();
        if let Some(worker) = self.worker.as_mut() {
            let events = worker.events();
            let done = worker.exited;
            for event in events {
                self.handle(event);
            }
            if done {
                self.worker = None;
                self.m.phase = Phase::Idle;
                self.reading.finish();
                logs::log(
                    &self.session,
                    &format!("Subtitle session stopped; {:?}", self.m.stats),
                );
                self.dirty = true;
            }
        }
        if self.closing {
            return;
        }
        if let Some(motion) = &self.switch_motion {
            self.dirty = true;
            if motion.done() {
                self.switch_motion = None;
            }
        }
        let elapsed = self.since.elapsed().as_secs();
        if self.m.active() && self.m.elapsed != elapsed {
            self.m.elapsed = elapsed;
            self.dirty = true;
            if elapsed > 0 && elapsed.is_multiple_of(30) {
                logs::log(
                    &self.session,
                    &format!("Capture heartbeat; {:?}", self.m.stats),
                );
            }
        }
        if self.m.notice.is_some() && self.notice_at.elapsed().as_secs() >= 5 {
            self.m.notice = None;
            self.dirty = true;
        }
        if self.save_at.is_some_and(|t| t <= Instant::now()) {
            self.remember();
            self.save_at = None;
        }
        let now = self.now();
        if self.style_dirty {
            self.style_dirty = false;
            if self
                .overlay
                .change(&self.m.p, self.m.area(), &mut self.reading, now)
                .is_err()
            {
                self.m.error = Some("overlay".into());
            }
        }
        if self
            .overlay
            .update(&mut self.reading, &self.m.p, now, self.m.hidden)
            .is_err()
        {
            self.m.error = Some("overlay".into());
        }
        self.m.skip = self.reading.skipped;
        self.paint();
    }
    pub(super) fn caption_drag(&mut self, drag: super::gesture::Drag, finish: bool) {
        if self.closing {
            return;
        }
        let min = overlay::minimum_height(self.m.area(), &self.m.p);
        let (screen, mut area, auto) = drag.geometry(&self.m.screens, min, finish);
        let now = self.now();
        if finish {
            if auto {
                area[3] = 0;
            }
            self.m.p.window_rect = Some(area);
            self.m.screen = screen;
            area = self.m.window();
            self.dirty = true;
            // Commit geometry even when the main window is minimized.
            self.remember();
            self.save_at = None;
        }
        let result = self
            .overlay
            .place(
                area,
                &self.m.p,
                self.m.screens[screen],
                &mut self.reading,
                now,
            )
            .and_then(|_| {
                self.overlay
                    .update(&mut self.reading, &self.m.p, now, self.m.hidden)
            });
        if result.is_err() {
            self.m.error = Some("overlay".into());
            self.dirty = true;
        }
    }
    #[cfg(target_os = "macos")]
    pub(super) fn resize(&mut self) {
        if let Some(area) = super::main_frame(self.hwnd) {
            self.last_rect = Some(area);
            self.save_at = Some(Instant::now() + Duration::from_millis(500));
        }
        self.dirty = true;
    }
    #[cfg(windows)]
    pub fn resize(&mut self) {
        if self.closing || unsafe { IsIconic(self.hwnd) != 0 } {
            return;
        }
        let mut rc = RECT::default();
        if unsafe { GetWindowRect(self.hwnd, &mut rc) } != 0
            && rc.left > -30000
            && unsafe { IsZoomed(self.hwnd) } == 0
        {
            self.last_rect = Some([rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top]);
            self.save_at = Some(Instant::now() + Duration::from_millis(500));
        }
        self.dirty = true;
    }
    pub fn monitors(&mut self) {
        self.m.screens = overlay::screens();
        self.m.screen = overlay::nearest(&self.m.screens, self.m.p.window_rect);
        self.style_dirty = true;
        self.dirty = true;
    }
    pub fn paint(&mut self) {
        if !self.dirty || self.closing {
            return;
        }
        #[cfg(windows)]
        let (width, height, scale) = {
            if unsafe { IsIconic(self.hwnd) != 0 } {
                return;
            }
            let mut rc = RECT::default();
            unsafe {
                GetClientRect(self.hwnd, &mut rc);
            }
            let dpi = super::window_dpi(self.hwnd);
            if self.shell_icons.as_ref().is_none_or(|v| v.dpi != dpi)
                && let Some(icons) = super::WindowIcons::install(self.hwnd, dpi)
            {
                self.shell_icons = Some(icons);
            }
            (rc.right, rc.bottom, dpi as f32 / 96.)
        };
        #[cfg(target_os = "macos")]
        let Some((width, height, scale)) = super::client_size(self.hwnd) else {
            return;
        };
        if width <= 0 || height <= 0 {
            return;
        }
        if self
            .surface
            .as_ref()
            .is_none_or(|s| s.width != width || s.height != height || s.scale != scale)
        {
            let Ok(s) = Surface::new(width, height, scale) else {
                return;
            };
            self.surface = Some(s);
        }
        let s = self.surface.as_ref().unwrap();
        #[cfg(windows)]
        s.sync_monitor(self.hwnd);
        for _ in 0..2 {
            let mut v = View::new(
                s,
                &self.m,
                self.hot,
                self.focus,
                self.press.map(|h| h.action),
                self.scroll,
            );
            if let Some(motion) = &self.switch_motion {
                v.switch_position = Some(motion.sample());
            }
            if v.render().is_err() {
                // EndDraw may signal loss of a target after a display change.
                // Retain interaction state and bind a fresh DIB on the next tick.
                self.surface = None;
                self.dirty = true;
                return;
            }
            self.hits = v.hits;
            self.limit = v.max;
            if self.scroll <= self.limit {
                break;
            }
            self.scroll = self.limit;
        }
        if s.publish_main(self.hwnd).is_err() {
            self.surface = None;
            return;
        }
        self.dirty = false;
    }
    #[cfg(windows)]
    pub fn blit(&self, dc: HDC) {
        if let Some(s) = &self.surface {
            s.blit(dc);
        }
    }
    fn hit(&self, x: f32, y: f32) -> Option<Hit> {
        let h = self.surface.as_ref()?.size().1;
        self.hits
            .iter()
            .rev()
            .find(|hit| {
                hit.area.contains(x, y) && (!hit.body || y >= view::HEAD && y < h - view::FOOT)
            })
            .copied()
    }
    pub fn hand(&self) -> bool {
        self.hot.is_some()
    }
    pub fn draggable_header(&self, x: i32, y: i32) -> bool {
        let scale = self.surface.as_ref().map_or(1., |s| s.scale);
        let (x, y) = (x as f32 / scale, y as f32 / scale);
        !self.m.theme_open && (0. ..view::HEAD).contains(&y) && self.hit(x, y).is_none()
    }
    pub fn leave(&mut self) {
        if self.hot.take().is_some() {
            self.dirty = true;
        }
    }
    pub fn cancel(&mut self) {
        self.press = None;
        self.dirty = true;
    }
    pub fn mouse(&mut self, msg: u32, x: i32, y: i32) {
        let scale = self.surface.as_ref().map_or(1., |s| s.scale);
        let (x, y) = (x as f32 / scale, y as f32 / scale);
        let hit = self.hit(x, y);
        let hot = hit.map(|h| h.action);
        if hot != self.hot {
            self.hot = hot;
            self.dirty = true;
        }
        match msg {
            WM_LBUTTONDOWN => {
                if self.m.theme_open && hit.is_none() {
                    if let Some(s) = &self.surface
                        && !view::theme_bounds(s.size().1).contains(x, y)
                    {
                        self.dismiss_theme(false);
                    }
                    self.paint();
                    return;
                }
                self.focus = None;
                // Translate the captured track by the grab offset, leaving the
                // hit targets themselves untouched. Bare-track clicks still seek.
                self.press = hit.map(|h| self.grab(h, x, y));
                self.dirty = true;
                if let Some(h) = self.press {
                    #[cfg(windows)]
                    unsafe {
                        SetCapture(self.hwnd);
                    }
                    if h.action.drag() {
                        if h.action != A::Scroll {
                            self.focus = Some(h.action);
                        }
                        self.adjust(h, x, y);
                    }
                }
            }
            WM_MOUSEMOVE => {
                if let Some(h) = self.press
                    && h.action.drag()
                {
                    self.adjust(h, x, y);
                }
            }
            WM_LBUTTONUP => {
                let down = self.press.take();
                #[cfg(windows)]
                unsafe {
                    ReleaseCapture();
                }
                self.dirty = true;
                if let Some(h) = down {
                    if h.action.drag() {
                        self.adjust(h, x, y);
                    } else if Some(h.action) == hot {
                        self.act(h.action);
                    }
                }
            }
            _ => {}
        }
        self.paint();
    }
    pub fn wheel(&mut self, delta: i16) {
        if self.m.theme_open {
            return;
        }
        self.scroll = (self.scroll - 52. * delta as f32 / 120.).clamp(0., self.limit);
        self.hot = None;
        self.dirty = true;
        self.paint();
    }
    fn page(&mut self, page: Page) {
        self.dismiss_theme(false);
        self.switch_motion = None;
        self.m.page = page;
        self.scroll = 0.;
        self.focus = None;
        self.hot = None;
        self.dirty = true;
        if page == Page::Mic && !self.input_ready && !self.m.active() {
            self.devices();
        }
    }
    fn act(&mut self, a: A) {
        if a == A::Theme || a.theme_option() {
            self.theme_action(a);
            return;
        }
        self.dismiss_theme(false);
        self.m.notice = None;
        self.dirty = true;
        let start = a.toggle_value(&self.m.p);
        let current = self.m.window();
        match a {
            #[cfg(target_os = "macos")]
            A::Minimize => super::minimize(self.hwnd),
            #[cfg(target_os = "macos")]
            A::CloseWindow => self.close(),
            #[cfg(windows)]
            A::Minimize => unsafe {
                PostMessageW(self.hwnd, WM_SYSCOMMAND, SC_MINIMIZE as usize, 0);
            },
            #[cfg(windows)]
            A::CloseWindow => unsafe {
                PostMessageW(self.hwnd, WM_CLOSE, 0, 0);
            },
            A::Page(page) => self.page(page),
            A::Start => {
                if self.m.active() {
                    self.stop();
                } else {
                    self.start();
                }
            }
            A::Quit => self.close(),
            A::Clear => self.reading.clear(),
            A::Hide => self.m.hidden = !self.m.hidden,
            A::Reset => self.dialog = Some(Dialog::Reset),
            A::CustomColor => self.dialog = Some(Dialog::Color(false, self.m.p.foreground(false))),
            A::Stroke => self.dialog = Some(Dialog::Color(true, self.m.p.stroke())),
            A::Refresh => {
                if !self.m.active() {
                    self.devices();
                }
            }
            A::Help | A::OpenSrt | A::OpenLog | A::OpenModels => {
                let path = match a {
                    A::OpenSrt => self.opts.folder.clone(),
                    A::OpenLog => assets::data().join("logs"),
                    A::OpenModels => assets::home().join("assets"),
                    _ => {
                        let guide = assets::home().join("model-assets-setup.txt");
                        if guide.is_file() {
                            guide
                        } else {
                            assets::home().join("runtime/model-assets-setup.md")
                        }
                    }
                };
                if matches!(a, A::OpenLog | A::OpenSrt) {
                    let _ = fs::create_dir_all(&path);
                }
                #[cfg(target_os = "macos")]
                let opened = path.exists() && super::open_path(&path, false);
                #[cfg(windows)]
                let opened = path.exists()
                    && unsafe {
                        ShellExecuteW(
                            self.hwnd,
                            null(),
                            wide(&path.to_string_lossy()).as_ptr(),
                            null(),
                            null(),
                            SW_SHOWNORMAL,
                        )
                    } as usize
                        > 32;
                if !opened {
                    self.notify(Notice::Problem("folder".into()));
                }
            }
            A::Verify if !self.m.verify => {
                let tx = self.tx.clone();
                self.m.verify = true;
                thread::spawn(move || {
                    let _ = tx.send(Reply::Checked(assets::verify(|| false).is_ok()));
                });
            }
            A::Export if !self.m.export => {
                self.m.export = true;
                let tx = self.tx.clone();
                let folder = self.opts.folder.clone();
                let latest = self
                    .archive
                    .as_ref()
                    .and_then(Archive::saved_name)
                    .map(str::to_owned);
                let metrics = serde_json::json!({"session":self.m.stats,"display_skipped":self.m.skip,"translation":self.m.device,"active":self.m.active()});
                logs::log(&self.session, "Daily diagnostics requested");
                let stack = std::backtrace::Backtrace::force_capture();
                let worker = if !self.m.demo && self.m.phase == Phase::Listening {
                    self.worker.as_mut().map(Worker::snapshot)
                } else {
                    None
                };
                let id = self.session.clone();
                thread::spawn(move || {
                    let _ = tx.send(Reply::Export(logs::export(
                        &folder,
                        latest.as_deref(),
                        metrics,
                        &id,
                        stack,
                        worker,
                    )));
                });
            }
            _ => {
                let p = &mut self.m.p;
                match a {
                    A::Russian => p.show_russian = !p.show_russian,
                    A::Double => {
                        p.captions.layout = if p.captions.layout == "single" {
                            "double"
                        } else {
                            "single"
                        }
                        .into()
                    }
                    A::Color(i) => {
                        p.text_color = (i != 0).then(|| format!("#{:06x}", view::COLORS[i]))
                    }
                    A::Outline => p.text_outline = !p.text_outline,
                    A::AutoStroke => p.auto_outline_color = !p.auto_outline_color,
                    A::AutoStart => p.auto_start = !p.auto_start,
                    A::Smart => p.captions.smart_segments = !p.captions.smart_segments,
                    A::Pretranslate => p.captions.pretranslate = !p.captions.pretranslate,
                    A::Mode(mode) if self.m.phase == Phase::Idle => {
                        self.m.p.translation_mode = mode.into();
                        self.m.device = Default::default();
                    }
                    A::Language(code) => {
                        p.ui_language = code.into();
                        let title = self.m.lang().title();
                        #[cfg(target_os = "macos")]
                        super::title(self.hwnd, title);
                        #[cfg(windows)]
                        unsafe {
                            SetWindowTextW(self.hwnd, wide(title).as_ptr());
                        }
                    }
                    A::AutoHeight => {
                        let mut area = current;
                        if p.window_rect.is_some_and(|v| v[3] != 0) {
                            area[3] = 0;
                        }
                        p.window_rect = Some(area);
                    }
                    A::Mic(index) if self.worker.is_none() && !self.m.querying => {
                        let dev = index.and_then(|k| self.m.inputs.get(k));
                        self.m.selected_index = dev.map(|d| d.index);
                        p.microphone_name = dev.map(|d| d.name.clone()).unwrap_or_default();
                        p.microphone_host_api = dev.map(|d| d.host.clone()).unwrap_or_default();
                        self.opts.index = None;
                        self.m.error = None;
                    }
                    _ => return,
                }
                if let Some(was) = start {
                    self.switch_motion = SwitchMotion::begin(a, was, self.switch_motion.as_ref());
                }
                self.mark();
            }
        }
    }
    pub fn key(&mut self, key: u16, ctrl: bool, shift: bool) {
        if self.m.theme_open && !ctrl && self.theme_key(key, shift) {
            self.paint();
            return;
        }
        match (key, ctrl) {
            (VK_F8, _) | (VK_SPACE, true) => self.act(A::Start),
            #[cfg(target_os = "macos")]
            (VK_ESCAPE, _) => super::minimize(self.hwnd),
            #[cfg(windows)]
            (VK_ESCAPE, _) => unsafe {
                ShowWindow(self.hwnd, SW_MINIMIZE);
            },
            (VK_L, true) => self.act(A::Clear),
            (VK_Q, true) => self.close(),
            (VK_H, true) => self.act(A::Hide),
            (VK_OEM_COMMA, true) => self.page(Page::Style),
            (VK_OEM_2, true) => self.page(Page::Keys),
            (VK_TAB, true) => {
                let pages = Page::ALL;
                let at = pages.iter().position(|v| v == &self.m.page).unwrap_or(0);
                self.page(pages[(at + if shift { pages.len() - 1 } else { 1 }) % pages.len()]);
            }
            (VK_TAB, false) => {
                self.hot = None;
                let hits = self
                    .hits
                    .iter()
                    .filter(|h| !matches!(h.action, A::Scroll | A::Minimize | A::CloseWindow))
                    .collect::<Vec<_>>();
                let n = hits.len();
                if n == 0 {
                    return;
                }
                let k = hits
                    .iter()
                    .position(|h| Some(h.action) == self.focus)
                    .map_or(if shift { n - 1 } else { 0 }, |i| {
                        (i + if shift { n - 1 } else { 1 }) % n
                    });
                let h = hits[k];
                self.focus = Some(h.action);
                if h.body {
                    let bottom = self.surface.as_ref().unwrap().size().1 - view::FOOT;
                    let delta = (h.area.y - view::HEAD - 3.).min(0.)
                        + (h.area.bottom() - bottom + 3.).max(0.);
                    self.scroll = (self.scroll + delta).clamp(0., self.limit);
                }
                self.dirty = true;
            }
            (VK_SPACE | VK_RETURN, false) => {
                if let Some(a) = self
                    .focus
                    .filter(|a| self.hits.iter().any(|h| h.action == *a))
                {
                    self.act(a);
                }
            }
            (VK_UP | VK_DOWN | VK_LEFT | VK_RIGHT | VK_HOME | VK_END, _) => {
                if !self.adjust_key(key, shift) {
                    match key {
                        VK_HOME => self.scroll = 0.,
                        VK_END => self.scroll = self.limit,
                        _ => {
                            self.wheel(if matches!(key, VK_UP | VK_RIGHT) {
                                120
                            } else {
                                -120
                            });
                            return;
                        }
                    }
                    self.hot = None;
                    self.dirty = true;
                }
            }
            (VK_PRIOR, _) => self.wheel(720),
            (VK_NEXT, _) => self.wheel(-720),
            _ => {}
        }
        self.paint();
    }
    pub fn result(&mut self, dialog: Dialog, result: Option<u32>) {
        if self.closing {
            return;
        }
        let Some(color) = result else { return };
        match dialog {
            Dialog::Accent(_) => {
                self.change_ui(None, Some(crate::config::Accent::Custom(color)));
                self.paint();
                return;
            }
            Dialog::Color(true, _) => self.m.p.outline_color = format!("#{color:06x}"),
            Dialog::Color(false, _) => self.m.p.text_color = Some(format!("#{color:06x}")),
            Dialog::Reset => {
                let p = &mut self.m.p;
                self.switch_motion = None;
                if self.m.page == Page::Style {
                    self.m.reset_style(self.last_rect);
                } else if self.m.page == Page::Mic {
                    self.m.selected_index = None;
                    p.microphone_name.clear();
                    p.microphone_host_api.clear();
                    self.opts.index = None;
                    p.auto_start = true;
                    self.m.error = None;
                } else if self.m.page == Page::Engine {
                    p.captions.smart_segments = true;
                    p.captions.pretranslate = true;
                    p.translation_mode = "auto".into();
                    self.m.device = Default::default();
                }
                self.opts.prefs_valid = true;
                self.scroll = 0.;
                self.notify(Notice::Saved);
            }
        }
        self.mark();
    }
}
#[cfg(windows)]
pub fn dialog(hwnd: Window, action: Dialog, lang: super::model::Lang) -> Option<u32> {
    match action {
        Dialog::Reset => {
            let text = lang.t(
                "恢复当前页面的默认设置？",
                "Restore defaults on this page?",
                "Сбросить настройки этой страницы?",
            );
            let result = unsafe {
                MessageBoxW(
                    hwnd,
                    wide(text).as_ptr(),
                    wide(lang.title()).as_ptr(),
                    MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION,
                )
            };
            (result == IDYES).then_some(0)
        }
        Dialog::Color(_, initial) | Dialog::Accent(initial) => {
            let mut palette = [0xffffff; 16];
            let mut cc = CHOOSECOLORW {
                lStructSize: size_of::<CHOOSECOLORW>() as u32,
                hwndOwner: hwnd,
                rgbResult: bgr(initial),
                lpCustColors: palette.as_mut_ptr(),
                Flags: CC_RGBINIT | CC_FULLOPEN,
                ..Default::default()
            };
            (unsafe { ChooseColorW(&mut cc) } != 0).then(|| bgr(cc.rgbResult))
        }
    }
}
