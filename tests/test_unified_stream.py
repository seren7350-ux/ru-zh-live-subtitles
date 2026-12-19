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


def test_valley_replay_after_a_sentence_does_not_duplicate_its_tail():
    from live_subtitles.vendor.gigaam_timestamps import Word

    class Recognizer:
        resets = 0

        def reset(self):
            self.resets += 1
            self.samples = 0

        def accept(self, audio):
            self.samples += len(audio)
            words = []
            if self.resets == 1:
                if self.samples == 4*10240:
                    words = [Word("Вот", .1, .5), Word("наш", .8, 1.), Word("пример.", 1.2, 1.8),
                             Word("И", 2., 2.2)]
                elif self.samples == 6*10240:
                    words = [Word("его", 2.4, 2.6), Word("решение.", 2.7, 3.),
                             Word("Дальше", 3.72, 3.81)]
            return SimpleNamespace(words=words)

        def finish(self):
            return SimpleNamespace(words=[] if self.resets == 1 else [Word("Дальше", .1, .2)])

    splitter = NativeSegmenter(Recognizer(), max_segment_seconds=4)
    pcm = np.zeros(512, np.float32)
    cues = []
    for i in range(125):
        cues.extend(splitter.process(pcm, .55 if 108 <= i < 115 else .95, i * .032))
    cues.extend(splitter.flush())
    assert [c.russian_text for c in cues] == ["Вот наш пример.", "И его решение.", "Дальше"]
    assert cues[1].forced_split and cues[1].end_sample == cues[2].start_sample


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


def test_continuous_sentences_keep_one_decoder_and_distinct_caption_clocks():
    from live_subtitles.vendor.gigaam_timestamps import Word

    packets = {
        4: [Word("Это", .1, .3), Word("первый", .45, .8), Word("пример.", 1.3, 1.9),
            Word("Теперь", 2., 2.2)],
        8: [Word("мы", 2.3, 2.4), Word("начнём", 2.5, 3.), Word("сначала.", 3.6, 4.), Word("Это", 4.2, 4.5)],
    }

    class Recognizer:
        resets = 0

        def reset(self):
            self.resets += 1
            self.packet = 0

        def accept(self, audio):
            self.packet += 1
            return SimpleNamespace(words=packets.get(self.packet, []))

        def finish(self):
            return SimpleNamespace(words=[Word("повтор.", 4.6, 5.)])

    recognizer = Recognizer()
    previews = []
    segmenter = NativeSegmenter(recognizer, on_preview=previews.append)
    block = np.zeros(512, np.float32)
    events = []
    for i in range(160):
        for cue in segmenter.process(block, .95, 123 + .032*i):
            events.append((i, cue))
    assert [i for i, _ in events] == [79, 159]
    assert not previews
    first, second = (cue for _, cue in events)
    assert (first.next_preview, second.next_preview) == ("Теперь", "Это")
    last, = segmenter.flush()
    assert [c.russian_text for c in (first, second, last)] == [
        "Это первый пример.", "Теперь мы начнём сначала.", "Это повтор."]
    assert first.end_sample == second.start_sample == 30400
    assert second.end_sample == last.start_sample == 64000
    assert first.ended_at == second.started_at == 124.9
    assert second.ended_at == last.started_at == 127.
    assert last.end_sample == 160 * 512
    assert recognizer.resets == 1 and not segmenter.flush()


@pytest.mark.parametrize("ending,following", [
    ("А.", "С."), ("т.е.", "если"), ("3.14", "Другой"), ("лет.", "продолжаем"),
])
def test_no_premature_sentence_at_initial_decimal_or_lowercase_continuation(ending, following):
    from live_subtitles.realtime.native_segments import sentence_boundary
    from live_subtitles.vendor.gigaam_timestamps import Word

    assert not sentence_boundary([Word(w, i, i + .8) for i, w in
                                  enumerate(["Вот", "пример", ending, following])], 0.)


@pytest.mark.parametrize("phrase,count", [
    ("Мы это уже доказали на прошлом занятии, потому что", 7),
    ("Мы это уже доказали на прошлом занятии, которое было", 0),
    ("Если мы сейчас рассмотрим эти шесть движений, то увидим", 0),
    ("Вот как мы сейчас будем действовать: сначала", 6),
    ("Нам нужны только два числа: три", 0),
])
def test_long_clause_needs_a_clear_break(phrase, count):
    from live_subtitles.realtime.native_segments import sentence_boundary
    from live_subtitles.vendor.gigaam_timestamps import Word

    words = [Word(w, i, i + .8) for i, w in enumerate(phrase.split())]
    assert sentence_boundary(words, 0.) == count


