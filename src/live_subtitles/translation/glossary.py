"""Opt-in, phrase-bounded glossary for completed classroom captions."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

from .t5_ru_zh import InvalidTranslationInputError


class GlossaryTranslator:
    """Translate the complete clause, restoring glossary terms when all markers survive."""

    def __init__(self, translator, path: Path):
        self._translator = translator
        try:
            entries = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValueError) as exc:
            raise InvalidTranslationInputError(f"Unable to read the UTF-8 glossary: {exc}") from exc
        if not isinstance(entries, dict) or not 1 <= len(entries) <= 256:
            raise InvalidTranslationInputError("Glossary must map 1 to 256 Russian phrases to Chinese terms.")
        self._terms = {}
        for source, target in entries.items():
            if not isinstance(target, str) or not 1 <= len(target.strip()) <= 160 or not 1 <= len(source.strip()) <= 160:
                raise InvalidTranslationInputError("Glossary phrases and translations must be 1 to 160 characters.")
            key = source.strip().casefold()
            if key in self._terms:
                raise InvalidTranslationInputError(f"Duplicate case-insensitive glossary phrase: {source}")
            self._terms[key] = target.strip()
        alternatives = "|".join(re.escape(k) for k in sorted(self._terms, key=len, reverse=True))
        self._pattern = re.compile(r"(?<!\w)(?:" + alternatives + r")(?!\w)", re.IGNORECASE)
        self.last_metrics = None

    def __getattr__(self, name):
        return getattr(self._translator, name)

    def translate(self, text: str) -> str:
        replacements = {}

        def mark(match):
            term = self._terms.get(match.group().casefold())
            if term is None:
                # Unicode regex matching also equates some Latin letters whose
                # case-folded spellings differ (for example dotless i).
                return match.group()
            marker = f"ZXQ{len(replacements) + 1}X"
            replacements[marker] = term
            return marker

        # Leave text containing a literal marker prefix intact. Validate the
        # original before masking so input length limits remain effective.
        source = self._translator._validate_text(text)
        masked = source if "zxq" in source.casefold() else self._pattern.sub(mark, source)
        if not replacements:
            output = self._translator.translate(source)
            self.last_metrics = self._translator.last_metrics
            return output
        try:
            output = self._translator.translate(masked)
        except InvalidTranslationInputError:
            output = self._translator.translate(source)
            self.last_metrics = self._translator.last_metrics
            return output
        first_metrics = self._translator.last_metrics
        if (output.casefold().count("zxq") == len(replacements)
                and all(output.count(marker) == 1 for marker in replacements)):
            output = re.sub(r"ZXQ\d+X", lambda m: replacements[m.group()], output)
            seconds = first_metrics.translation_seconds
        else:
            output = self._translator.translate(source)
            seconds = first_metrics.translation_seconds + self._translator.last_metrics.translation_seconds
        self.last_metrics = replace(self._translator.last_metrics, translation_seconds=seconds,
                                    first_call=first_metrics.first_call, input_characters=len(source),
                                    output_characters=len(output))
        return output
