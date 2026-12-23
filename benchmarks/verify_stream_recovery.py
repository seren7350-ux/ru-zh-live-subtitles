"""Interrupt a disposable local CPU translator after delivery of a Chinese clause."""

import argparse
import json
from pathlib import Path

from live_subtitles.translation.hy_mt import HyTranslator


SENTENCES = (
    "Сервер успешно обработал запрос, клиент получил ответ и сохранил его в локальном файле.",
    "Студенты выполнили все упражнения, затем преподаватель проверил их работы и объяснил ошибки.",
    "Программа завершила обработку данных, результаты вычислений появились на экране компьютера.",
)


def probe(translator):
    """Only the probe's own child can be interrupted. Never look up a global PID."""
    translator.prepare()
    for sentence in SENTENCES:
        initial = []
        expected = translator.translate(sentence, on_clause=initial.append)
        if not initial:
            continue
        if len(initial) != 1 or not expected.startswith(initial[0]) or initial[0] == expected:
            raise RuntimeError("Unexpected leading text in the uninterrupted control")
        original = translator.server.child
        loads = translator.model_load_count
        events = []

        def interrupt(clause, events=events, original=original):
            events.append(clause)
            if len(events) == 1:
                original.kill()
                original.wait(timeout=10)

        final = translator.translate(sentence, on_clause=interrupt)
        recovered = translator.server.child
        later = translator.translate("Следующее задание начинается сейчас.")
        return dict(
            one_prefix=events == initial,
            original_stopped=original.poll() is not None,
            recovered_once=translator.model_load_count == loads + 1,
            child_replaced=recovered is not original and recovered.poll() is None,
            stable_prefix=final.startswith(initial[0]),
            complete=final == expected,
            next_result=bool(later) and later != final,
            cpu=translator.actual_device == "cpu",
        )
    raise RuntimeError("The local CPU model never produced a testable clause")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", type=Path)
    args = parser.parse_args()
    root = args.assets.resolve(strict=True)
    translator = HyTranslator(
        root / "llama" / "llama-server.exe", root / "mt" / "Hy-MT3-1.8B-Q8_0.gguf",
        glossary=root / "terminology.json", mode="cpu", cpu_prompt_cache=True,
    )
    try:
        checks = probe(translator)
        print(json.dumps(checks, sort_keys=True))
        return 0 if all(checks.values()) else 1
    finally:
        translator.close()


if __name__ == "__main__":
    raise SystemExit(main())
