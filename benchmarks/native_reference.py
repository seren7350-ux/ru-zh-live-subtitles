"""Generate deterministic 1.4.3 reference cases on stdout, without models or saved transcripts."""
import ast
import json
import re
from pathlib import Path

from live_subtitles.gui.pagination import opening_end, paginate
from live_subtitles.realtime.semantic import SemanticRules
from live_subtitles.translation.streaming import first_clause
from live_subtitles.translation.terminology import Terminology
from live_subtitles.vendor.gigaam_timestamps import Word


def strings(*tests):
    found = set()
    for name in tests:
        tree = ast.parse(Path(f"tests/test_{name}.py").read_text("utf8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and 1 < len(node.value) < 512:
                found.add(node.value)
    return sorted(found)


def main():
    glossary = Terminology(json.loads(Path("resources/terminology.json").read_text("utf8")))
    semantic = SemanticRules(glossary.phrases)
    output = {"terms": [], "ru": [], "display": [], "clauses": []}
    for s in strings("semantic_captions", "terminology", "streaming_translation", "unified_stream"):
        if not re.search("[А-ЯЁа-яё]", s):
            continue
        for previous in ("", "Для таблицы базы данных"):
            plan = glossary.plan(s, previous=previous)
            output["terms"].append([s, previous, plan.source, plan.hints])
        if len(s.split()) < 2:
            continue
        for step, observed, end in ((.7, 9., 200000), (.4, 4.9, 70000), (.95, 12., 160000)):
            words = [Word(w, i * step, (i + 1) * step - .05) for i, w in enumerate(s.split())]
            selected = semantic.choose(words, 0., observed=observed, safe_end=end, minimum=.3)
            output["ru"].append([[vars(w) for w in words], observed, end, selected,
                                 semantic.carry_count(words), semantic.prediction(words, paused=True)])
    for s in strings("caption_pages", "streaming_display", "streaming_translation", "semantic_captions"):
        if not re.search("[一-鿿]", s):
            continue
        output["clauses"].append([s, first_clause(s)])
        for width, rows in ((7, 1), (12, 2), (21, 1), (30, 2)):
            pages = [p.lines for p in paginate(s, width, rows, len)]
            output["display"].append([s, width, rows, pages, opening_end(s, 14.)])
    print(json.dumps(output, ensure_ascii=False))


def corpus(manifest):
    import hashlib
    import os
    import wave

    import numpy as np

    from live_subtitles.asr.native_cpu import NativeCpuRecognizer
    from live_subtitles.realtime.native_segments import NativeSegmenter
    from live_subtitles.realtime.vad_model import SileroOnnxVad

    root = Path(os.environ["RU_ZH_HOME"]) / "assets"
    glossary = Terminology(json.loads((root / "terminology.json").read_bytes()))
    asr = NativeCpuRecognizer(root / "asr")
    asr.prepare()
    asr.early_questions = True
    vad = SileroOnnxVad(root / "vad/silero_vad.onnx")
    vad.prepare()
    data = json.loads(manifest.read_bytes())
    assert data["dataset"] == "google/fleurs"
    for sample in data["samples"]:
        name = sample["file"]
        assert re.fullmatch(r"[0-9]+\.wav", name)
        path = manifest.parent / name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sample["sha256"]
        with wave.open(str(path), "rb") as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16000)
            audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype("float32") / 32768.
        vad.reset()
        segmenter = NativeSegmenter(asr, smart_segments=True, terms=glossary.phrases)
        cues = []
        for i in range(0, len(audio), 512):
            chunk = audio[i:i + 512]
            valid = len(chunk)
            if valid < 512:
                chunk = np.pad(chunk, (0, 512 - valid))
            cues.extend(segmenter.process(chunk, vad.speech_probability(chunk), i / 16000, valid_samples=valid))
        cues.extend(segmenter.flush())
        expected = [dict(start=s.start_sample, end=s.end_sample, ru=s.russian_text, forced=s.forced_split,
                         preview=s.next_preview, joins_next=s.joins_next) for s in cues]
        print(json.dumps([name, expected, segmenter.empty_transcripts], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["--corpus"]:
        corpus(Path(sys.argv[2]))
    else:
        main()
