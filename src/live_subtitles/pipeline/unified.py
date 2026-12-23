"""The installed offline Russian-to-Chinese caption pipeline."""
import time

from ..asr.native_cpu import NativeCpuRecognizer
from ..installed_assets import InstalledAssets, InstalledAssetsReport, asset_directory
from ..realtime.native_segments import NativeSegmenter
from ..translation.hy_mt import HyTranslator
from .base import PipelinePrepareMetrics, PipelineTranslationError


class UnifiedPipeline:
    def __init__(self, directory=None, *, glossary=None, translation_mode="auto", on_runtime=None,
                 cpu_prompt_cache=False):
        self.directory = directory or asset_directory()
        self.recognizer = NativeCpuRecognizer(self.directory / "asr")
        self._glossary = glossary
        self.translation_mode = translation_mode
        self.on_runtime = on_runtime
        self._cpu_prompt_cache = cpu_prompt_cache
        self.translator: HyTranslator | None = None
        self.prepare_metrics = None

    def prepare(self, on_progress=None, *, verified_assets: InstalledAssetsReport | None = None):
        if self.prepare_metrics is not None:
            return self.prepare_metrics
        # verify-install has just hashed these same files for its JSON report.
        # A size-only snapshot or a report from another installation cannot qualify.
        report = verified_assets
        if report is None or not report.verified or report.model_root != self.directory.resolve():
            report = InstalledAssets(self.directory).refresh(verify=True)
        if not report.ready:
            missing = ", ".join(e.model_id for e in report.missing_models)
            raise RuntimeError(f"Offline installation is incomplete or damaged: {missing}")
        started = time.perf_counter()
        # Release the GPU upload buffers before allocating the resident FP32 encoder.
        if on_progress:
            on_progress("Chinese translation")
        self.translator = HyTranslator(self.directory / "llama" / "llama-server.exe",
                                      self.directory / "mt" / "Hy-MT3-1.8B-Q8_0.gguf",
                                      glossary=self.directory / "terminology.json",
                                      extensions=self._glossary, mode=self.translation_mode,
                                      cpu_prompt_cache=self._cpu_prompt_cache,
                                      on_runtime=self.on_runtime)
        try:
            self.translator.prepare()
            mt_ready = time.perf_counter()
            if on_progress:
                on_progress("speech recognition (ASR)")
            self.recognizer.prepare()
        except BaseException:
            self.close()
            raise
        finished = time.perf_counter()
        self.prepare_metrics = PipelinePrepareMetrics(finished-mt_ready, mt_ready-started, finished-started)
        return self.prepare_metrics

    def segmenter(self, *, on_pause=None, on_prediction=None, **settings):
        self.recognizer.early_questions = bool(settings.get("smart_segments"))
        if settings.get("smart_segments") and self.translator:
            settings["terms"] = self.translator.glossary_phrases
            # Keep the CPU path available if the active GPU fails mid-lesson.
            settings["on_prefix"] = on_prediction
        if self.translator and self.translator.actual_device != "cpu":
            settings["on_pause"] = on_pause
            settings["on_prediction"] = on_prediction
            settings["can_pretranslate"] = self._can_pretranslate
        return NativeSegmenter(self.recognizer, **settings)

    def _can_pretranslate(self) -> bool:
        return self.translator is not None and self.translator.actual_device != "cpu"

    def poll_runtime(self) -> None:
        if self.translator is not None:
            self.translator.poll_runtime()

    def translate_text(self, text, *, speculative=False, previous="", on_clause=None, continuation=None):
        if self.translator is None:
            raise PipelineTranslationError("Translation model has not been prepared.")
        try:
            context = {"previous": previous} if previous else {}
            if continuation:
                context["continuation"] = continuation
            if on_clause and not speculative:
                context["on_clause"] = on_clause
            translated = self.translator.translate(text, speculative=speculative, **context)
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            raise PipelineTranslationError(str(exc)) from exc
        return translated, self.translator.last_metrics

    def close(self):
        if self.translator is not None:
            self.translator.close()
        self.prepare_metrics = None
