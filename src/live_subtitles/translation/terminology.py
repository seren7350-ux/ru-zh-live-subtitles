"""Immutable per-session computing vocabulary, evaluated on the translation worker."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re

from .inflection import inflections

_TOKEN = re.compile(r"\w+")
_JOIN = re.compile(r"[\s/‐‑–-]+")
_FEW = re.compile(r"(?:два|две|три|четыре|(?:\d*[02-9])?[234])")
# Only short references to an antecedent. An imperative, an explicit new
# subject or a self-contained operation should not inherit the previous task.
_REFERENCE = re.compile(
    r"^(?:а )?(?:(?:в|из|у|с|к|о|на|для|по) )?"
    r"(?:он[аио]?|его|ее|им|ему|их|нем|ней|него|нее|нему|ними|них|кажд(?:ый|ая|ое) из них)\b"
)
MAX_HINTS = 6
HINT_BUDGET = 240


def fold(text: str) -> str:
    return text.casefold().replace("ё", "е")


def _string(value: object) -> str:
    if (not isinstance(value, str) or not 0 < len(value.strip()) <= 160
            or re.search(r"[\0\r\n\ud800-\udfff]", value)):
        raise ValueError("Invalid terminology entry.")
    return value.strip()


def _list(items: object) -> tuple[str, ...]:
    if not isinstance(items, list) or len(items) > 100:
        raise ValueError("Invalid terminology list.")
    return tuple(_string(s) for s in items)


def dictionary(entries: object) -> dict[str, str]:
    """Also accepts the original flat UTF-8 user glossary format."""
    if not isinstance(entries, dict) or len(entries) > 256:
        raise ValueError("Expected a Russian to Chinese terminology dictionary.")
    return {_string(k): _string(v) for k, v in entries.items()}


def read(path: Path) -> dict:
    if path.stat().st_size > 512 * 1024:
        raise ValueError("Oversize terminology dictionary.")
    try:
        entries = json.loads(path.read_text(encoding="utf-8-sig"))
    except RecursionError as exc:
        raise ValueError("Invalid terminology dictionary nesting.") from exc
    if not isinstance(entries, dict):
        raise ValueError("Expected a terminology dictionary.")
    return entries


@dataclass(frozen=True)
class LessonContext:
    """Optional evidence, never instructions or a source of new subtitle text."""
    course: str = ""
    chapter: str = ""
    slide_text: str = ""
    keywords: tuple[str, ...] = ()


@dataclass(frozen=True)
class Plan:
    source: str
    hints: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class _Evidence:
    words: frozenset[str]
    prefixes: tuple[str, ...]

    @classmethod
    def build(cls, values: object) -> _Evidence:
        terms = tuple(map(fold, _list(values)))
        if any(not re.fullmatch(r"\w+\*?", t) or t.endswith("*") and len(t) < 4 for t in terms):
            raise ValueError("Invalid terminology evidence.")
        return cls(frozenset(terms), tuple(t[:-1] for t in terms if t.endswith("*")))

    def found(self, tokens: list[str]) -> bool:
        return any(token in self.words or token.startswith(self.prefixes) for token in tokens)


@dataclass(frozen=True)
class _Guard:
    near: _Evidence
    veto: _Evidence
    carry: bool

    def allows(self, local: list[str], prior: list[str], lesson: list[str]) -> bool:
        if self.veto.found(local):
            return False
        return (self.near.found(local) or self.near.found(lesson)
                or self.carry and self.near.found(prior))


@dataclass(frozen=True)
class _Term:
    target: str
    guard: _Guard | None
    priority: int
    name: bool


@dataclass
class _Node:
    branches: dict[str, _Node] = field(default_factory=dict)
    choices: list[tuple[_Term, bool]] = field(default_factory=list)


@dataclass(frozen=True)
class _Match:
    start: int
    end: int
    term: _Term


class Terminology:
    """Build a token trie once. No guessing of unknown words or fuzzy code edits."""

    def __init__(self, entries: dict, extra: dict | None = None):
        self._root = _Node()
        phrases: set[str] = set()
        custom: dict[str, str] = {}
        if "subjects" in entries:
            self._compile(entries, phrases)
        else:
            custom = dictionary(entries)
        if extra is not None:
            custom.update(dictionary(extra))
        self.custom = {k.casefold(): v for k, v in custom.items()}
        # Preserve explicit distinctions such as все / всё. Only fall back
        # to a folded spelling when the requested translation is unambiguous.
        self._folded: dict[str, str | None] = {}
        for spelling, target in self.custom.items():
            key = fold(spelling)
            self._folded[key] = target if self._folded.get(key, target) == target else None
        names = sorted(self._folded, key=len, reverse=True)
        patterns = (re.escape(name).replace("е", "[её]") for name in names)
        self._literal = (re.compile(r"(?<!\w)(?:" + "|".join(patterns) + r")(?!\w)", re.I)
                         if names else None)
        self.phrases = tuple(sorted(phrases.union(self.custom)))

    def _compile(self, entries: dict, phrases: set[str]) -> None:
        contexts, subjects = entries.get("contexts"), entries.get("subjects")
        if (entries.get("version") != 1 or not isinstance(contexts, dict)
                or not isinstance(subjects, dict) or not subjects):
            raise ValueError("Invalid terminology schema.")
        guards = {}
        for name, rule in contexts.items():
            if not isinstance(rule, dict) or type(rule.get("carry", False)) is not bool:
                raise ValueError("Invalid terminology context.")
            guards[name] = _Guard(_Evidence.build(rule.get("near")),
                                  _Evidence.build(rule.get("except", [])), rule.get("carry", False))
        for topic, records in subjects.items():
            if not _string(topic) or not isinstance(records, list):
                raise ValueError("Invalid terminology subject.")
            for row in records:
                if not isinstance(row, dict):
                    raise ValueError("Invalid terminology record.")
                ru, zh = _string(row.get("ru")), _string(row.get("zh"))
                name = _string(row["when"]) if "when" in row else None
                guard = guards.get(name) if name else None
                if name and not guard:
                    raise ValueError("Unknown terminology context.")
                priority = row.get("priority", 0)
                head = row.get("head", 0)
                if (type(priority) is not int or not 0 <= priority <= 10
                        or type(head) is not int or head < 0):
                    raise ValueError("Invalid terminology priority or head.")
                spoken = _list(row.get("spoken", []))
                if spoken and (ru != zh or not ru.isascii()):
                    raise ValueError("Spoken terminology must name a canonical Latin spelling.")
                term = _Term(zh, guard, priority, bool(spoken))
                forms = [(ru, False), *((s, False) for s in _list(row.get("aliases", [])) + spoken)]
                if head:
                    forms.extend(inflections(ru, head))
                for phrase, counted in forms:
                    tokens = _TOKEN.findall(fold(phrase))
                    if not 1 <= len(tokens) <= 8:
                        raise ValueError("Invalid terminology phrase length.")
                    if len(tokens) > 1:
                        phrases.add(" ".join(tokens))
                    node = self._root
                    for token in tokens:
                        node = node.branches.setdefault(token, _Node())
                    if (term, counted) not in node.choices:
                        node.choices.append((term, counted))

    def _matches(self, text: str, prior: list[str], lesson: list[str]) -> list[_Match]:
        spans = list(_TOKEN.finditer(text))
        words = [fold(m.group()) for m in spans]
        found = []
        if self._literal:
            for match in self._literal.finditer(text):
                target = self.custom.get(match.group().casefold()) or self._folded.get(fold(match.group()))
                if target:
                    found.append(_Match(match.start(), match.end(), _Term(target, None, 100, False)))
        for start, word in enumerate(words):
            node = self._root.branches.get(word)
            end = start
            while node:
                for term, counted in node.choices:
                    if counted and (not start or not _FEW.fullmatch(words[start - 1])):
                        continue
                    if term.guard:
                        local = words[max(0, start - 10):start] + words[end + 1:end + 11]
                        if not term.guard.allows(local, prior, lesson):
                            continue
                    found.append(_Match(spans[start].start(), spans[end].end(), term))
                end += 1
                if (end >= len(words) or not node.branches
                        or not _JOIN.fullmatch(text[spans[end-1].end():spans[end].start()])):
                    break
                node = node.branches.get(words[end])
        return found

    def refers_back(self, text: str, previous: str) -> bool:
        if (not previous or len(text.split()) > 12 or len(previous) > 240
                or not _REFERENCE.match(fold(text.strip()))):
            return False
        return bool(self._matches(previous, [], []))

    def plan(self, text: str, *, previous: str = "", lesson: LessonContext | None = None) -> Plan:
        prior = _TOKEN.findall(fold(previous[-320:]))
        evidence: list[str] = []
        if lesson:
            material = (lesson.course[:120], lesson.chapter[:120], lesson.slide_text[:480],
                        *(key[:80] for key in lesson.keywords[:32]))
            evidence = _TOKEN.findall(fold(" ".join(material)))
        matches = self._matches(text, prior, evidence)
        # Overrides win ties. Prefer the longest valid phrase including
        # when a short term forms the start of a more specific one.
        matches.sort(key=lambda m: (m.start - m.end, -m.term.priority, m.start))
        occupied = bytearray(len(text))
        chosen: list[_Match] = []
        for match in matches:
            if not any(occupied[match.start:match.end]):
                occupied[match.start:match.end] = b"\1" * (match.end - match.start)
                chosen.append(match)
        hints: dict[str, str] = {}
        edits = []
        remaining = HINT_BUDGET
        for m in sorted(chosen, key=lambda m: (-m.term.priority, m.start)):
            # Keep the exact spelling of paths, methods and source identifiers.
            raw, target = text[m.start:m.end], m.term.target
            if raw == target:
                continue
            if m.term.name:
                # Only an attested pronunciation or all-caps initialism may
                # change in the MT copy. Never change an identifier substring.
                if ((m.start and text[m.start - 1] in "./\\@")
                        or text[m.end:m.end+1] in ("(", "/")
                        or re.match(r"\.\w", text[m.end:m.end+2])):
                    continue
                if not raw.isascii() or raw.isupper() and raw.casefold() == target.casefold():
                    edits.append((m.start, m.end, target))
                continue
            cost = len(raw) + len(target) + 6
            if raw not in hints and len(hints) < MAX_HINTS and cost <= remaining:
                hints[raw] = target
                remaining -= cost
        for start, end, replacement in sorted(edits, reverse=True):
            text = text[:start] + replacement + text[end:]
        return Plan(text, tuple(hints.items()))
