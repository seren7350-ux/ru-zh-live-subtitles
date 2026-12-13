from live_subtitles.gui.events import (
    ListeningEvent, ModelsReadyEvent, PreparingEvent, StoppedEvent, SubtitleEvent, TranslationRuntimeEvent,
)
from live_subtitles.translation.devices import Reason, TranslationRuntime
from live_subtitles.gui.session_progress import SessionProgress
from live_subtitles.gui.session_view import apply_session_event
from live_subtitles.gui.state import SubtitleViewState


def test_early_confirmation_does_not_rewind_the_visible_russian_sentence():
    from live_subtitles.gui.events import RussianConfirmed

    state = SubtitleViewState()
    state.preview = "Уже"
    event = RussianConfirmed(1, "Старая фраза.", 0., 3., 4., "Уже началась")
    assert apply_session_event(state, SessionProgress(0), event, running=True,
                               closing=False, fatal_message="")
    assert state.russian_line == "Уже началась"
    assert state.visible_ids == (2, 0)
    assert not state.entries


def test_cancel_ignores_late_listening_until_worker_exits():
    state = SubtitleViewState()
    progress = SessionProgress(0)
    state.begin_session()
    progress.request_stop(state, 1)
    for event in (ListeningEvent("microphone", 2), StoppedEvent("cancelled", 3)):
        apply_session_event(state, progress, event, running=True,
                            closing=False, fatal_message="")
        assert state.stopping
        assert not state.listening
    apply_session_event(state, progress, StoppedEvent("cancelled", 4),
                        running=False, closing=False, fatal_message="")
    assert state.status == "Stopped"


def test_fatal_tail_caption_is_saved_once_without_erasing_failure():
    state = SubtitleViewState()
    progress = SessionProgress(0)
    event = SubtitleEvent(1, "Привет", "你好", 1, None, None, 1)
    for expected in (True, False):
        assert apply_session_event(state, progress, event, running=False,
                                   closing=True, fatal_message="worker died") is expected
        assert state.status == "Fatal error"
        assert state.latest_error == "worker died"
    state.reading.advance(1)
    assert state.visible_entries[0].chinese_text == "你好"


def test_backend_lifecycle_and_late_messages_during_cancel():
    state = SubtitleViewState()
    progress = SessionProgress(0)
    state.begin_session()

    def consume(event):
        apply_session_event(state, progress, event, running=True, closing=False, fatal_message="")

    gpu = TranslationRuntime("Vulkan2", "Example", 33, 33)
    consume(PreparingEvent("Preparing speech recognition (ASR)", 1))
    consume(TranslationRuntimeEvent(gpu, 2))
    consume(ModelsReadyEvent(0, 1, 2, 3, "Vulkan2", 3))
    progress.refresh(state, 4)
    assert state.status.startswith("Models ready") and state.preparing
    consume(ListeningEvent("microphone", 5))
    state.clear()
    assert state.translation_runtime == gpu
    cpu = TranslationRuntime("cpu", reason=Reason.DISCONNECTED)
    consume(TranslationRuntimeEvent(cpu, 6))
    assert state.translation_runtime == cpu and state.listening
    progress.request_stop(state, 7)
    consume(TranslationRuntimeEvent(gpu, 8))
    assert state.translation_runtime is None and state.stopping
    state.begin_session()
    assert state.translation_runtime is None


def test_requested_device_without_verified_runtime_is_not_published():
    state = SubtitleViewState()
    state.begin_session()
    apply_session_event(state, SessionProgress(0), ModelsReadyEvent(0, 0, 0, 0, "Vulkan0", 1),
                        running=True, closing=False, fatal_message="")
    assert state.translation_runtime is None
