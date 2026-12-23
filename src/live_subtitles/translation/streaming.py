"""Read one confirmed local completion, optionally exposing one closed Chinese clause."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
import json
import re
from typing import Any


_HAN = re.compile(r"[\u3400-\u9fff]")
_BREAK = re.compile("[，。；！？]")
# A following clause may reverse the meaning or supply a missing operand.
_UNFINISHED = re.compile(
    r"如果|假如|倘若|假设|即使|虽然|尽管|只有|只要|除非|无论|不管|一旦|为了|由于|因为|"
    r"不仅|不但|既然|与其|当.+时|要么|一方面|例如|比如|也就是说|也就是|换句话说|"
    r"(?:的|和|或|但|而|为|是|在|不|没|没有|不会|不能|并非|等于|大于|小于|至少|至多|包括|若|当|否则)$"
)
_QUALIFIER = re.compile(r"\s*(?:但|然而|除非|只要|如果|前提|否则|若|仅当|而非|而是|而不|并非|并不)")
_UNSAFE = re.compile(r'[\0\r\n\ud800-\udfff\ufffd“”‘’「」《》〈〉【】（）()\[\]{}"<>]')
_INDEPENDENT = re.compile(
    r"\b(?:через|спустя|раньше|позже|позднее|в течение|не более|не менее|"
    r"не раньше|не позже|как минимум|как максимум|по крайней мере|"
    r"меньше|больше|выше|ниже|превыша\w+|равн[аоы]?|(?:запрещ|разреш)[еёа]\w*|"
    r"сначала|сперва|вначале|во-первых)\b|[<>≤≥=]",
    re.IGNORECASE,
)
_QUANTITY = re.compile(
    r"\d|\b(?:ноль|нуль|один|одна|одно|дв[ае]|три|четыре|пять|шесть|семь|восемь|девять|"
    r"десять|\w+дцать|сорок|\w+десят|девяносто|сто|тысяч\w*|миллион\w*)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Continuation:
    """One adjacent confirmed pair. It can constrain the next translation once."""
    source: str
    target: str

    def accepts(self, following: str) -> bool:
        # An incorrect echo can swap steps, soften a prohibition or bind a
        # quantity to the wrong noun, even when all digits are preserved.
        return (len(self.source.split()) >= 4 and len(self.source) + len(following) < 240
                and len(self.target) <= 64 and len(_HAN.findall(self.target)) >= 2
                and not self.source.endswith((".", "!", "?", "…"))
                and not self.target.endswith(("。", "！", "？", "…"))
                and not _INDEPENDENT.search(following)
                and not (_QUANTITY.search(self.source) and _QUANTITY.search(following)))

    def suffix(self, text: str) -> str:
        """Require an exact echo of the supplied assistant message before extracting new text."""
        if not text.startswith(self.target):
            return ""
        addition = text[len(self.target):].strip()
        # A join comma belongs between the clauses. The previous card is
        # already final. Never interpret a possible decimal as a separator.
        if addition.startswith(("，", ",")):
            addition = addition[1:].lstrip()
            if (self.target[-1:].isdecimal() and addition[:1].isdecimal()
                    or addition.startswith(("，", ",", "。", "；", "！", "？"))):
                return ""
        if not _HAN.search(addition) or (len(self.target) >= 5 and self.target.rstrip("，；。！？") in addition):
            return ""
        return addition


def first_clause(text: str) -> str:
    """Wait for actual continuation. Never stream a list, an open premise or a bare token."""
    text = text.lstrip()
    if _UNSAFE.search(text):
        return ""
    for boundary in _BREAK.finditer(text):
        end = boundary.end()
        phrase = text[:end - 1]
        # Require content on both sides. This also keeps final punctuation
        # and short trailing qualifiers from causing a separate paint.
        if len(_HAN.findall(text[end:])) < 3:
            break
        if len(_HAN.findall(phrase)) < 6:
            continue
        if (_UNFINISHED.search(phrase) or "、" in phrase
                or (text[end - 1] == "，" and _QUALIFIER.match(text, end))):
            return ""
        return text[:end]
    return ""


def chat_completion(lines: Iterable[bytes], observe: Callable[[str], None]) -> dict[str, Any]:
    """Decode llama.cpp's one-choice SSE stream into a normal chat response.

    A transport break cannot masquerade as a successful subtitle. Both the
    finish reason and the terminal frame are required, even after a prefix.
    """
    text = ""
    reason = None
    first_delta = True
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith(b":"):
            continue
        if not line.startswith(b"data:"):
            raise ValueError("Unexpected local translation stream frame.")
        data = line[5:].strip()
        if data == b"[DONE]":
            if reason is None:
                break
            if (reason not in ("stop", "length") or not text.strip()
                    or re.search(r"[\0\ud800-\udfff]", text)):
                raise ValueError("Invalid completed translation stream.")
            return {"choices": [{"message": {"content": text}, "finish_reason": reason}]}
        row = json.loads(data)
        choices = row.get("choices") if isinstance(row, dict) else None
        if choices == [] and "usage" in row:
            continue
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ValueError("Invalid streamed translation choice.")
        choice = choices[0]
        delta = choice.get("delta")
        if not isinstance(delta, dict) or reason is not None or choice.get("index", 0) != 0:
            raise ValueError("Invalid streamed translation delta.")
        part = delta.get("content", "")
        if "role" in delta:
            if not first_delta or delta["role"] != "assistant":
                raise ValueError("Unexpected role in local translation stream.")
            # The bundled server emits an initial assistant frame with
            # explicit JSON null. A null *content chunk* remains invalid.
            if part is None and choice.get("finish_reason") is None:
                part = ""
        first_delta = False
        if not isinstance(part, str) or len(text) + len(part) > 32_768:
            raise ValueError("Invalid streamed translation content.")
        text += part
        reason = choice.get("finish_reason")
        if part and reason is None:
            observe(text)
    raise ConnectionError("Local translator ended the stream before completion.")
