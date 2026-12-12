import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from live_subtitles.realtime.confirmed_speech import ConfirmedSpeech
from live_subtitles.realtime.native_segments import NativeSegmenter
from live_subtitles.realtime.segment_processor import SegmentProcessor
from live_subtitles.realtime.upstream_segments import UpstreamSegmenter


def test_forced_cut_uses_recent_confidence_valley_and_keeps_the_entire_tail():
    splitter = UpstreamSegmenter(max_segment_seconds=4, pre_roll_ms=0, min_segment_ms=32)
    pcm = np.ones(512, dtype=np.float32)
    released = []
    for i in range(125):
        # The deeper old valley should not delay the confirmed text.
        confidence = .15 if 52 <= i < 61 else .55 if 108 <= i < 115 else .95
        released.extend(splitter.process(pcm, confidence, i * .032))
    first, = released
    tail, = splitter.flush()
    assert first.forced_split and 108 * 512 <= first.end_sample <= 115 * 512
    assert first.start_sample == 0 and tail.start_sample == first.end_sample
    assert tail.end_sample == 125 * 512
    assert len(first.samples) + len(tail.samples) == tail.end_sample


def test_native_words_are_committed_once_including_spoken_repetitions():
    class Recognizer:
        def reset(self):
            self.samples = 0

        def accept(self, audio):
            self.samples += len(audio)
            return SimpleNamespace(words=[])

        def finish(self):
            return SimpleNamespace(words=[SimpleNamespace(text="Да", start=.04, end=.08),
                                          SimpleNamespace(text="да", start=.10, end=.16)])

    recognizer = Recognizer()
    segments = NativeSegmenter(recognizer, min_segment_ms=32, min_silence_ms=64)
    pcm = np.zeros(512, dtype=np.float32)
    released = []
    for index, probability in enumerate([.9]*21 + [.01]*3):
        released.extend(segments.process(pcm, probability, index*.032))
    assert len(released) == 1 and released[0].russian_text == "Да да"
    assert recognizer.samples == 24*512
    assert segments.flush() == ()
    assert not hasattr(released[0], "samples")


def test_stalled_translation_preserves_every_source_and_skips_only_the_oldest_waiting_cue():
    entered, resume = threading.Event(), threading.Event()

    class Translator:
        def translate_text(self, source):
            entered.set()
            assert resume.wait(2)
            return source, SimpleNamespace(translation_seconds=.01)

    confirmed, skipped, translated = [], [], []
    worker = SegmentProcessor(
        Translator(), queue_size=1, skip_on_backlog=True, retain_results=False,
        on_confirmed=lambda index, segment: confirmed.append((index, segment.russian_text)),
        on_skipped=skipped.append, on_result=lambda result: translated.append(result.index),
    )
    worker.start()
    speech = ConfirmedSpeech(0, 512, 0., .032, False, "тест", .01)
    worker.enqueue(1, speech)
    assert entered.wait(2)
    worker.enqueue(2, speech)
    worker.enqueue(3, speech)
    assert confirmed == [(i, "тест") for i in (1, 2, 3)]
    assert skipped == [2] and not translated
    resume.set()
    worker.finish()
    metrics = worker.metrics()
    assert translated == [1, 3] and worker.results == ()
    assert (metrics.successful_segments, metrics.skipped_segments, metrics.queue_final_depth) == (2, 1, 0)


def test_preview_uses_last_sentence_and_archive_preserves_spoken_repetitions():
    from live_subtitles.vendor.gigaam_timestamps import TranscriptionResult, Word

    class Recognizer:
        def reset(self):
            self.packets = iter([["Да", "да."], ["Следующий"], ["пример."]])

        def accept(self, audio):
            return TranscriptionResult("", [Word(text, 0, .1) for text in next(self.packets)])

        def finish(self):
            return TranscriptionResult("", [])

    preview = []
    segmenter = NativeSegmenter(Recognizer(), on_preview=preview.append, min_segment_ms=32)
    block = np.zeros(512, dtype=np.float32)
    for i in range(60):
        assert not segmenter.process(block, .95, .032 * i)
    assert preview == ["Да да.", "Следующий", "Следующий пример."]
    cue, = segmenter.flush()
    assert cue.russian_text == "Да да. Следующий пример."
    assert cue.end_sample == len(block) * 60


