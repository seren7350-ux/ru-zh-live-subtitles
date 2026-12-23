from types import SimpleNamespace
from unittest.mock import Mock
import json
import wave

import numpy as np
import pytest

from live_subtitles import cli, installed_assets
from live_subtitles.installed_assets import AssetProblem, InstalledAssetsReport
from live_subtitles.pipeline import unified
from live_subtitles.pipeline.base import PipelineTranslationError
from live_subtitles.realtime import vad_model
from live_subtitles.vendor.gigaam_timestamps import Word


@pytest.fixture
def models(tmp_path, monkeypatch):
    recognizer = Mock()
    translator = Mock(actual_device="Vulkan0", last_metrics=object())
    translator.runtime = SimpleNamespace(device="Vulkan0", name="GPU", layers=12, total_layers=12, reason=None)
    translator.translate.side_effect = lambda text, *, speculative: {"Привет": "你好", "Мир": "世界"}[text]
    fake_asr = Mock(return_value=recognizer)
    fake_mt = Mock(return_value=translator)
    monkeypatch.setattr(unified, "NativeCpuRecognizer", fake_asr)
    monkeypatch.setattr(unified, "HyTranslator", fake_mt)
    monkeypatch.setattr(installed_assets, "asset_directory", lambda: tmp_path)
    report = InstalledAssetsReport(tmp_path.resolve(), (), verified=True)
    refresh = Mock(return_value=report)
    monkeypatch.setattr(installed_assets.InstalledAssets, "refresh", refresh)
    return SimpleNamespace(asr=recognizer, mt=translator, load_asr=fake_asr, load_mt=fake_mt,
                           refresh=refresh, report=report)


def test_pipeline_prepares_once_and_speculation_follows_live_device(models, tmp_path):
    pipeline = unified.UnifiedPipeline(tmp_path, translation_mode="auto", cpu_prompt_cache=True)
    with pytest.raises(PipelineTranslationError, match="prepared"):
        pipeline.translate_text("Привет")
    progress = []
    timing = pipeline.prepare(progress.append)
    assert timing is pipeline.prepare(progress.append)
    models.refresh.assert_called_once_with(verify=True)
    models.load_asr.assert_called_once_with(tmp_path / "asr")
    models.asr.prepare.assert_called_once()
    models.mt.prepare.assert_called_once()
    assert models.load_mt.call_args.kwargs["cpu_prompt_cache"] is True
    assert progress == ["Chinese translation", "speech recognition (ASR)"]
    pause = Mock()
    segmenter = pipeline.segmenter(on_pause=pause)
    assert segmenter.on_pause is pause and segmenter.can_pretranslate()
    models.mt.actual_device = "cpu"
    assert not segmenter.can_pretranslate()
    assert pipeline.segmenter(on_pause=pause).on_pause is None
    pipeline.poll_runtime()
    models.mt.poll_runtime.assert_called_once()
    assert pipeline.translate_text("Привет", speculative=True) == ("你好", models.mt.last_metrics)
    models.mt.translate.assert_called_once_with("Привет", speculative=True)
    models.mt.translate.side_effect = ConnectionError("unavailable")
    with pytest.raises(PipelineTranslationError, match="unavailable"):
        pipeline.translate_text("Мир")
    pipeline.close()
    assert pipeline.prepare_metrics is None
    models.mt.close.assert_called_once()


def test_cpu_prefix_begins_after_gpu_failure_in_the_same_segmenter(models, tmp_path):
    pipeline = unified.UnifiedPipeline(tmp_path)
    pipeline.prepare()
    models.mt.glossary_phrases = ()
    models.asr.next_word_hint.return_value = None
    offer = Mock()
    s = pipeline.segmenter(smart_segments=True, on_prediction=offer)
    s.start = s.cue_start = 0
    s.endpoint.origin = 4.
    s.endpoint.endpoint.current_sample = 32000
    s.words = [Word(word, i * .4, i * .4 + .32)
               for i, word in enumerate("Рассмотрим пример исходной таблицы".split())]
    assert not s._sentence()
    offer.assert_not_called()
    models.mt.actual_device = "cpu"
    assert not s._sentence()
    offer.assert_called_once_with("Рассмотрим пример исходной таблицы", priority=3, started_at=4.)
    assert not s._sentence()
    assert offer.call_count == 1
    assert s.cue_start == 0 and len(s.words) == 4
    assert pipeline.segmenter(smart_segments=True).on_prefix is None
    pipeline.close()


