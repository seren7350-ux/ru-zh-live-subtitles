"""A searchable, transient reader for confirmed pairs in this session."""
from __future__ import annotations

import math
import re
from typing import Any

from . import settings_theme as theme
from .commands import current_focus
from .i18n import translate
from .state import SubtitleEntry


def elapsed_label(seconds: float | None) -> str:
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        return ""
    minutes, seconds_part = divmod(int(seconds), 60)
    hours, minutes_part = divmod(minutes, 60)
    prefix = f"{hours}:" if hours else ""
    return f"{prefix}{minutes_part:02d}:{seconds_part:02d}"


class RecentCaptions:
    """Keep the user's reading position while new cues continue on the overlay."""

    def __init__(self, page, ui, state, open_folder):
        self.ui, self.state = ui, state
        self.revision = -1
        self._notice = None
        self._pending = None
        self._follow_job = None
        self._paused = False
        self._query = ""
        self._at_bottom = True
        self._end: int | None = None
        self._match_count = 0
        self.matches: tuple[SubtitleEntry, ...] = ()
        self._search_results: tuple[SubtitleEntry, ...] = ()
        self.reader: Any
        tk, px = ui.tk, ui.px
        self.parent = parent = page.body
        if open_folder:
            self.folder = ui.button(page.header, "Saved subtitles", open_folder, glyph="folder",
                                    kind="quiet", small=True)
            self.folder.pack(side="right")
        controls = tk.Frame(parent, background=theme.SURFACE)
        controls.pack(fill="x", pady=(0, px(14)))
        self.copy = ui.button(controls, "Copy", self.copy_text, glyph="copy", small=True)
        self.copy.pack(side="right", padx=(px(10), 0))
        self.older = ui.button(controls, "Earlier", lambda: self._browse(-1), kind="link", small=True)
        self.newer = ui.button(controls, "Later", lambda: self._browse(1), kind="link", small=True)
        self.query = tk.StringVar(parent)
        self.search = ui.ttk.Entry(controls, textvariable=self.query, font=ui.body, width=8,
                                   style="Search.TEntry", exportselection=False)
        self.search.pack(fill="x", expand=True)
        self.hint = tk.Label(self.search, text=self.tr("Find Russian or Chinese"), padx=0, pady=0,
                             background="#272931", foreground=theme.MUTED, font=ui.small, anchor="w")
        self.magnifier = tk.Label(self.search, image=ui.icon("search", 16, theme.QUIET),
                                   background="#272931", padx=0, pady=0)
        self.hint.bind("<Button-1>", lambda _e: self.focus())
        self.magnifier.bind("<Button-1>", lambda _e: self.focus())
        self.search.bind("<FocusIn>", lambda _e: self._hide_hint())
        self.search.bind("<FocusOut>", lambda _e: self._placeholder())
        self.search.bind("<Escape>", self.escape)
        self.search.bind("<Return>", lambda _e: self.reader.focus_set())
        self._query_trace = self.query.trace_add("write", self._find)
        self.search.bind("<Destroy>", self._dispose)
        status = tk.Frame(parent, background=theme.SURFACE, height=px(32))
        status.pack_propagate(False)
        status.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.info = tk.Label(status, text="", anchor="w", background=theme.SURFACE,
                             foreground=theme.MUTED, font=ui.small, padx=0, pady=0)
        self.follow = ui.button(status, "Jump to latest", self.latest, kind="link", small=True)
        self.info.pack(side="left", fill="x", expand=True)
        well = ui.ttk.Frame(parent, style="Group.TFrame")
        well.pack(fill="both", expand=True)
        self.reader = tk.Text(well, width=1, height=1, wrap="word", relief="flat", borderwidth=0,
                              highlightthickness=1, highlightbackground=theme.CARD,
                              highlightcolor=theme.ACCENT, padx=px(9), pady=px(2), takefocus=True,
                              font=ui.body, insertwidth=0, state="disabled", exportselection=False,
                              background=theme.CARD, foreground=theme.TEXT, selectbackground=theme.SELECTED,
                              selectforeground=theme.TEXT, inactiveselectbackground=theme.SELECTED)
        self.well = well
        self.scroll = ui.ttk.Scrollbar(parent, orient="vertical", style="Live.Vertical.TScrollbar",
                                       command=self.reader.yview)
        self.reader.pack(fill="both", expand=True, padx=px(8), pady=px(8))
        self.reader.configure(yscrollcommand=self._scrollbar)
        self.reader.tag_configure("time", font=ui.font(12, True), foreground=theme.ACCENT,
                                  spacing1=px(14), spacing3=px(4))
        self.reader.tag_configure("zh", font=("Microsoft YaHei UI", -px(18), "bold"),
                                  spacing2=px(3), spacing3=px(3))
        self.reader.tag_configure("ru", font=ui.font(15), foreground="#c1c5d2", spacing3=px(5))
        self.reader.tag_configure("match", background="#785522", foreground="#fff4ce")
        self.empty = tk.Label(well, font=ui.body, foreground=theme.MUTED, compound="top",
                              background=theme.CARD, padx=0, pady=0, wraplength=px(280))
        self.empty.bind("<Button-1>", lambda _e: self.focus())
        self.reader.tag_raise("sel")
        self.reader.bind("<Control-a>", self.select_all)
        self.reader.bind("<Control-c>", self.copy_text)
        self.reader.bind("<Escape>", self.escape)
        self.reader.bind("<Tab>", lambda _e: self._move_focus(True))
        self.reader.bind("<Shift-Tab>", lambda _e: self._move_focus(False))
        self._placeholder()

    def _dispose(self, _event):
        # Tcl owns variable traces independently of the widget. Leaving one
        # behind keeps the reader and its caption history alive after destroy.
        self.query.trace_remove("write", self._query_trace)
        for job in (self._pending, self._notice, self._follow_job):
            if job is not None:
                self.parent.after_cancel(job)

    def _move_focus(self, forward):
        widget = self.reader.tk_focusNext() if forward else self.reader.tk_focusPrev()
        if widget is not None:
            widget.focus_set()
        return "break"

    def tr(self, text):
        return translate(text, self.state.ui_language)

    def _placeholder(self):
        if not self.query.get() and current_focus(self.search) is not self.search:
            self.magnifier.place(x=self.ui.px(9), rely=.5, anchor="w")
            self.hint.place(x=self.ui.px(31), rely=.5, anchor="w", relwidth=1, width=-self.ui.px(40))
        else:
            self._hide_hint()

    def _hide_hint(self):
        self.hint.place_forget()
        self.magnifier.place_forget()

    def _scrollbar(self, first, last):
        self.scroll.set(first, last)
        self._at_bottom = float(last) >= 0.9999
        self._show_follow()
        if float(first) > 0.0001 or float(last) < 0.9999:
            if not self.scroll.winfo_manager():
                self.scroll.pack(side="right", fill="y", before=self.well)
        elif self.scroll.winfo_manager():
            self.scroll.pack_forget()

    def _show_follow(self):
        needed = self._query or self._paused or self._end is not None or (self.matches and not self._at_bottom)
        if needed and not self.follow.winfo_manager():
            self.follow.pack(side="right", before=self.info)
        elif not needed and self.follow.winfo_manager():
            self.follow.pack_forget()

    def focus(self):
        self.search.focus_set()
        self.search.selection_range(0, "end")
        return "break"

    def escape(self, _event):
        if self.query.get():
            self.query.set("")
            return self.focus()
        return None

    def select_all(self, _event):
        if self.matches:
            self.reader.tag_add("sel", "1.0", "end-1c")
        return "break"

    def copy_text(self, event=None):
        if self.reader.tag_ranges("sel"):
            content = self.reader.get("sel.first", "sel.last")
        elif event is None:
            entries = self._search_results if self._query else self.matches
            content = "\n\n".join(f"{e.chinese_text}\n{e.russian_text}" for e in entries)
        else:
            return "break"
        if content.strip():
            try:
                self.reader.clipboard_clear()
                self.reader.clipboard_append(content)
            except self.ui.tk.TclError:
                self.copy.configure(text=self.tr("Copy failed"))
            else:
                self.copy.configure(text=self.tr("Copied"))
            if self._notice:
                self.parent.after_cancel(self._notice)
            self._notice = self.parent.after(1500, self._restore_copy)
        return "break"

    def _restore_copy(self):
        self._notice = None
        self.copy.configure(text=self.tr("Copy"))

    def _find(self, *_args):
        if self._pending:
            self.parent.after_cancel(self._pending)
        self._pending = self.parent.after_idle(self._apply_find)

    def _apply_find(self):
        self._pending = None
        self._end = None
        self._placeholder()
        self.refresh(force=True)

    def _browse(self, direction):
        # An absolute end keeps the same page visible as new cues arrive.
        end = (self._end or self._match_count) + direction * self.state.history_lines
        self._end = end if end > 0 else None
        self.refresh(force=True)

    def latest(self):
        self.query.set("")
        self.reader.tag_remove("sel", "1.0", "end")

    def clear(self):
        """Drop private text when the user leaves the reader."""
        self.query.set("")
        if self._pending:
            self.parent.after_cancel(self._pending)
            self._pending = None
        if self._notice:
            self.parent.after_cancel(self._notice)
            self._restore_copy()
        if self._follow_job:
            self.parent.after_cancel(self._follow_job)
            self._follow_job = None
        self.matches = ()
        self._search_results = ()
        self._end = None
        self._match_count = 0
        self.revision = -1
        self._paused = False
        self._query = ""
        self.reader.configure(state="normal")
        self.reader.delete("1.0", "end")
        self.reader.configure(state="disabled")
        self._placeholder()

    def _line(self, text, tag, pattern):
        if pattern is None:
            self.reader.insert("end", text + "\n", tag)
            return
        last = 0
        for match in pattern.finditer(text):
            self.reader.insert("end", text[last:match.start()], tag)
            self.reader.insert("end", match.group(), (tag, "match"))
            last = match.end()
        self.reader.insert("end", text[last:] + "\n", tag)

    def refresh(self, *, force=False):
        if self.revision == self.state.revision and not force:
            return
        # A clear or new session must invalidate even a paused selection.
        if 0 <= self.revision < self.state.cleared_at:
            self.clear()
        self.revision = self.state.revision
        if not force and self.matches and self.state.session_count and (
            self.reader.tag_ranges("sel") or self.reader.yview()[1] < 0.9999 or self._paused
            or self._end is not None
        ):
            self._paused = True
            self.localize()
            return
        self._paused = False
        self._query = self.query.get().strip()
        pattern = re.compile(re.escape(self._query), re.IGNORECASE) if self._query else None
        if pattern:
            results = tuple(e for e in self.state.session_entries
                            if pattern.search(e.russian_text) or pattern.search(e.chinese_text))
            self._match_count = len(results)
        else:
            results = self.state.session_entries if self._end is not None else self.state.entries
            self._match_count = self.state.session_count
        self._search_results = results if pattern else ()
        if self._end is not None and self._end >= self._match_count:
            self._end = None
        end = self._end or len(results)
        self.matches = results[max(0, end - self.state.history_lines):end]
        self.reader.configure(state="normal")
        self.reader.delete("1.0", "end")
        for entry in self.matches:
            stamp = elapsed_label(entry.start_seconds) or f"#{entry.index:02d}"
            self.reader.insert("end", stamp + "\n", "time")
            self._line(entry.chinese_text, "zh", pattern)
            self._line(entry.russian_text, "ru", pattern)
        self.reader.configure(state="disabled")
        self.reader.yview_moveto(0 if self._query or self._end is not None else 1)
        self.localize()

    def localize(self, *, keep_tail=False):
        # The text document may be selected or scrolled. Localize its chrome
        # without deleting user text, even when switching between writing systems.
        if self.matches:
            self.empty.place_forget()
            if (keep_tail and self._at_bottom and not self._query and not self._paused
                    and self._follow_job is None):
                self._follow_job = self.parent.after_idle(self._follow_after_layout)
        else:
            empty = "No matches" if self._query else "Completed translations will appear here."
            self.empty.configure(text="\n" + self.tr(empty),
                                 image=self.ui.icon("search" if self._query else "history", 35, theme.QUIET))
            self.empty.place(relx=.5, rely=.5, anchor="center")
        self.follow.configure(text=self.tr("Clear search" if self._query else "Jump to latest"))
        end = self._end or self._match_count
        for button, text, enabled in ((self.newer, "Later", self._end is not None),
                                      (self.older, "Earlier", end > self.state.history_lines)):
            button.configure(text=self.tr(text), state="normal" if enabled else "disabled")
            if self._match_count > self.state.history_lines:
                if not button.winfo_manager():
                    button.pack(side="right", before=self.search, padx=(self.ui.px(3), 0))
            else:
                button.pack_forget()
        self._show_follow()
        self.copy.configure(state="normal" if self.matches else "disabled")
        if self._paused:
            self.info.configure(text=self.tr("New captions available"), foreground=theme.ACCENT)
            return
        count = len(self.matches)
        if self._match_count > self.state.history_lines:
            label = f"{end - count + 1}–{end} / {self._match_count}"
            if self._query:
                label = self.tr("Matches") + "  " + label
        elif self._query:
            label = f"{self.tr('Matches')}  {count} / {self.state.session_count}"
        else:
            label = self.tr("{count} captions · {limit} per page").format(
                count=count, limit=self.state.history_lines)
        self.info.configure(text=label, foreground=theme.MUTED)

    def _follow_after_layout(self):
        self._follow_job = None
        if self.matches and not (self._query or self._paused or self.reader.tag_ranges("sel")):
            self.reader.yview_moveto(1)