def test_boundary_falls_back_to_earlier_safe_word():
    from live_subtitles.realtime.native_segments import sentence_boundary
    from live_subtitles.vendor.gigaam_timestamps import Word

    words = [Word(w, i, i + .8) for i, w in enumerate("Вот наш пример. Вот ещё один. Дальше".split())]
    assert sentence_boundary(words, 0.) == 6
    assert sentence_boundary(words, 0., safe_end=4 * 16000) == 3


@pytest.mark.parametrize("stop", ["flush", "silence"])
def test_last_frame_shared_by_two_words_keeps_real_audio_time_for_both(stop):
    from live_subtitles.vendor.gigaam_timestamps import Word

    packet = [Word("Вот", .1, .5), Word("наш", .7, 1.1), Word("пример.", 1.8, 1.92),
              Word("Ещё", 1.92, 1.92)]
    batches = iter([[], [], packet, []])
    recognizer = SimpleNamespace(reset=lambda: None, accept=lambda _: SimpleNamespace(words=next(batches)),
                                 finish=lambda: SimpleNamespace(words=[]))
    segmenter = NativeSegmenter(recognizer, speech_pad_ms=0, min_silence_ms=64)
    pcm = np.zeros(512, np.float32)
    cues = []
    for i, p in enumerate([.9] * 60 + ([0.] * 3 if stop == "silence" else [])):
        cues.extend(segmenter.process(pcm, p, i*.032))
    cues.extend(segmenter.flush())
    assert " ".join(cue.russian_text for cue in cues) == "Вот наш пример. Ещё"
    assert all(cue.end_sample - cue.start_sample >= 16 for cue in cues)
    assert cues[-1].end_sample == 60 * 512


def test_pause_after_early_confirmation_pretranslates_only_the_remaining_words():
    from live_subtitles.vendor.gigaam_timestamps import Word

    phrases = []
    packets = iter([[], [], [], [Word("Клиент", 0., .6), Word("просто", .7, 1.),
                                Word("ждёт.", 1.1, 1.8), Word("Сервер", 2., 2.4)], []])
    tail = [Word("работает.", 2.5, 3.)]
    recognizer = SimpleNamespace(
        reset=lambda: None, accept=lambda _: SimpleNamespace(words=next(packets)),
        preview_end=lambda _: SimpleNamespace(words=tail), finish=lambda: SimpleNamespace(words=tail))
    segmenter = NativeSegmenter(recognizer, on_pause=phrases.append)
    block = np.zeros(512, np.float32)
    cues = []
    for i, p in enumerate([.95]*95 + [.01]*4):
        cues.extend(segmenter.process(block, p, i*.032))
    assert [c.russian_text for c in cues] == ["Клиент просто ждёт."]
    assert phrases == ["Сервер работает."]
    assert segmenter.flush()[0].russian_text == phrases[0]


def test_short_acknowledgement_after_a_cut_keeps_context_for_the_example():
    from live_subtitles.realtime.native_segments import sentence_boundary
    from live_subtitles.vendor.gigaam_timestamps import Word

    words = [Word(w, 4+i*.6, 4.5+i*.6) for i, w in enumerate(
        "Да, совершенно верно. Теперь делим на два. Дальше".split())]
    assert not sentence_boundary(words[:4], 4.)
    assert sentence_boundary(words, 4.) == 7


def test_stopping_during_filtered_speech_retracts_the_unconfirmed_preview():
    preview = []
    recognizer = SimpleNamespace(
        reset=lambda: None,
        accept=lambda _: SimpleNamespace(words=[SimpleNamespace(text="Ещё")]),
    )
    segmenter = NativeSegmenter(recognizer, on_preview=preview.append, min_segment_ms=1100)
    block = np.zeros(512, np.float32)
    for i in range(29):
        segmenter.process(block, .9, i*.032)
    assert not segmenter.flush()
    assert preview == ["Ещё", ""]
    assert segmenter.start is None and not segmenter.pending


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


