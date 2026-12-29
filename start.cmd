@echo off
setlocal
set "EXE=%~dp0dist\native\ru-zh-subtitles\ru-zh-subtitles.exe"
if exist "%EXE%" goto launch
set "EXE=%~dp0target\release\ru-zh-subtitles.exe"
if not exist "%EXE%" (
    echo Build ru-zh-subtitles.exe with cargo build --release --locked. See README.md. 1>&2
    exit /b 1
)
if not defined RU_ZH_HOME if exist "%LOCALAPPDATA%\Programs\RuZhLiveSubtitles\assets\manifest.json" set "RU_ZH_HOME=%LOCALAPPDATA%\Programs\RuZhLiveSubtitles"
:launch
start "" /D "%~dp0." "%EXE%" %*
exit /b %ERRORLEVEL%
