"""Keyboard bindings and focus queries shared by the Tk windows."""
from typing import Any, Callable


def current_focus(window: Any) -> Any | None:
    """A ttk popdown lives only in Tcl and has no Python widget mapping."""
    from tkinter import TclError

    try:
        return window.focus_get() if hasattr(window, "focus_get") else None
    except (KeyError, TclError):
        return None


def bind_start_stop(window: Any, command: Callable[[], None]) -> None:
    def invoke(_event: Any) -> str:
        command()
        return "break"

    for sequence in ("<F8>", "<Control-space>"):
        window.bind(sequence, invoke)