@pytest.mark.parametrize("same,visible", [(False, True), (True, True), (True, False)])
def test_pause_work_is_reused_only_for_an_exact_confirmation(same, visible):
    started, release = threading.Event(), threading.Event()
    calls, shown = [], []

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, on_prefix=None):
            calls.append(source)
            if on_prefix:
                on_prefix("这是一个预览")
                started.set()
                assert release.wait(2)
            return "翻译" + source, SimpleNamespace(translation_seconds=.12)

    worker = SegmentProcessor(Pipeline(), on_draft=lambda i, text: shown.append((i, text)))
    worker.start()
    worker.preview("Да.", visible=visible)
    assert started.wait(2)
    assert not worker.results and worker.metrics().enqueued_segments == 0
    if not same:
        worker.preview("")
    final = "Да." if same else "Да, но нет."
    worker.enqueue(1, ConfirmedSpeech(0, 16000, 0., 1., False, final, .01))
    release.set()
    worker.finish()
    assert calls == (["Да."] if same else ["Да.", final])
    expected = [(1, "这是一个预览")] if visible else []
    if not same:
        expected.append((1, ""))
    assert shown == expected
    result, = worker.results
    assert result.chinese_text == "翻译" + final
    assert worker.metrics().successful_segments == 1


def test_pause_does_not_advance_or_split_live_asr():
    class Recognizer:
        def reset(self):
            self.samples = 0

        def accept(self, data):
            self.samples += len(data)
            return SimpleNamespace(words=[])

        def preview_end(self, tail):
            assert self.samples + len(tail) == 41 * 512
            return SimpleNamespace(words=[SimpleNamespace(text="Пауза.")])

        def finish(self):
            return SimpleNamespace(words=[SimpleNamespace(text="Пауза внутри.")])

    drafts = []
    recognizer = Recognizer()
    segmenter = NativeSegmenter(recognizer, on_pause=lambda text, visible=True: drafts.append((text, visible)))
    block = np.zeros(512, dtype=np.float32)
    for i, probability in enumerate([.9]*40 + [.02]*8 + [.9]*15):
        assert not segmenter.process(block, probability, .032*i)
    assert drafts == [("Пауза.", False), ("Пауза.", True), ("", True)]
    cue, = segmenter.flush()
    assert cue.russian_text == "Пауза внутри."
    assert recognizer.samples == 63 * 512


def test_failed_preview_does_not_fail_or_suppress_confirmed_translation():
    from live_subtitles.pipeline.base import PipelineTranslationError

    failed = threading.Event()

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, on_prefix=None):
            if on_prefix:
                failed.set()
                raise PipelineTranslationError("partial stream")
            return "是。", SimpleNamespace(translation_seconds=.1)

    worker = SegmentProcessor(Pipeline(), on_draft=lambda *_: None)
    worker.start()
    worker.preview("Да.")
    assert failed.wait(2)
    worker.enqueue(1, ConfirmedSpeech(0, 16000, 0., 1., False, "Да.", .01))
    worker.finish()
    result, = worker.results
    assert result.succeeded and result.chinese_text == "是。"
    assert worker.metrics().failed_segments == 0


def test_hidden_translation_is_revealed_only_after_sustained_silence():
    prefix, resume = threading.Event(), threading.Event()
    shown, calls = [], []

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, on_prefix=None):
            calls.append(source)
            if on_prefix:
                on_prefix("已经准备好了")
                prefix.set()
                assert resume.wait(2)
            return "已经准备好了。", SimpleNamespace(translation_seconds=.1)

    worker = SegmentProcessor(Pipeline(), on_draft=lambda i, text: shown.append(text))
    worker.start()
    worker.preview("Готово.", visible=False)
    assert prefix.wait(2) and not shown
    worker.preview("Готово.")
    assert shown == ["已经准备好了"]
    worker.enqueue(1, ConfirmedSpeech(0, 16000, 0., 1., False, "Готовы.", .01))
    resume.set()
    worker.finish()
    assert calls == ["Готово.", "Готовы."]
    assert shown == ["已经准备好了", ""]


@pytest.mark.skipif(os.name != "nt", reason="Windows process containment")
def test_job_kills_server_if_parent_exits_without_cleanup():
    import ctypes
    from ctypes import wintypes
    program = """
import os, subprocess, sys, time
from live_subtitles.translation.windows_job import ChildProcessJob
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
job = ChildProcessJob(child)
print(child.pid, flush=True)
os._exit(0)
"""
    pid = int(subprocess.check_output([sys.executable, "-c", program], timeout=5))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x100000, False, pid)
    if handle:
        try:
            assert kernel.WaitForSingleObject(wintypes.HANDLE(handle), 2000) == 0
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
