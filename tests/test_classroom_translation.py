import json
from dataclasses import dataclass

import pytest

from live_subtitles import cli
from live_subtitles.translation.glossary import GlossaryTranslator
from live_subtitles.translation.t5_ru_zh import InvalidTranslationInputError


@dataclass
class Metrics:
    translation_seconds: float = 0.2
    first_call: bool = False
    input_characters: int = 0
    output_characters: int = 0


class EchoTranslator:
    def __init__(self, rewrite):
        self.rewrite = rewrite
        self.inputs = []

    def _validate_text(self, text):
        return text.strip()

    def translate(self, text):
        self.inputs.append(text)
        self.last_metrics = Metrics(first_call=len(self.inputs) == 1)
        return self.rewrite(text)


@pytest.mark.parametrize("damage", [False, True])
def test_glossary_repeated_and_longest_phrases_stay_in_context(tmp_path, damage):
    glossary = tmp_path / "terms.json"
    glossary.write_text(json.dumps({"оператор": "算子", "линейный оператор": "线性算子"}))
    engine = EchoTranslator(lambda text: text.replace("ZXQ1X", "") if damage else text)
    translator = GlossaryTranslator(engine, glossary)
    sentence = "Линейный оператор и оператор, оператора."
    result = translator.translate(sentence)
    assert engine.inputs[0] == "ZXQ1X и ZXQ2X, оператора."
    if damage:
        assert engine.inputs[1] == result == sentence
    else:
        assert len(engine.inputs) == 1
        assert result == "线性算子 и 算子, оператора."
    assert translator.last_metrics.translation_seconds == pytest.approx(0.2 * len(engine.inputs))


def test_user_supplied_glossary_is_validated_and_forwarded_by_live_ui(tmp_path):
    glossary = tmp_path / "bad.json"
    glossary.write_text('{"term": 3}')
    with pytest.raises(InvalidTranslationInputError):
        GlossaryTranslator(None, glossary)
    args = cli.build_parser().parse_args(["live-overlay", "--translation-engine", "nllb-ct2",
                                          "--glossary", str(glossary)])
    assert args.glossary == glossary and args.translation_engine == "nllb-ct2"


def test_glossary_literal_and_damaged_extra_marker(tmp_path):
    path = tmp_path / "terms.json"
    path.write_text(json.dumps({"sin": "正弦"}), encoding="utf-8")
    engine = EchoTranslator(lambda s: s + " zxq1x" if "ZXQ" in s else s)
    translator = GlossaryTranslator(engine, path)
    assert translator.translate("sın") == "sın"
    assert translator.translate("sin") == "sin"
    assert engine.inputs == ["sın", "ZXQ1X", "sin"]