@pytest.mark.parametrize("kind", ["size_only", "other_installation"])
def test_prepare_rejects_reuse_of_an_unrelated_or_unverified_report(models, tmp_path, kind):
    report = InstalledAssetsReport(tmp_path if kind == "size_only" else tmp_path / "other",
                                   (), verified=kind != "size_only")
    models.refresh.return_value = InstalledAssetsReport(tmp_path, (AssetProblem("missing.onnx"),))
    with pytest.raises(RuntimeError, match=r"missing\.onnx"):
        unified.UnifiedPipeline(tmp_path).prepare(verified_assets=report)
    models.refresh.assert_called_once_with(verify=True)
    models.load_mt.assert_not_called()
    models.asr.prepare.assert_not_called()


@pytest.mark.parametrize("failed", ["asr", "mt"])
def test_model_preparation_failure_closes_the_translator(models, tmp_path, failed):
    pipeline = unified.UnifiedPipeline(tmp_path)
    getattr(models, failed).prepare.side_effect = RuntimeError("failed load")
    with pytest.raises(RuntimeError, match="failed load"):
        pipeline.prepare()
    models.mt.close.assert_called_once()
    assert pipeline.prepare_metrics is None


def _audio(tmp_path):
    path = tmp_path / "sample.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(np.array([-32768] * 512 + [16384] * 3, dtype="<i2").tobytes())
    return path


@pytest.mark.parametrize("speech", [True, False])
def test_cli_verifies_once_pads_final_block_and_flushes(models, tmp_path, monkeypatch, speech):
    vad = Mock()
    vad.speech_probability.return_value = 0.9
    monkeypatch.setattr(vad_model, "SileroOnnxVad", Mock(return_value=vad))
    engine = Mock(empty_transcripts=0 if speech else 1)
    engine.process.side_effect = [[], [SimpleNamespace(start_sample=0, end_sample=490,
                                                       russian_text="Привет")] if speech else []]
    engine.flush.return_value = [SimpleNamespace(start_sample=490, end_sample=515,
                                                russian_text="Мир")] if speech else []
    monkeypatch.setattr(unified, "NativeSegmenter", Mock(return_value=engine))
    report = tmp_path / "report.json"
    assert cli.main(["verify-install", "--audio", str(_audio(tmp_path)),
                     "--report", str(report)]) == (0 if speech else 2)
    models.refresh.assert_called_once_with(verify=True)
    first, second = engine.process.call_args_list
    assert first.args[1:] == (0.9, 0) and first.kwargs == {"valid_samples": 512}
    assert first.args[0].dtype == np.float32 and np.all(first.args[0] == -1)
    assert second.args[1:] == (0.9, 512 / 16000) and second.kwargs == {"valid_samples": 3}
    assert second.args[0].shape == (512,)
    assert np.all(second.args[0][:3] == 0.5) and not second.args[0][3:].any()
    engine.flush.assert_called_once()
    models.mt.close.assert_called_once()
    payload = json.loads(report.read_text("utf8"))
    assert payload["ready"] is speech and payload["empty_transcripts"] == int(not speech)
    assert payload["translation"] == dict(device="Vulkan0", name="GPU", gpu_layers=12,
                                          total_layers=12, reason=None)
    assert payload["subtitles"] == ([
        {"start": 0, "end": 490 / 16000, "ru": "Привет", "zh": "你好"},
        {"start": 490 / 16000, "end": 515 / 16000, "ru": "Мир", "zh": "世界"},
    ] if speech else [])


def test_cli_releases_models_and_publishes_no_report_on_vad_failure(models, tmp_path, monkeypatch):
    vad = Mock()
    vad.prepare.side_effect = RuntimeError("VAD initialization failed")
    monkeypatch.setattr(vad_model, "SileroOnnxVad", Mock(return_value=vad))
    report = tmp_path / "report.json"
    assert cli.main(["verify-install", "--audio", str(_audio(tmp_path)), "--report", str(report)]) == 1
    assert not report.exists()
    models.mt.close.assert_called_once()
