"""The Diagnostics page renders session facts. It never starts a device or a model."""
from __future__ import annotations

from concurrent.futures import Future
from typing import Any

from .. import __version__
from ..diagnostic_export import ExportLogs, ExportResult
from ..diagnostic_logging import diagnostic_logger
from ..installed_assets import InstalledAssetsReport, display_path
from . import settings_theme as theme
from .runtime_view import TranslationPanel
from .settings_form import SettingsForm
from .state import SubtitleViewState


def model_status(report: InstalledAssetsReport, state: SubtitleViewState) -> str:
    if state.checking_assets:
        return "Verifying model files…"
    if not report.ready:
        return "Model files need attention before starting."
    if report.verified or state.listening:
        return "Models ready for offline use."
    return "Offline model files found."


class DiagnosticsPage:
    def __init__(self, form: SettingsForm, page, state: SubtitleViewState, *,
                 models, recheck, clear, exit_app, export_logs: ExportLogs | None):
        self.form, self.page, self.state = form, page, state
        self.ui = ui = form.ui
        self._export_logs = export_logs
        self._export: Future[ExportResult] | None = None
        self._notice_timer = None
        self.model_status: Any | None = None
        self.model_recheck_button: Any | None = None

        parent = page.body
        self.error = form.label(parent, "", base=theme.SURFACE, tone=theme.ERROR, font=ui.small, pack=False)
        self.content = ui.tk.Frame(parent, background=theme.SURFACE)
        self.content.pack(fill="x")
        self.translation = TranslationPanel(form, self.content, state) if models else None
        self.assets = form.section(self.content, "Model assets" if models else "Session", first=not models)
        if models:
            self.model_status = form.label(self.assets, "", pady=(7, 3))
            self.model_recheck_button = form.button(form.row(self.assets), "Recheck model assets",
                                                    recheck, glyph="refresh")
            form.divider(self.assets)
            form.button(form.row(self.assets, pad=4), "Open model folder", models.open_folder,
                        kind="link", glyph="folder")
            form.button(form.row(self.assets, pad=3), "Open model setup instructions",
                        models.open_instructions, kind="link")
        else:
            form.label(self.assets, "Demo mode · no microphone or models required.", pady=(8, 8))
        if export_logs:
            support = form.section(self.content, "Troubleshooting")
            self.export_button = form.button(form.row(support, pad=4), "Export today’s logs (ZIP)",
                                             self.export, glyph="download")
        self.notice = form.label(self.content, "", base=theme.SURFACE, tone=theme.GREEN,
                                 font=ui.small, pack=False)
        self.notice.bind("<Destroy>", self._dispose)
        self.about = form.label(self.content, f"Russian–Chinese Live Subtitles  {__version__}",
                                base=theme.SURFACE, tone=theme.MUTED, font=ui.small, pady=(18, 9))
        # Keep recovery actions accessible even with a fully transparent overlay.
        row = ui.tk.Frame(self.content, background=theme.SURFACE)
        row.pack(fill="x")
        for text, action in (("Clear display", clear), ("Exit application", exit_app)):
            ui.button(row, text, action, kind="quiet", small=True).pack(side="left")

    def sync(self, report: InstalledAssetsReport | None, running: bool) -> None:
        state, tr = self.state, self.ui.tr
        if self.translation:
            self.translation.sync(running)
        if report and self.model_status is not None and self.model_recheck_button is not None:
            self.model_recheck_button.configure(state="disabled" if state.checking_assets else "normal")
            status = tr(model_status(report, state))
            tone = theme.MUTED
            if not state.checking_assets and not report.ready:
                missing = ", ".join(item.model_id for item in report.missing_models)
                status = f"{tr('Model setup required')} · {missing}\n{display_path(report.model_root)}"
                tone = theme.ERROR
            elif not state.checking_assets and (report.verified or state.listening):
                tone = theme.GREEN
            self.model_status.configure(text=status, foreground=tone)
        error = state.latest_error or state.srt_error
        if error.startswith("Model setup required:"):
            error = "Reinstall the missing files and check again."
        self.error.configure(text=tr(error))
        self.form.display(self.error, bool(error), fill="x", pady=(0, self.ui.px(10)), before=self.content)

    def reveal(self) -> None:
        if self.page.canvas is not None:
            self.page.canvas.yview_moveto(0)

    def export(self) -> None:
        if self._export is not None or not self._export_logs:
            return
        if self._notice_timer is not None:
            self.notice.after_cancel(self._notice_timer)
        self.notice.pack_forget()
        self.export_button.configure(text=self.ui.tr("Exporting…"), state="disabled")
        try:
            self._export = self._export_logs()
        except Exception:
            self._failed()
            return
        self._poll_export()

    def _poll_export(self) -> None:
        if self._export is None:
            return
        if not self._export.done():
            self._notice_timer = self.notice.after(80, self._poll_export)
            return
        try:
            result = self._export.result()
        except Exception:
            self._failed()
            return
        if result.incomplete:
            self._finish("ZIP saved to Downloads. Some diagnostics were unavailable.", theme.AMBER)
        elif not result.subtitles:
            self._finish("ZIP saved to Downloads. No subtitles found for today.", theme.AMBER)
        else:
            self._finish("Today’s logs and subtitles saved to Downloads.", theme.GREEN)

    def _failed(self) -> None:
        diagnostic_logger().exception("Could not export diagnostics ZIP")
        self._finish("Could not export logs. Check disk space and folder permissions.", theme.ERROR)

    def _finish(self, text: str, color: str) -> None:
        self._export = None
        self.export_button.configure(text=self.ui.tr("Export today’s logs (ZIP)"), state="normal")
        self.notice.configure(text=self.ui.tr(text), foreground=color)
        self.notice.pack(fill="x", pady=(self.ui.px(10), 0), before=self.about)
        self._notice_timer = self.notice.after(5000, self._hide_notice)

    def _hide_notice(self) -> None:
        self._notice_timer = None
        if self.notice.winfo_exists():
            self.notice.pack_forget()

    def _dispose(self, _event) -> None:
        if self._notice_timer is not None:
            self.notice.after_cancel(self._notice_timer)
            self._notice_timer = None
