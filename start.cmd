@echo off
setlocal
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo Missing .venv\Scripts\pythonw.exe. See docs\development.md for setup. 1>&2
    exit /b 1
)
start "" /D "%~dp0" "%~dp0.venv\Scripts\pythonw.exe" -B -m live_subtitles %*
exit /b %ERRORLEVEL%
