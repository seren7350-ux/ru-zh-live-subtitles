# Rust desktop controls

Open **Theme** just above the language selector. Choose **Light** or **Dark**, then select one of seven accent colors or use the palette button for a custom RGB color. The controls change immediately. Your caption text, outline and background stay the same. The main application remembers your choice. Demos and WAV replays leave saved preferences untouched.

In the theme menu, use Tab to move between groups and the left and right arrows to change a selection. Esc closes the menu. Click the thumb of a slider or use Tab to focus it. The arrow keys move one step, Shift with an arrow moves five steps, and Home and End jump to the limits.

Use **Caption style → Reset** to restore caption styling, size and position on the same display as the main window. The main window can be minimized without affecting the overlay or audio. Closing it exits the application.

**Microphone** selects the input. **Speech & translation** manages translation devices, smart segmentation and pretranslation. **Files & diagnostics** opens the SRT folders, checks models and exports today's logs and subtitles to Downloads. Ctrl+H toggles the window even without speech, Ctrl+L clears the text and keeps the window, F8 starts or stops a session and Ctrl+Q exits.

## Python 1.4.3 settings and diagnostics

Open the application before starting a slide show. A fresh profile starts
listening automatically, keeps the overlay on top and shows Chinese only.
A short translation occupies one line. Longer text wraps and changes pages
automatically. Turn off **Allow two Chinese lines** to use single-line pages.
The **Show Russian** button adds one line above the translation. Before the
first translation this can show a dimmed preview. Once a translation is on
screen, the Russian line stays with it until the next pair is ready.

![Subtitle controls in Russian, rendered in a Windows test window](design/classroom-130/appearance-ru.png)

A page stays visible for at least 1.5 seconds during uninterrupted playback.
Waiting translations shorten the extra time for longer pages. Ordinary
bursts are shown in order. Severe, sustained backlogs can displace older
translations that have yet to appear. The final page stays on screen through
silence and after stopping. **Clear display** clears the current and waiting
captions. Both archives are independent of this action.

Open the subtitles folder to find a bilingual SRT for each session. Its matching
file under `russian/` contains every confirmed Russian cue, including those
whose translation was skipped or failed. **Clear display** keeps both SRT files.
A translation that finishes after you clear its confirmed Russian line still
goes to the bilingual file and stays off the screen.
If you edit or replace an active SRT, the app stops writing to that file when
it detects the change. The other file can continue receiving captions.

Start, cancel and stop share one control. Select the input name to open the
microphone settings or the pin to keep the overlay above other applications.
The toolbar's More menu contains Clear display and Exit. At narrow widths it
also holds the Russian toggle and pin control. Closing the companion window
leaves the current session running.

| Page | What you can do |
| --- | --- |
| Subtitles | Choose one or two Chinese lines, font sizes, Russian visibility, background and text opacity, text color and automatic or manual outlines. |
| Microphone | Choose or refresh inputs while stopped, change automatic start, smart segmentation and GPU pretranslation, check the session and fix input errors. |
| Window & files | Pin or move the window, change the frame and toolbar, check saving status and open the SRT folder. |
| Diagnostics | Check or choose the translation device, check offline models, open setup instructions, export logs and subtitles, and find the version. |
| Shortcuts | See keyboard and pointer controls. |

Smart segmentation and GPU pretranslation take effect the next time you
start listening. Changing the layout or appearance does not restart the
session. Confirmed Russian text stays unchanged in the Russian SRT, even
when a spoken abbreviation is recognized by the translation glossary.

**Move to top** and **Move to bottom** use the nearest monitor's work area.
You can still drag the subtitle area to move the window and drag its edges to
resize it. Double-click to hide or show the toolbar and right-click for settings.

| Shortcut | Action |
| --- | --- |
| F8 | Start, cancel preparation or stop |
| Ctrl+, | Open subtitle appearance |
| Ctrl+/ | Open shortcuts |
| Ctrl+H / F11 | Toggle the toolbar / window frame |
| Ctrl+L / Ctrl+Q | Clear the display / quit |
| Ctrl+Tab / Ctrl+Shift+Tab | Next / previous page in the companion window |
| Esc | Revert an uncommitted number or close settings |

These shortcuts work when the application has focus. Ctrl+Space remains a
compatibility shortcut but may be intercepted by an input method.
Reactivating an invisible or toolbar-hidden
window from the taskbar exposes Settings so it can be recovered.

Appearance, layout, geometry and input preferences are saved atomically to
`preferences.json` in the application data directory. Explicit command-line
options override saved settings. The app restores a specific input by name and
host API. Older, name-only settings still work when the name is unique.
On upgrade the app keeps valid language, microphone, window, appearance,
layout and engine choices. Retired options are ignored. A saved single-line
layout now uses static pages. The next save only writes supported fields.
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
Choose **Diagnostics → Export today’s logs (ZIP)** to create one ZIP in
Downloads. Explorer selects the file when it is ready. Each recording started
today on the computer's local clock has a numbered folder with its start time,
available logs, bilingual SRT and corresponding Russian original. You can
export while recording, after stopping or after restarting the app.
The archive includes only the available log records for today. Shared diagnostics
and records that cannot be matched reliably go in `general/`. The file
`summary.json` lists recordings, app version, and the current runtime snapshot.

Export records thread locations and requests the same from a running engine. Native fault
files `fault-gui-<pid>.log` / `fault-worker-<pid>.log` retain Python stack locations.
A GUI heartbeat delayed for 15 seconds produces a best-effort stack dump. A
silent microphone does not trigger that watchdog. These fault files can contain source
paths and remain available for diagnosis. They are not complete native minidumps,
and cannot guarantee capture of power loss, hard process termination, or every
native/GIL deadlock. The logger's PID/session IDs correlate engine and UI events.

The output handle stays open until the handler and watchdog are disabled, as
described in Python's [faulthandler documentation](https://docs.python.org/3.11/library/faulthandler.html).
