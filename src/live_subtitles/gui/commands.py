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


def bind_caption_commands(window: Any, command: Callable[[str], None]) -> None:
    def invoke(_event: Any, action: str) -> str:
        command(action)
        return "break"

    for key, action in (("F9", "pause"), ("F10", "latest"), ("Control-Key-1", "live"),
                        ("Control-Key-2", "reading"), ("Control-Key-3", "study")):
        window.bind(f"<{key}>", lambda event, name=action: invoke(event, name))
