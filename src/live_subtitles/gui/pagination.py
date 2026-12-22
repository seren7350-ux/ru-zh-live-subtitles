"""Pixel-measured Chinese captions. Offsets identify the text across reflows."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from .reading import reading_units
from .word_breaks import word_boundaries


_NUMBER = r"[+\-−]?\d+(?:[.,]\d+)*(?:[eE][+\-]?\d+)?"
_NAME = r"[A-Za-zА-Яа-яЁёΑ-Ωα-ωµ][A-Za-zА-Яа-яЁёΑ-Ωα-ωµ0-9_'’\-]*"
_EXPONENT = r"(?:\^[+−\-]?\d+|[⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹ⁿⁱ₀-₉]+)?"
_UNIT = (
    r"(?:[kmKMGT]i?B(?:/s)?|[kMGT]?bit/s|km/h|m/s|kg/m|mmHg|[fpnumcdkMGTμµ]?(?:Hz|Pa|Wh|[WAVJΩF]|g|mol|m|s|L|B|b|N|K)|°[CF]?|[%％‰℃℉]"
    r"|(?:千米|公里)[/／]小时|米[/／]秒|毫米|厘米|千米|公里|千克|公斤|毫秒|分钟|小时|伏特|千瓦|赫兹|摄氏度|米|伏|秒|克|度)(?![A-Za-zΑ-Ωα-ω])"
)
# Preserve a short parenthesized operand, including a function call. This
# deliberately avoids parsing arbitrary nested or unbounded mathematical input.
_GROUP = r"\([A-Za-zΑ-Ωα-ω0-9_.,+\-−×÷*/^²³⁴⁵⁶⁷⁸⁹₀-₉ ]{0,48}\)"
_VALUE = rf"{_NUMBER}(?:\s*{_UNIT}{_EXPONENT}|[A-Za-zΑ-Ωα-ω]*{_EXPONENT}(?:\s*{_UNIT}{_EXPONENT})?)"
_ATOM = rf"√?(?>{_VALUE}|(?:{_NAME})?{_GROUP}{_EXPONENT}|(?:{_NAME}|°[CF]|[ℂℍℕℙℚℝℤ∞]){_EXPONENT})"
_OPERATOR = r"(?:>=|<=|!=|<>|==|[+−\-×·⋅÷*/=<>≥≤≈≠±∈∉⊂⊆∝→^])"
_NONBREAK = re.compile(
    r"(?ai:(?<![\w])(?:(?:LEFT|RIGHT|FULL|INNER|CROSS)(?: OUTER)? JOIN|"
    r"(?:ORDER|GROUP) BY|IS (?:NOT )?NULL|NOT NULL|(?:PRIMARY|FOREIGN) KEY|"
    r"CREATE TABLE|SELECT DISTINCT|INSERT INTO|DELETE FROM|UNION ALL)(?![\w]))"
    r"|(?ai:(?:Python|Java|PostgreSQL|MySQL|Windows|Excel|SQLite|HTTP) \d+(?:\.\d+)*)"
    r"|(?:[a-zA-Z_][A-Za-z_0-9]*\.)+[a-zA-Z_][A-Za-z_0-9]*(?:\(\))?"
    rf"|{_ATOM}(?:\s*{_OPERATOR}\s*{_ATOM})*"
    r"|数据库管理系统|关系数据库|主键|外键|数据库|数据包|线程池|进程间通信|存储过程|分布式系统"
    r"|不小于|不大于|不超过|不少于|至少|至多|当且仅当"
    r"|线性算子|希尔伯特空间|向量空间|算子|特征值|特征向量|矩阵|大于等于|小于等于|大于或等于|小于或等于"
)
_CLOSE = "。，、：；？！…）】》」』”’.,!?;:%)]}»"
_OPEN = "（【《「『“‘([{«"
_BREAKS = ("然后", "接着", "最后", "所以", "因此", "但是", "而且", "以及", "或者",
           "于是", "如果", "那么", "例如", "也就是", "并且", "我们", "其中", "同时")


@dataclass(frozen=True)
class Page:
    start: int
    end: int
    lines: tuple[str, ...]

    @property
    def text(self) -> str:
        return "".join(self.lines)


def paginate(text: str, width: int, rows: int, measure: Callable[[str], int]) -> tuple[Page, ...]:
    """Keep every code point, even when a single word exceeds the viewport."""
    if rows not in (1, 2):
        raise ValueError("A caption page must have one or two rows")
    if not text or width < 1:
        return ()
    blocked: set[int] = set()
    for match in _NONBREAK.finditer(text):
        blocked.update(range(match.start() + 1, match.end()))
    for i, c in enumerate(text[1:], 1):
        if c in _CLOSE or c.isspace() or text[i-1] in _OPEN or unicodedata.combining(c):
            blocked.add(i)

    def farthest(start: int) -> int:
        # Exponential search bounds work even for an unbroken long transcript.
        left, right = start + 1, start + 2
        while right <= len(text) and measure(text[start:right]) <= width:
            left, right = right, start + 2 * (right - start)
        right = min(right, len(text) + 1)
        while left + 1 < right:
            mid = (left + right) // 2
            if measure(text[start:mid]) <= width:
                left = mid
            else:
                right = mid
        return left

    if farthest(0) == len(text):
        return (Page(0, len(text), (text,)),)
    words = word_boundaries(text) if any("\u3400" <= c <= "\u9fff" for c in text) else None

    def penalty(at: int) -> float:
        before = text[at-1]
        if before in "。！？；!?;":
            return 0.
        if before in "，：,:":
            return .04
        if before in "）】》」』”’)]}»":
            return .07
        if before.isspace() or text.startswith(_BREAKS, at):
            return .10
        if before == "、":
            return .12
        # A dictionary boundary is a preference. It must never make a page
        # grow when the current term cannot fit as one unit.
        if words is not None and at not in words:
            return .50
        if before in "最第每" or text[at] in "的了":
            return .36
        return .24

    def wrap(start: int, stop: int) -> Page:
        origin = start
        lines: list[str] = []
        for row in range(rows):
            limit = min(stop, farthest(start))
            end = limit
            if limit < stop:
                # If two lines suffice, keep the second line within the same
                # page even when a prettier break is available earlier.
                last = rows == 2 and row == 0 and farthest(limit) >= stop
                choices = [k for k in range(start + 1, limit + 1) if k not in blocked]
                if choices:
                    if last:
                        # A small imbalance is easier to read than splitting a clause.
                        choices.sort(key=lambda k: penalty(k) + .70 * abs(2 * k - origin - stop) / (stop - origin))
                        end = next((k for k in choices if measure(text[k:stop]) <= width), choices[0])
                    else:
                        end = min(choices, key=lambda k: penalty(k) + (limit - k) / (limit - start))
                # With no legal break, keep a formula that exactly fits.
                # Stealing its last character for the following punctuation
                # would split a number from its unit or a base from its power.
            lines.append(text[start:end])
            start = end
            if start == stop:
                break
        return Page(origin, start, tuple(lines))

    pages: list[Page] = []
    start = 0
    while start < len(text):
        page = wrap(start, len(text))
        pages.append(page)
        start = page.end

    if len(pages) == 1:
        return tuple(pages)

    # Work back from the tail. A nearly empty last page used to stay on
    # screen through the next pause even when two equally good word breaks
    # were available. Score reading load separately from physical fit.
    units = [0.]
    for char in text:
        units.append(units[-1] + reading_units(char))

    def score(k: int, start: int, end: int) -> float:
        balance = abs(2 * units[k] - units[start] - units[end]) / max(1., units[end] - units[start])
        return penalty(k) + .60 * balance

    for i in reversed(range(1, len(pages))):
        left, right = pages[i-1], pages[i]
        if not penalty(left.end):
            continue
        # Do not introduce a break inside a term to improve balance.
        old = score(left.end, left.start, right.end)
        options = [(score(k, left.start, right.end), k) for k in range(left.start + 1, left.end)
                   if k not in blocked and penalty(k) < .50]
        for cost, cut in sorted(options):
            if cost >= old:
                break
            second = wrap(cut, right.end)
            if second.end != right.end:
                continue
            first = wrap(left.start, cut)
            if first.end == cut:
                pages[i-1], pages[i] = first, second
                break
    return tuple(pages)