@pytest.mark.parametrize("index,final", [(1, "Да."), (1, "Да, но нет."), (2, "Да."), (1, "Да?")])
def test_pause_work_is_reused_only_for_an_exact_confirmation(index, final):
    same = index == 1 and final == "Да."
    started, release = threading.Event(), threading.Event()
    calls, shown = [], []

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, speculative=False):
            calls.append(source)
            if speculative:
                started.set()
                assert release.wait(2)
            return "翻译" + source, SimpleNamespace(translation_seconds=.12)

    worker = SegmentProcessor(Pipeline(), on_result=shown.append)
    worker.start()
    worker.pretranslate("Да.")
    assert started.wait(2)
    assert not worker.results and worker.metrics().enqueued_segments == 0
    if not same:
        worker.pretranslate("")
    worker.enqueue(index, ConfirmedSpeech(0, 16000, 0., 1., False, final, .01))
    release.set()
    worker.finish()
    assert calls == (["Да."] if same else ["Да.", final])
    assert shown == list(worker.results)
    assert worker.metrics().pretranslation_hits == int(same)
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
            assert self.samples + len(tail) == 42 * 512
            return SimpleNamespace(words=[SimpleNamespace(text="Пауза.")])

        def finish(self):
            return SimpleNamespace(words=[SimpleNamespace(text="Пауза внутри.")])

    drafts = []
    recognizer = Recognizer()
    segmenter = NativeSegmenter(recognizer, on_pause=drafts.append)
    block = np.zeros(512, dtype=np.float32)
    for i, probability in enumerate([.9]*40 + [.02]*8 + [.9]*15):
        assert not segmenter.process(block, probability, .032*i)
    assert drafts == ["Пауза.", ""]
    cue, = segmenter.flush()
    assert cue.russian_text == "Пауза внутри."
    assert recognizer.samples == 63 * 512


def test_no_shadow_decode_on_cpu_and_resume_after_gpu_recovery():
    tails = []

    class Recognizer:
        def reset(self):
            pass

        def accept(self, data):
            return SimpleNamespace(words=[])

        def preview_end(self, data):
            tails.append(len(data))
            return SimpleNamespace(words=[])

    segmenter = NativeSegmenter(Recognizer(), on_pause=lambda _: None, can_pretranslate=lambda: active)
    block = np.zeros(512, dtype=np.float32)
    for i, probability in enumerate([.95]*40 + [.01]*6 + [.95]*10 + [.01]*6):
        active = i >= 46
        assert not segmenter.process(block, probability, .032*i)
        assert len(tails) == int(i >= 57)


def test_single_block_pauses_do_not_decode_extra_tails():
    calls = []

    class Recognizer:
        def reset(self):
            pass

        def accept(self, data):
            return SimpleNamespace(words=[])

        def preview_end(self, data):
            calls.append(len(data))
            return SimpleNamespace(words=[])

    segmenter = NativeSegmenter(Recognizer(), on_pause=lambda _: None)
    block = np.zeros(512, dtype=np.float32)
    for i, probability in enumerate([.95]*40 + [.01, .99]*90):
        assert not segmenter.process(block, probability, .032*i)
    assert not calls


def test_failed_pretranslation_does_not_fail_or_suppress_confirmed_translation():
    from live_subtitles.pipeline.base import PipelineTranslationError

    failed = threading.Event()

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, speculative=False):
            if speculative:
                failed.set()
                raise PipelineTranslationError("incomplete response")
            return "是。", SimpleNamespace(translation_seconds=.1)

    worker = SegmentProcessor(Pipeline())
    worker.start()
    worker.pretranslate("Да.")
    assert failed.wait(2)
    worker.enqueue(1, ConfirmedSpeech(0, 16000, 0., 1., False, "Да.", .01))
    worker.finish()
    result, = worker.results
    assert result.succeeded and result.chinese_text == "是。"
    assert worker.metrics().failed_segments == 0


def test_new_pause_and_confirmed_work_supersede_queued_candidates():
    started, resume = threading.Event(), threading.Event()
    calls, shown = [], []

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, speculative=False):
            calls.append(source)
            if speculative:
                started.set()
                assert resume.wait(2)
            return "已经准备好了。", SimpleNamespace(translation_seconds=.1)

    worker = SegmentProcessor(Pipeline(), on_result=shown.append)
    worker.start()
    worker.pretranslate("Готово.")
    assert started.wait(2)
    for _ in range(500):
        worker.pretranslate("Другой.")
        worker.pretranslate("")
    worker.pretranslate("Новый.")
    worker.enqueue(1, ConfirmedSpeech(0, 16000, 0., 1., False, "Готовы.", .01))
    worker.pretranslate("Поздно.")
    assert not shown
    resume.set()
    worker.finish()
    assert calls == ["Готово.", "Готовы."]
    assert shown == list(worker.results) and len(shown) == 1
    assert worker.metrics().pretranslations == 1 and not worker.metrics().pretranslation_hits


@pytest.mark.skipif(os.name != "nt", reason="Windows process containment")
def test_job_kills_server_if_parent_exits_without_cleanup():
    import ctypes
    from ctypes import wintypes
    program = """
import os, subprocess, sys, time
from live_subtitles.windows_job import ChildProcessJob
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
job = ChildProcessJob(int(child._handle))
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
