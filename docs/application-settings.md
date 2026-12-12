# Application settings and diagnostics

The Russian line updates during speech. The Chinese line updates when translation
finishes. Each line scrolls independently when its text exceeds the window width.
Open the subtitles folder to find a bilingual SRT for each session. Its matching
file under `russian/` contains every confirmed Russian cue, including those
whose translation was skipped or failed. **Clear display** keeps both SRT files.

Start, cancel and stop share one control. Select the input name to open the
microphone settings or the pin to keep the overlay above other applications.
The toolbar's More menu contains Clear display and Exit. Closing the companion
window leaves the current session running.

| Page | What you can do |
| --- | --- |
| Recent captions | Search Russian or Chinese, copy selected text or all matching pairs, open the saved files folder. |
| Subtitles | Adjust font sizes, Russian visibility, background and text opacity, text color and automatic or manual outlines. |
| Microphone | Choose or refresh inputs while stopped, change automatic start, check the session and fix input errors. |
| Window & files | Pin or move the window, change the frame and toolbar, check saving status and open the SRT folder. |
| Diagnostics | Check or choose the translation device, check offline models, open setup instructions or logs, save thread diagnostics and find the version. |
| Shortcuts | See keyboard and pointer controls. |

Recent captions uses the current in-memory history, normally the last 20
completed translation pairs. Its timestamps use the start of each audio segment.
Scroll up or select text to keep a passage still. **Jump to latest** resumes
following. **Clear search** returns to the unfiltered list. Leaving the page
removes its search text and selection. Clear display and a new session both
reset the history. The SRT files remain available after either action.

**Move to top** and **Move to bottom** use the nearest monitor's work area.
You can still drag the subtitle area to move the window and drag its edges to
resize it. Double-click to hide or show the toolbar and right-click for settings.

| Shortcut | Action |
| --- | --- |
| F8 | Start, cancel preparation or stop |
| Ctrl+F | Find recent captions |
| Ctrl+, | Open subtitle appearance |
| Ctrl+/ | Open shortcuts |
| Ctrl+H / F11 | Toggle the toolbar / window frame |
| Ctrl+L / Ctrl+Q | Clear the display / quit |
| Ctrl+1 through Ctrl+6 | Select a page in the companion window |
| Esc | Clear the current search or uncommitted number first, then close settings |

These shortcuts work when the application has focus. Ctrl+Space remains a
compatibility shortcut but may be intercepted by an input method.
Reactivating an invisible or toolbar-hidden
window from the taskbar exposes Settings so it can be recovered.

Appearance, window geometry and microphone preference are saved atomically to
`preferences.json` in the application data directory. Explicit command-line
options override saved settings. The app restores the microphone by name.
Missing or duplicate names fall back to System default. The preferences file
excludes session status, captions and errors. Demos do not write preferences.
On first launch the interface uses the Windows display language if supported,
with English as the fallback. A saved language takes priority. Reset this page
preserves the other pages and interface language. Microphone reset is available
only when stopped.
Windows saved on a disconnected monitor are moved into an available work area.

Start reports voice detection (VAD), translation and speech recognition (ASR)
preparation stages with total elapsed time. **Cancel** signals the isolated engine.
An in-progress native model load must return before the next stage is skipped.
The UI shows the waiting time. Models are not kept resident between sessions.

Click **GPU** or **CPU** on the toolbar to inspect the active translation device.
The GPU label requires confirmation of model layers on the selected Vulkan device.
A CPU label includes the reason in Diagnostics. An ellipsis means the previous
service stopped and the next request will reconnect. Speech recognition stays on CPU.

Stop subtitles before changing the mode under **Diagnostics → Translation device**.
Auto prefers a dedicated Vulkan GPU with at least 3 GiB free. Shared graphics are
opt-in and may be slower than CPU. CPU only skips GPU discovery. A valid
`RU_ZH_TRANSLATION_DEVICE` override takes precedence until removed and the app
restarted. [Hardware checks and measurements](acceleration-091.md)

Normal application/worker logs rotate and redact known subtitle text, tokens and
user directory paths. Save thread diagnostics records function/line locations
without frame locals, and requests the same from a running engine. Native fault
files `fault-gui-<pid>.log` / `fault-worker-<pid>.log` retain Python stack locations.
A GUI heartbeat delayed for 15 seconds produces a best-effort stack dump. A
silent microphone does not trigger that watchdog. These fault files can contain source
paths and remain available for diagnosis. They are not complete native minidumps,
and cannot guarantee capture of power loss, hard process termination, or every
native/GIL deadlock. The logger's PID/session IDs correlate engine and UI events.

The output handle stays open until the handler and watchdog are disabled, as
described in Python's [faulthandler documentation](https://docs.python.org/3.11/library/faulthandler.html).
