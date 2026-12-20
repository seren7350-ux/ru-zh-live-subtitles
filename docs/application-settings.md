# Application settings and diagnostics

**Live** is the default for a new profile. **Reading** is the default when
upgrading preferences created by 1.1.1. **Study** always pairs the Russian
source with the corresponding translation. Use the mode name on the toolbar
or open **Caption behaviour** to change the display.

In Live and Study, short translations use one line and longer ones use two.
Very long captions turn pages. Each page uses the current window width, font
and outline. Reading uses a single scrolling line by default. Choose Scroll
to switch to one line. Choose Two lines to switch to pages. A dimmer Russian
preview can lead the translation. Turn on alignment to hold the last pair
until its replacement is ready. You can add a smaller separate preview.

The minimum hold is 1–4 seconds per page (default 1.5). Adaptive pacing
speeds up after the oldest ready translation has waited one and two seconds.
Only Live may automatically skip old screen content, starting at a configurable
2–8 seconds (default 3). After two more seconds of backlog, Live favors the
newest translation. Disabling adaptive pacing also disables automatic skips.
The backlog button shows how long completed translations have waited.
The optional latency readout measures the time from the audio segment's
end to first display. F9 pauses the display, including any scrolling.
Audio capture, translation and writing continue. F9 resumes from the same
position. F10 resumes at the newest completed translation.

Smart segmentation and GPU pretranslation apply when listening next starts.
The remaining caption settings take effect immediately. Only confirmed
translations appear on screen. Turning a page never requests another translation.


Open the subtitles folder to find a bilingual SRT for each session. Its matching
file under `russian/` contains every confirmed Russian cue, including those
whose translation was skipped or failed. **Clear display** keeps both SRT files.
A translation that finishes after you clear its confirmed Russian line still
goes to the bilingual file and stays out of the display and recent captions.
If you edit or replace an active SRT, the app stops writing to that file when
it detects the change. The other file can continue receiving captions.

Start, cancel and stop share one control. Select the input name to open the
microphone settings or the pin to keep the overlay above other applications.
The toolbar's More menu contains Clear display and Exit. At narrow widths it
also holds Recent captions and the pin control. Closing the companion window
leaves the current session running.

| Page | What you can do |
| --- | --- |
| Recent captions | Search Russian or Chinese, copy selected text or all matching pairs, open the saved files folder. |
| Subtitles | Adjust font sizes, Russian visibility, background and text opacity, text color and automatic or manual outlines. |
| Caption behaviour | Choose a mode, layout, preview, alignment, reading pace, latency and backlog indicators, smart segmentation and GPU pretranslation. |
| Microphone | Choose or refresh inputs while stopped, change automatic start, check the session and fix input errors. |
| Window & files | Pin or move the window, change the frame and toolbar, check saving status and open the SRT folder. |
| Diagnostics | Check or choose the translation device, check offline models, open setup instructions or logs, save thread diagnostics and find the version. |
| Shortcuts | See keyboard and pointer controls. |

Recent captions searches all completed pairs in the current session, including
translations skipped on screen. Earlier and Later move between pages of 20
pairs by default. A selection takes precedence over the Copy button's usual
scope of the current page or all search results. Timestamps use the start of
each audio segment.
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
| F9 | Pause or resume the display |
| F10 | Jump to the newest completed translation |
| Ctrl+1 / Ctrl+2 / Ctrl+3 | Live / Reading / Study |
| Ctrl+F | Search the current session |
| Ctrl+, | Open subtitle appearance |
| Ctrl+/ | Open shortcuts |
| Ctrl+H / F11 | Toggle the toolbar / window frame |
| Ctrl+L / Ctrl+Q | Clear the display / quit |
| Ctrl+Tab / Ctrl+Shift+Tab | Next / previous page in the companion window |
| Esc | Clear the current search or uncommitted number first, then close settings |

These shortcuts work when the application has focus. Ctrl+Space remains a
compatibility shortcut but may be intercepted by an input method.
Reactivating an invisible or toolbar-hidden
window from the taskbar exposes Settings so it can be recovered.

Appearance, caption behaviour, geometry and input preferences are saved atomically to
`preferences.json` in the application data directory. Explicit command-line
options override saved settings. The app restores a specific input by name and
host API. Older, name-only settings still work when the name is unique.
If the input is missing or ambiguous, capture waits for the device to return
or for you to choose another input. Select System default to follow changes
to the Windows default automatically. The preferences file
excludes session status, subtitle text and errors. Demos do not write preferences.
On first launch the interface uses the Windows display language if supported,
with English as the fallback. A saved language takes priority. Reset this page
preserves the other pages and interface language. Microphone reset is available
only when stopped.
Windows saved on a disconnected monitor are moved into an available work area.

Start reports voice detection (VAD), translation and speech recognition (ASR)
preparation stages with total elapsed time. **Cancel** signals the isolated engine.
An in-progress native model load must return before the next stage is skipped.
The UI shows the waiting time. Stop, Cancel and Exit allow up to 35 seconds
for the engine to finish. If it still hasn't exited, the app requests forced
termination and tries again after 3 seconds. An unfinished cue may be lost
in that case. Models are not kept resident between sessions.

Click **GPU** or **CPU** on the toolbar to inspect the active translation device.
The GPU label requires confirmation of model layers on the selected Vulkan device.
A CPU label includes the reason in Diagnostics. An ellipsis means the previous
service stopped and a new connection is pending. If the connection breaks
during a confirmed translation, the app can retry that cue once on CPU.
Speech recognition stays on CPU.

The startup check looks for the offline files and their expected sizes. The
engine verifies their contents before starting a session. **Recheck model
assets** runs a full SHA-256 check in the background. You can keep using the
app while it reads the files, even during a session.

Stop subtitles before changing the mode under **Diagnostics → Translation device**.
Auto prefers a dedicated Vulkan GPU with at least 3 GiB free. Shared graphics are
opt-in and may be slower than CPU. CPU only skips GPU discovery. A valid
`RU_ZH_TRANSLATION_DEVICE` override takes precedence until removed and the app
restarted. [Hardware checks and measurements](acceleration-091.md)

Normal application/worker logs rotate and redact known subtitle text, tokens and
user directory paths. If the logs folder is unavailable, subtitles can still run.
**Save thread diagnostics** reports a write failure and retries opening the log
the next time you use it. It records function/line locations
without frame locals, and requests the same from a running engine. Native fault
files `fault-gui-<pid>.log` / `fault-worker-<pid>.log` retain Python stack locations.
A GUI heartbeat delayed for 15 seconds produces a best-effort stack dump. A
silent microphone does not trigger that watchdog. These fault files can contain source
paths and remain available for diagnosis. They are not complete native minidumps,
and cannot guarantee capture of power loss, hard process termination, or every
native/GIL deadlock. The logger's PID/session IDs correlate engine and UI events.

The output handle stays open until the handler and watchdog are disabled, as
described in Python's [faulthandler documentation](https://docs.python.org/3.11/library/faulthandler.html).
