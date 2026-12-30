"""Connect both native Windows surfaces to the existing Python session runtime."""
from __future__ import annotations

from concurrent.futures import Future
from ctypes import byref, c_short, sizeof, wintypes as wt
from dataclasses import replace
from typing import TYPE_CHECKING

from ..diagnostic_export import ExportResult
from ..diagnostic_logging import diagnostic_logger
from ..preferences import NUM_FIELDS
from ..runtime_paths import log_directory
from .desktop_caption import DesktopCaption
from .desktop_geometry import Area, CURSORS, Drag, MOVE, Point, Screen
from .desktop_host import Track, WindowsHost, bounds, cursor, pressed, release, unpack, user
from .desktop_view import COLORS, FOOT, HEAD, PAGES, Hit, View
from .direct2d import Graphics, Surface
from .i18n import translate
from .runtime_view import runtime_label
from .workarea import fit_rectangle

if TYPE_CHECKING:
    from .app import GuiRuntime


class DesktopOverlay:
    def __init__(self, runtime: GuiRuntime) -> None:
        self.runtime, self.state = runtime, runtime.state
        self.host: WindowsHost = runtime.root
        self.graphics = Graphics()
        self.surface: Surface | None = None
        self.running = self.closing = False
        self.replay = getattr(getattr(runtime.controller, "config", None), "replay", None) is not None
        self.demo = not self.replay and runtime.microphone_selector is None
        self.inputs = runtime.microphone_selector.snapshot() if runtime.microphone_selector else None
        self.exporting: Future[ExportResult] | None = None
        self.notice, self.warning, self._until = "", False, 0.
        self.elapsed, self.level, self.stats = "", 0, (0, 0, 0, 0)
        self._baseline = self._counters()
        self._next_level = 0.
        self._checking = False
        self._last: tuple | None = None
        self._shown: Area | None = None
        self._resized = True
        self._moving = False
        self._painting = False
        self.page = "style"
        self.hot = self.down = self.focus = ""
        self.hits: list[Hit] = []
        self.scroll = self.limit = 0.
        self.scale = 1.
        self.drag: Drag | None = None
        self._slider: Hit | None = None
        self._target: Point | None = None
        saved = runtime._preference_snapshot
        main: Area | None = tuple(saved["main_rect"]) if "main_rect" in saved else None
        rect: Area | None = tuple(saved["window_rect"]) if "window_rect" in saved else None
        if rect and rect[3] == 280 and "auto_start" not in saved:
            rect = (*rect[:3], 0)
        screen = Screen.at(rect or main)
        self.subtitle_view = DesktopCaption(self.graphics, screen, self.state, rect)
        self.main_rect = Screen.at(main or rect).main(self.subtitle_view.area, main)
        try:
            self.host.open(self, self.title, self.main_rect, self.subtitle_view.area)
        except BaseException:
            self.dispose()
            raise
        self.render()
        user.ShowWindow(self.host.main, 5)
        self.resized()

    def t(self, zh: str, en: str, ru: str) -> str:
        return {"zh": zh, "en": en, "ru": ru}.get(self.state.ui_language, en)

    @property
    def title(self) -> str:
        return self.t("俄中实时字幕", "Live Subtitles", "Живые субтитры")

    def dispose(self) -> None:
        self.subtitle_view.close()
        if self.surface:
            self.surface.close()
        self.graphics.close()

    def reveal(self) -> None:
        if not self.closing:
            self.host.reveal()

    def _counters(self) -> tuple[int, int, int]:
        m = self.runtime.controller.metrics
        return (m.confirmed_sources, m.received_translations,
                m.failed_segments + m.skipped_translations + m.auto_skipped_displays)

    def start_session(self) -> None:
        self._baseline = self._counters()
        self.notice = ""
        selector = self.runtime.microphone_selector
        if selector:
            self.inputs = selector.snapshot()

    def _update_info(self) -> None:
        now = self.runtime.clock()
        seconds = max(0, int(now - self.runtime.progress.started_at)) if self.running else 0
        self.elapsed = (f"{seconds // 3600:02d}:" if seconds >= 3600 else "") + f"{seconds // 60 % 60:02d}:{seconds % 60:02d}"
        confirmed, translated, failed = (n - base for n, base in zip(self._counters(), self._baseline))
        transport = getattr(self.runtime.controller, "transport", None)
        hits = 0
        if transport is not None:
            hits = transport.pretranslation_hits.value
            if not self.state.listening:
                self.level = 0
            elif now >= self._next_level:
                self.level = transport.input_level.value
                self._next_level = now + .1
        self.stats = (confirmed, translated, hits, failed)
        if self.notice and now >= self._until:
            self.notice = ""
        if self._checking and not self.state.checking_assets and self.runtime.model_assets:
            if self.runtime.model_assets.snapshot().ready:
                self.notify(self.t("校验通过", "Verification complete", "Проверка пройдена"))
            else:
                self.notify(self.t("请检查离线组件", "Check offline components", "Проверьте компоненты"), True)
        self._checking = self.state.checking_assets
        if self.exporting and self.exporting.done():
            try:
                result = self.exporting.result()
                if result.incomplete:
                    key = "ZIP saved to Downloads. Some diagnostics were unavailable."
                elif not result.subtitles:
                    key = "ZIP saved to Downloads. No subtitles found for today."
                else:
                    key = "Today’s logs and subtitles saved to Downloads."
                self.notify(translate(key, self.state.ui_language), result.incomplete or not result.subtitles)
            except Exception:
                self._export_failed()
            self.exporting = None

    def notify(self, message: str, warning=False) -> None:
        self.notice, self.warning, self._until = message, warning, self.runtime.clock() + 5

    def _export_failed(self) -> None:
        diagnostic_logger().exception("Could not export diagnostics ZIP")
        self.notify(translate("Could not export logs. Check disk space and folder permissions.",
                              self.state.ui_language), True)

    def status(self) -> tuple[str, str, bool]:
        t, p = self.t, self.state
        error = p.latest_error or p.srt_error
        if p.stopping:
            label = t("正在停止", "Stopping", "Остановка")
        elif p.listening:
            label = t("正在监听", "Listening", "Идёт запись")
        elif p.preparing:
            label = translate(p.status.split(" · ", 1)[0], p.ui_language)
        elif error:
            label = t("需要检查", "Check settings", "Проверьте настройки")
        else:
            label = t("已停止", "Stopped", "Остановлено")
        if self.notice:
            return label, self.notice, self.warning
        if error:
            return label, translate(error, p.ui_language), True
        if p.translation_runtime:
            name = runtime_label(p.translation_runtime, p.ui_language)
        elif self.replay:
            name = t("录音回放", "WAV replay", "Воспроизведение WAV")
        elif self.demo:
            name = t("不使用麦克风", "No microphone", "Без микрофона")
        elif self.inputs and self.inputs.selected_index is not None:
            name = self.inputs.selected.name(p.ui_language)
        else:
            name = t("系统默认麦克风", "System microphone", "Системный микрофон")
        count = self.stats[1]
        if count:
            name += f" · {count} " + t("条字幕", "caption" if count == 1 else "captions", "субт.")
        return label, name, False

    def set_running(self, running: bool, *, closing=False) -> None:
        self.running, self.closing = running, closing
        self.render()

    def resized(self) -> None:
        hwnd = self.host.main
        if not user.IsIconic(hwnd):
            if not user.IsZoomed(hwnd):
                self.main_rect = bounds(hwnd)
            self._resized = True

    def monitors(self) -> None:
        if not self._moving:
            view = self.subtitle_view
            screen = Screen.at(view.area)
            view.place(screen, screen.caption(self.state, view.preference), view.auto_height)
            self.resized()
            self.render()

    def _panel(self) -> None:
        main = self.host.main
        if self._painting or user.IsIconic(main):
            return
        if self._resized:
            _, _, w, h = bounds(main, client=True)
            if not w or not h:
                return
            self.scale = max(1., user.GetDpiForWindow(main) / 96)
            s = self.surface
            if not s or (w, h, self.scale) != (s.width, s.height, s.scale):
                self.surface = Surface(self.graphics, w, h, scale=self.scale)
                if s:
                    s.close()
            assert self.surface is not None
            self.surface.monitor(user.MonitorFromWindow(main, 2))
            self._resized = False
            self._last = None
        p = self.state
        current = (self.page, self.hot, self.down, self.focus, self.scroll, p.status, self.running,
                   self.elapsed, self.level, self.stats, self.notice, self.warning, p.latest_error, p.srt_error,
                   p.translation_runtime, p.checking_assets, self.exporting)
        if self._last == current or self.surface is None:
            return
        self._painting = True
        try:
            panel = View(self, self.surface)
            panel.render()
            if self.scroll > panel.limit:
                self.scroll = panel.limit
                panel = View(self, self.surface)
                panel.render()
            self.hits, self.limit = panel.hits, panel.limit
            self._last = current
            user.InvalidateRect(main, None, False)
        except OSError:
            self.surface.close()
            self.surface = None
            self._resized = True
            raise
        finally:
            self._painting = False

    def _present(self) -> None:
        if self._moving:
            return
        view, hwnd = self.subtitle_view, self.host.caption
        if not view.visible:
            if self._shown:
                self.end_drag()
                user.ShowWindow(hwnd, 0)
                self._shown = None
            return
        self._moving = True
        try:
            x, y = view.area[:2]
            if view.paint(force=self._shown is None):
                view.surface.publish(hwnd, x, y)
            elif view.area != self._shown:
                user.SetWindowPos(hwnd, None, x, y, 0, 0, 0x15)
            if not self._shown:
                user.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x53)
            self._shown = view.area
        finally:
            self._moving = False

    def render(self) -> None:
        if self.host.finished:
            return
        self._update_info()
        self.subtitle_view.render()
        try:
            self._present()
        except OSError:
            # A display switch can invalidate the bound DC while live audio
            # is running. Retry the current frame with a new target, once.
            self.subtitle_view.recreate()
            self._present()
        try:
            self._panel()
        except OSError:
            self._panel()

    def changed(self) -> None:
        view = self.subtitle_view
        if not self.drag:
            view.place(view.screen, view.screen.caption(self.state, view.preference), view.auto_height)
        self._last = None
        self.render()

    def change_page(self, page: str) -> None:
        self.page = page
        self.scroll = 0.
        self.hot = self.focus = ""
        selector = self.runtime.microphone_selector
        if page == "mic" and selector:
            if not selector.has_refreshed and self.runtime.can_change_microphone():
                self.inputs = self.runtime.refresh_microphones()
            else:
                self.inputs = selector.snapshot()

    def reset_page(self) -> None:
        if self.page != "style" and self.running:
            return
        message = self.t("恢复本页默认设置？", "Restore defaults for this page?", "Сбросить настройки раздела?")
        if user.MessageBoxW(self.host.main, message, self.title, 0x124) != 6 or self.closing:
            return
        self.runtime.restore_defaults({"style": "Appearance", "mic": "Microphone",
                                       "engine": "Engine"}[self.page])
        self.scroll = 0.
        self.notify(self.t("已恢复默认", "Defaults restored", "Настройки сброшены"))

    def act(self, action: str) -> None:
        if self.closing:
            return
        p, runtime = self.state, self.runtime
        key, _, param = action.partition(":")
        idle = not self.running and runtime.can_change_microphone()
        self.notice = ""
        if action in PAGES:
            self.change_page(action)
        elif action == "start":
            if not p.stopping:
                runtime.stop() if self.running else runtime.start()
        elif action == "quit":
            runtime.close()
            return
        elif action == "clear":
            runtime.clear()
        elif action == "hide":
            self.subtitle_view.hidden = not self.subtitle_view.hidden
        elif action == "reset":
            self.reset_page()
        elif action == "refresh" and idle and runtime.microphone_selector:
            self.inputs = runtime.refresh_microphones()
        elif key == "mic" and idle and self.inputs:
            choice = self.inputs.choices[int(param)]
            if choice.available:
                self.inputs = runtime.select_microphone(choice.device_index)
        elif key == "lang":
            p.ui_language = param
            user.SetWindowTextW(self.host.main, self.title)
        elif key == "mode" and idle:
            p.translation_mode = param
            p.translation_runtime = None
        elif action in ("show_russian", "text_outline", "auto_outline_color", "auto_start"):
            setattr(p, action, not getattr(p, action))
        elif action == "height":
            self.subtitle_view.auto_height = not self.subtitle_view.auto_height
        elif action == "layout":
            p.captions = replace(p.captions, layout="single" if p.captions.layout == "double" else "double")
        elif action == "smart_segments":
            p.captions = replace(p.captions, smart_segments=not p.captions.smart_segments)
        elif action == "pretranslate":
            p.captions = replace(p.captions, pretranslate=not p.captions.pretranslate)
        elif key == "color":
            p.text_color = COLORS[int(param)]
        elif action in ("outline_color", "text_color"):
            value = self.host.choose_color(getattr(p, action) or "#ffffff")
            if value and not self.closing:
                setattr(p, action, value)
        elif action == "open_srt":
            runtime.open_subtitles_folder()
        elif action == "open_logs":
            runtime._open_path(log_directory())
        elif action == "open_models":
            runtime.open_model_folder()
        elif action == "help":
            runtime.open_model_instructions()
        elif action == "verify":
            runtime.recheck_model_assets()
        elif action == "export" and self.exporting is None:
            try:
                self.exporting = runtime.export_logs()
            except Exception:
                self._export_failed()
        self.changed()

    def _hit(self, x: float, y: float) -> Hit | None:
        return next((hit for hit in reversed(self.hits)
                     if (not hit.body or HEAD <= y < self._bottom) and hit.area.contains(x, y)), None)

    @property
    def _bottom(self) -> float:
        return self.surface.height / self.scale - FOOT if self.surface else 0

    def _scroll(self, delta: float) -> None:
        self.scroll = min(self.limit, max(0., self.scroll + delta))
        self.hot = ""

    def _adjust(self, hit: Hit, x: float, y: float) -> None:
        key, track = hit.action, hit.track
        if key == "scroll":
            if track.h > 0:
                self.scroll = min(1., max(0., (y - track.y) / track.h)) * self.limit
        elif key in NUM_FIELDS:
            lo, hi = NUM_FIELDS[key]
            fraction = min(1., max(0., (x - track.x) / track.w))
            value = lo + fraction * (hi - lo)
            setattr(self.state, key, round(value, 2) if hi == 1 else round(value))
            self.changed()

    def _mouse(self, msg: int, point: Point) -> None:
        x, y = point[0] / self.scale, point[1] / self.scale
        hit = self._hit(x, y)
        self.hot = hit.action if hit else ""
        hwnd = self.host.main
        if msg == 0x200:
            user.TrackMouseEvent(byref(Track(sizeof(Track), 2, hwnd, 0)))
            if self._slider:
                self._adjust(self._slider, x, y)
        elif msg == 0x201:
            self.focus = ""
            self.down = self.hot
            if hit:
                user.SetCapture(hwnd)
                if hit.action in NUM_FIELDS or hit.action == "scroll":
                    self._slider = hit
                    self._adjust(hit, x, y)
        else:
            action, slider = self.down, self._slider
            self.down, self._slider = "", None
            release(hwnd)
            if slider:
                self._adjust(slider, x, y)
            elif action and action == self.hot:
                self.act(action)

    def key(self, key: int, ctrl: bool, shift: bool) -> None:
        if key == 0x77 or ctrl and key == 0x20:
            self.act("start")
        elif key == 27:
            user.ShowWindow(self.host.main, 6)
        elif ctrl and key in (76, 81, 72, 188, 191):
            self.act({76: "clear", 81: "quit", 72: "hide", 188: "style", 191: "keys"}[key])
        elif key == 9 and ctrl:
            pages = list(PAGES)
            self.act(pages[(pages.index(self.page) + (-1 if shift else 1)) % len(pages)])
        elif key == 9:
            choices = [h for h in self.hits if h.action != "scroll"]
            if not choices:
                return
            pos = next((i for i, h in enumerate(choices) if h.action == self.focus), 0 if shift else -1)
            hit = choices[(pos + (-1 if shift else 1)) % len(choices)]
            self.focus = hit.action
            self.hot = ""
            if hit.body:
                self._scroll(min(0., hit.area.y - HEAD - 3) + max(0., hit.area.bottom - self._bottom + 3))
        elif key in (13, 32):
            if self.focus and any(h.action == self.focus for h in self.hits):
                self.act(self.focus)
        elif key in (37, 38, 39, 40):
            direction = 1 if key in (38, 39) else -1
            if self.focus in NUM_FIELDS and any(h.action == self.focus for h in self.hits):
                lo, hi = NUM_FIELDS[self.focus]
                current = getattr(self.state, self.focus)
                value = current + direction * (.01 if hi == 1 else 1)
                setattr(self.state, self.focus, min(hi, max(lo, round(value, 2))))
                self.changed()
            else:
                self._scroll(-direction * 48)
        elif key in (33, 34):
            self._scroll(-288 if key == 33 else 288)

    def main_message(self, msg: int, w: int, l: int) -> int | None:
        if self.closing:
            return None
        if msg == 0x20 and l & 65535 == 1:
            cursor(32649 if self.hot else 32512)
            return 1
        if msg in (0x200, 0x201, 0x202):
            self._mouse(msg, unpack(l))
        elif msg == 0x2a3:
            self.hot = ""
        elif msg in (0x215, 0x1f):
            self.down, self._slider = "", None
            if msg == 0x1f:
                release(self.host.main)
        elif msg == 0x20a:
            self._scroll(-c_short(w >> 16).value * .4)
        elif msg == 0x100:
            if not l & (1 << 30) or w in (9, 33, 34, 37, 38, 39, 40):
                self.key(w, user.GetKeyState(17) < 0, user.GetKeyState(16) < 0)
        else:
            return None
        self._panel()
        return 0

    def _drag_to(self, drag: Drag, point: Point, finish=False) -> None:
        view = self.subtitle_view
        rect = drag.geometry(point, drag.screen.minimum_height(self.state))
        screen = Screen.at(rect) if drag.target == MOVE else drag.screen
        auto = drag.auto_height and rect[3] == drag.rect[3]
        if finish:
            rect = fit_rectangle(rect, screen.work)
            if auto and drag.screen.dpi != screen.dpi:
                rect = screen.caption(self.state, (*rect[:3], 0))
        view.place(screen, rect, auto)
        self._present()
        if finish:
            self._last = None
            self._panel()

    def end_drag(self, point: Point | None = None, *, captured=True) -> None:
        drag, self.drag = self.drag, None
        if not drag:
            return
        user.KillTimer(self.host.caption, 7)
        if captured:
            release(self.host.caption)
        self._drag_to(drag, point or self._target or drag.start, finish=True)

    def _track(self, drag: Drag) -> None:
        if drag.physical:
            pos = wt.POINT()
            if user.GetCursorPos(byref(pos)):
                self._target = pos.x, pos.y
            if not pressed():
                self.end_drag()
                return
        if self._target:
            self._drag_to(drag, self._target)

    def caption_message(self, msg: int, w: int, l: int) -> int | None:
        hwnd = self.host.caption
        view = self.subtitle_view
        if msg == 0x21:  # WM_MOUSEACTIVATE: preserve slide-show focus
            return 3
        if msg == 0x84:
            return view.screen.hit(view.area, unpack(l))
        if msg == 0x20:
            cursor(CURSORS.get(self.drag.target if self.drag else l & 65535, 32512))
            return 1
        if msg in (0x10, 0x7b, 0xa3, 0xa4, 0xa5, 0x203, 0x204, 0x205, 0x112):
            # Never offer a system menu or independent close action here.
            return 0
        if msg in (0x215, 0x1f):
            self.end_drag(captured=msg == 0x1f)
        elif msg == 0x113 and w == 7:
            if self.drag:
                self._track(self.drag)
        elif msg in (0xa0, 0xa1, 0xa2, 0x200, 0x201, 0x202):
            point = unpack(l)
            if msg >= 0x200:
                pos = wt.POINT(*point)
                user.ClientToScreen(hwnd, byref(pos))
                point = pos.x, pos.y
            if msg in (0xa1, 0x201) and not self.drag and not self.closing:
                target = view.screen.hit(view.area, point)
                if target and user.SetTimer(hwnd, 7, 16, None):
                    self._target = point
                    self.drag = Drag(view.area, target, point, view.screen, view.auto_height, pressed())
                    user.SetCapture(hwnd)
                    cursor(CURSORS[target])
            elif self.drag:
                self._target = point
                if msg in (0xa2, 0x202):
                    self.end_drag(point)
        else:
            return None
        return 0
