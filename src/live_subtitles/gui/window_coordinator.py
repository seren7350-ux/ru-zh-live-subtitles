"""Coordinate native owner changes across the main, caption and settings windows.

Rendering never changes native ownership or taskbar registration. Those changes
belong to explicit activation, mapping, pinning and decoration transitions.
"""
from typing import Any, Callable

from ..diagnostic_logging import diagnostic_logger
from .state import SubtitleViewState


class WindowCoordinator:
    def __init__(self, root: Any, state: SubtitleViewState, *, taskbar: Any,
                 caption: Callable[[], Any], settings: Callable[[], Any],
                 closing: Callable[[], bool]) -> None:
        self.root = root
        self.state = state
        self.taskbar = taskbar
        self.caption = caption
        self.settings = settings
        self.closing = closing
        self.transition_pending = False

    def sync_caption(self) -> None:
        if self.transition_pending:
            return
        sync = getattr(self.caption(), "sync_window", None)
        if callable(sync):
            sync()

    def sync_taskbar(self) -> None:
        if self.taskbar is not None and not self.closing():
            try:
                self.taskbar.ensure_button(self.root)
            except OSError:
                diagnostic_logger().exception("Could not register the subtitle taskbar window")

    def show_initial_borderless(self) -> None:
        if not self.closing():
            # Tk's stack command creates the wrapper even while withdrawn.
            self.root.lift()
            self.sync_taskbar()
            self.root.state("normal")

    def reveal(self) -> None:
        if self.closing():
            return
        if self.root.state() in {"withdrawn", "iconic"}:
            self.root.deiconify()
        if self.taskbar is None:
            self.root.lift()
        else:
            self.sync_taskbar()
            try:
                self.taskbar.activate(self.root)
            except OSError:
                diagnostic_logger().exception("Could not activate the subtitle taskbar window")
        self.sync_caption()
        # Native restoration may finish mapping the owner after this call.
        self.root.after_idle(self.sync_caption)

    def activate_from_pointer(self) -> None:
        """Bring the subtitle pair forward after an explicit text-layer click.

        The caption's NOACTIVATE style prevents passive rendering from stealing
        focus. A deliberate click is different; route it to the real window.
        Do not open settings or change alpha while starting a drag.
        """
        if self.closing() or self.transition_pending:
            return
        if self.taskbar is not None:
            try:
                self.taskbar.activate(self.root)
            except OSError:
                diagnostic_logger().exception("Could not activate clicked subtitles")
        else:
            self.root.lift()
        self.sync_caption()

    def apply_topmost(self) -> None:
        self.root.attributes("-topmost", bool(self.state.topmost))
        self.sync_caption()
        panel = self.settings()
        if panel is not None:
            panel.window.attributes("-topmost", bool(self.state.topmost))

    def begin_decoration_change(self, finished: Callable[[], None]) -> None:
        if self.closing() or self.transition_pending:
            return
        self.transition_pending = True
        try:
            self._prepare_decoration_change(finished)
        except Exception:
            self._recover_decoration_change()
            raise

    def _prepare_decoration_change(self, finished: Callable[[], None]) -> None:
        prepare = getattr(self.caption(), "prepare_window_change", None)
        if callable(prepare):
            prepare()
        remap = self.taskbar is not None and self.root.state() in {"normal", "zoomed"}
        preceding = None
        was_active = False
        if remap:
            try:
                preceding = self.taskbar.preceding_window(self.root)
                was_active = self.taskbar.is_active(self.root)
            except OSError:
                diagnostic_logger().exception("Could not read subtitle window order")
            # Tk replaces the HWND. Set its taskbar styles before Explorer
            # sees the new wrapper for the first time.
            self.root.withdraw()
        self.root.overrideredirect(bool(self.state.borderless))
        self.root.after_idle(lambda: self._finish_decoration_change(finished, remap, preceding, was_active))

    def _finish_decoration_change(
        self, finished: Callable[[], None], remap: bool, preceding: int | None, was_active: bool
    ) -> None:
        try:
            if self.closing():
                return
            self._restore_owner(remap, preceding, was_active)
        except Exception:
            self._recover_decoration_change()
            raise
        finally:
            self.transition_pending = False
        self.sync_caption()
        panel = self.settings()
        if self.taskbar is None and panel is not None and panel.is_visible():
            panel.window.lift()
        finished()

    def _recover_decoration_change(self) -> None:
        self.transition_pending = False
        if self.closing():
            return
        try:
            if self.taskbar is not None and self.root.state() == "withdrawn":
                self.root.state("normal")
            self.sync_caption()
        except Exception:
            diagnostic_logger().exception("Could not restore subtitle windows after a frame change")

    def _restore_owner(self, remap: bool, preceding: int | None, was_active: bool) -> None:
        self.root.attributes("-topmost", bool(self.state.topmost))
        self.root.attributes("-alpha", float(self.state.opacity))
        # Repeating resizable() here would replace the Windows shell wrapper.
        self.sync_taskbar()
        if remap:
            # wm deiconify raises and activates a Windows Tk toplevel.
            if was_active:
                self.root.deiconify()
            else:
                self.root.state("normal")
            try:
                self.taskbar.restore_order(self.root, preceding)
            except OSError:
                diagnostic_logger().exception("Could not restore subtitle window order")
