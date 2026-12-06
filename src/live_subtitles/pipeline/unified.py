"""The installed offline Russian-to-Chinese caption pipeline."""
import time

from ..asr.native_cpu import NativeCpuRecognizer
from ..installed_assets import InstalledAssets, asset_directory
from ..realtime.native_segments import NativeSegmenter
from ..translation.hy_mt import HyTranslator
from .base import PipelinePrepareMetrics, PipelineTranslationError


class UnifiedPipeline:
    def __init__(self, directory=None, *, glossary=None):
        self.directory = directory or asset_directory()
        self.recognizer = NativeCpuRecognizer(self.directory / "asr")
        self._glossary = glossary or self.directory / "terminology.json"
        self.translator: HyTranslator | None = None
        self.prepare_metrics = None

    def prepare(self, on_progress=None):
        if self.prepare_metrics is not None:
            return self.prepare_metrics
        report = InstalledAssets(self.directory).refresh(verify=True)
        if not report.ready:
            missing = ", ".join(e.model_id for e in report.missing_models)
            raise RuntimeError(f"Offline installation is incomplete or damaged: {missing}")
        started = time.perf_counter()
        if on_progress:
            on_progress("speech recognition (ASR)")
        self.recognizer.prepare()
        asr_ready = time.perf_counter()
        if on_progress:
            on_progress("Chinese translation")
        self.translator = HyTranslator(self.directory / "llama" / "llama-server.exe",
                                      self.directory / "mt" / "Hy-MT3-1.8B-Q8_0.gguf",
                                      glossary=self._glossary)
        self.translator.prepare()
        finished = time.perf_counter()
        self.prepare_metrics = PipelinePrepareMetrics(asr_ready-started, finished-asr_ready, finished-started)
        return self.prepare_metrics

    def segmenter(self, **settings):
        return NativeSegmenter(self.recognizer, **settings)

    def translate_text(self, text):
        if self.translator is None:
            raise PipelineTranslationError("Translation model has not been prepared.")
        try:
            translated = self.translator.translate(text)
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            raise PipelineTranslationError(str(exc)) from exc
        return translated, self.translator.last_metrics

    def close(self):
        if self.translator is not None:
            self.translator.close()
        self.prepare_metrics = None
