@echo off
setlocal
set "PYTHONPATH=%~dp0src"
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
set "HF_HUB_DISABLE_TELEMETRY=1"
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo The project Python environment is missing. See docs\classroom-core-upgrade.md.
    pause
    exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" -m live_subtitles live-overlay --offline --asr-backend gigaam-v3-e2e-rnnt-int8 --asr-model "%~dp0output\core-models\gigaam-v3-e2e-rnnt-int8" --translation-engine nllb-ct2 --translation-device cpu --translation-model "%~dp0output\core-models\nllb-ct2-int8" --num-beams 3 --glossary "%~dp0benchmarks\mathematics_glossary.json" %*
