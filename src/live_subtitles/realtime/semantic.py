"""Conservative Russian phrase boundaries over published RNNT words."""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from ..vendor.gigaam_timestamps import Word
from ..translation.terminology import fold


_OPEN = frozenset("""
    не ни без до для за из из-за к ко о об обо от по под перед при про с со у через в во
    на над между среди около после против вместо ради и а но или либо если что чтобы
    потому так как когда поскольку пока хотя который которая которые которого
    которое которых чем во-первых во-вторых
""".split())
_TRANSITIONS = frozenset("""
    затем далее потом теперь поэтому однако значит итак наконец следовательно сначала
    рассмотрим например пусть предположим соответственно
""".split())
_SUBJECTS = frozenset("мы я они вы ты он она оно эти этот эта здесь там".split())
_ASIDES = frozenset("скажем например допустим предположим".split())
_RESTARTS = (
    ("в", "данном", "случае"), ("в", "этом", "случае"), ("в", "таком", "случае"),
    ("другими", "словами"), ("таким", "образом"), ("с", "другой", "стороны"),
)
# A past-tense ending is weak supporting evidence on the left of
# a restart. Never infer a new verb from it in a list (e.g. "канал").
_PAST = re.compile(r"[а-яё]{3,}(?:[иаея]л[аио]?)(?:сь|ся)?")
_FINITE = re.compile(r"[а-яё]{3,}(?:(?:[аеяу](?:ет|ют|ем|ете)|ишь|ешь)(?:ся|сь)?|(?:ит|ят|ут|[иаея]л[аио]?)ся)")
_PREDICATES = frozenset("""
    есть видим видите видны давайте рассмотрим получим заметим известно видно
    можно надо нужно нельзя важно можем будем значит получается сравним проверим
""".split())
_DISCOURSE = _TRANSITIONS | frozenset("""
    дальше тогда кстати допустим фактически точнее наоборот собственно причем
    конечно обычно давайте получается поскольку хотя ибо зато ведь
    разумеется естественно впрочем вообще
""".split())
_UNFINISHED = frozenset("""
    нужно надо можно должен должна должны также может следует хотим позволяет состоит
    будет было были только этот это таком тем том того такое такой таким более менее
    очень еще уже теперь где здесь там значит например один одна два три есть все
""".split())
_TIME_FRAME = re.compile(r"(?:прошл|перв)(?:ой|ом)|(?:предыдущ|следующ|последн)(?:ей|ем)")
_COPULAS = frozenset("""
    является являются будет будут называется называются означает равен равна
    стал стала стало стали станет станут был была было были
""".split())
_RELATIVE = frozenset("""
    который которая которое которые которого которым которой которую котором которому которых которыми
""".split())
_TEMPORAL = (("как", "только"), ("по", "мере", "того", "как"), ("в", "то", "время", "как"))
_DEPENDENT = _RELATIVE | frozenset("""
    то что чтобы как где когда чем или либо если будто словно нежели
""".split())
_ABBREVIATIONS = frozenset("т е д п г гг см им проф доц рис стр напр т.е т.д т.п др".split())
_NUMBER = re.compile(r"[+−-]?\d+(?:[,.]\d+)*")
_ADJECTIVE = re.compile(r"(?:линейн|обратн|компактн|гильбертов|банахов|скалярн|собственн)\w+")
# Russian participial modifiers refer back to the preceding noun. Sending
# e.g. "исследуемого химического соединения" alone loses that reference.
_PARTICIPLE = re.compile(
    r"[а-яё-]+(?:ющ|ущ|ящ|ащ|вш|ем|им|енн|анн|янн)"
    r"(?:ий|ый|ая|ее|ое|ие|ые|его|ого|ей|ой|ему|ому|им|ым|ими|ыми|их|ых|ую|юю|ем|ом)(?:ся)?"
)
_TERMS = (
    "потому что", "так как", "так что", "то есть", "в том числе", "для того чтобы", "если бы",
    "больше или равно", "меньше или равно", "не меньше", "не больше", "равно нулю",
    "линейный оператор", "линейные операторы", "векторное пространство",
    "если и только если", "за исключением", "не менее", "не более", "не должно превышать",
    "не должен превышать", "не должна превышать", "не должны превышать",
    "left join", "left outer join", "right join", "right outer join", "inner join",
    "full outer join", "cross join", "order by", "group by", "union all",
    "insert into", "delete from", "primary key", "foreign key", "is not null", "not null",
    "tcp ip", "protocol buffers",
)
# These expressions still need an operand, even when all their words are known.
_OPERANDS = tuple(tuple(s.split()) for s in (
    "если и только если", "за исключением", "не менее", "не более",
    "не должно превышать", "не должен превышать", "не должна превышать", "не должны превышать",
    "не больше", "не меньше", "больше или равно", "меньше или равно",
    "left outer join", "right outer join", "full outer join", "left join", "right join",
    "inner join", "cross join", "order by", "group by", "insert into", "delete from",
    "нельзя", "необходимо", "select", "join", "from", "where", "having", "limit",
    "offset", "values", "=", "<", ">", "<=", ">=", "!=", "<>", "≥", "≤",
))


def unfinished_condition(text: str) -> bool:
    """Track an open premise across an acoustic cut without replaying its words."""
    pending = False
    for token in text.split():
        if token.rstrip('»”")').endswith((".", "?", "!", ";")) or _key(token) == "то":
            pending = False
        elif _key(token) == "если":
            pending = True
    return pending


def introduces_examples(tokens: Sequence[str]) -> bool:
    """A named category can introduce a list, e.g. 'такого вида, как ...'."""
    return (len(tokens) >= 2 and _key(tokens[-2]) in ("того", "этого", "такого", "подобного")
            and _key(tokens[-1]) in ("типа", "вида", "рода"))


def _repeated_name(words: Sequence[Word], at: int) -> bool:
    # The same first name and patronymic can restart a clause in a
    # different grammatical case. Never cut *between* the two names.
    if at < 2 or at + 2 > len(words):
        return False
    left, right = words[at-2:at], words[at:at+2]
    return all(a.text.istitle() and b.text.istitle() and len(a.text) >= 4
               and a.text[:4] == b.text[:4] for a, b in zip(left, right))


def _clause_start(words: Sequence[Word], tokens: list[str], at: int, duration: float,
                  gap: float, observed: float) -> bool:
    """Strong starts for longer turns, after dangling phrases have been ruled out."""
    if at < 4 or duration < 2.:
        return False
    following = tokens[at]
    last = tokens[at-1]
    # A colon can introduce the content of a complete statement. Keep
    # questions and lists together if only the first token is known.
    if (at >= 6 and words[at-1].text.endswith(":") and following == "что"
            and at + 1 < len(tokens) and observed >= 3.):
        return True
    # Direct speech and a new subject after an introductory expression.
    if (duration >= 2.2 and words[at].text.startswith(('"', '«', '“'))
            and words[at].text[1:2].isupper()):
        return observed >= 4.5 or words[at-1].text.endswith(":")
    if observed < 5. and not (observed >= 4.5 and words[at-1].text.endswith(",")):
        return False
    if at >= 6 and duration >= 3.5:
        for phrase in _RESTARTS:
            end = at + len(phrase)
            if end < len(tokens) and tuple(tokens[at:end]) == phrase and tokens[end] in _SUBJECTS:
                return True
    if words[at-1].text.endswith(","):
        if following == "что":
            return (last in ("ясно", "понятно", "известно", "видно", "очевидно")
                    and at+1 < len(words) and words[at+1].start - words[at].end >= .55)
        if duration >= 2.2 and (following in ("поскольку", "хотя", "ибо") or tokens[at:at+2] == ["то", "есть"]):
            return True
        if duration < 3.:
            return False
        if (following in _ASIDES and words[at].text.endswith(",")) or _repeated_name(words, at):
            return True
        if (duration >= 4. and following == "как" and at+1 < len(tokens)
                and tokens[at+1] in ("обычно", "всегда", "правило") and words[at+1].text.endswith(",")):
            return True
        if following == "чтобы" and duration >= 3.5 and last not in ("того", "тем"):
            return True
        # Short examples stay together. After a longer introduction the
        # translator can use the confirmed category to interpret the list.
        if at >= 8 and following == "как" and introduces_examples(tokens[:at]):
            return True
        if at >= 6 and following == "или" and "или" in tokens[:at]:
            return True
        if at >= 6 and duration >= 3.5 and following == "и" and at+2 < len(tokens):
            # A repeated subject after a parenthetical aside, not a list.
            subject = tokens[at+1:at+3]
            return last == "тоже" or any(tokens[j:j+2] == subject for j in range(at-1))
    # A long hesitation alone does not close a verb and its complement.
    # Allow a separate time reference such as "на прошлой лекции".
    return (duration >= 3.5 and at >= 5 and gap >= 1.2 and _PAST.fullmatch(last) is not None
            and following in ("на", "в") and at + 1 < len(tokens)
            and _TIME_FRAME.fullmatch(tokens[at+1]) is not None)


def _key(text: str) -> str:
    return fold(text).strip('«»"“”()[]—:;,!?….')


def _predicate(token: str) -> bool:
    return token in _PREDICATES or bool(_FINITE.fullmatch(token))


def _paired_clause(words: Sequence[Word], tokens: list[str], at: int) -> bool:
    """A comparison, concession or contrast can span an otherwise good break."""
    left, head = tokens[:at], tokens[at]
    if (head == "так" and "как" in left) or (head == "тем" and "чем" in left):
        return True
    # A repeated measure often introduces its definition. The unit can
    # be ambiguous in isolation. Wait until the right side either repeats
    # it or starts a different clause, even across decoder packets.
    if (head in ("а", "и", "но") and words[at-1].text.endswith(",") and len(left) >= 2
            and _NUMBER.fullmatch(left[-2]) and left[-1].isalpha()):
        right = tokens[at+1:at+3]
        if right == left[-2:][:len(right)]:
            return True
    # A leading temporal subordinate still needs its main clause. The
    # comma after the subordinate is part of that construction.
    for opener in _TEMPORAL:
        if (tuple(left[:len(opener)]) == opener
                and not any(w.text.endswith(",") for w in words[len(opener):at-1])):
            return True
    if head == "а" and "не" in left:
        # "не X, а Y" needs both alternatives. A new subject or verb can
        # instead introduce an independent statement after a negative one.
        if not any(k in _SUBJECTS or _predicate(k) or _PAST.fullmatch(k) for k in tokens[at+1:at+4]):
            return True
    for i, token in enumerate(left):
        if token in ("хотя", "хоть", "несмотря") or (token == "поскольку" and i < 2):
            if not any(w.text.endswith(",") for w in words[i:at-1]):
                return True
        if left[i:i+2] == ["не", "только"] and "но" not in left[i+2:]:
            return True
    return False


def _restart(words: Sequence[Word], tokens: list[str], at: int, duration: float,
             pause: bool, observed: float) -> bool:
    """Additional evidence when the main rules have no safe sentence to publish.

    Listen for a change of clause. Neither a pause nor the length of an utterance
    suffices, especially before an object, a list item or a relative pronoun.
    """
    if at < 4 or duration < 2. or observed < max(2.7, duration):
        return False
    left = tokens[:at]
    last, head = left[-1], tokens[at]
    if (not head or head[0].isdecimal() or len(last) < 2 or last in _UNFINISHED
            or last in _COPULAS or last in _ABBREVIATIONS or last in _SUBJECTS
            or head in _COPULAS or _PARTICIPLE.fullmatch(head)
            or any(k in ("не", "ни") for k in left[-2:]) or len("".join(left)) < 16):
        return False
    comma = words[at - 1].text.endswith(",")
    if not comma and (not pause or duration < 2.4):
        return False
    following = tokens[at+1] if at+1 < len(tokens) else ""
    verb = any(_predicate(k) or _PAST.fullmatch(k) for k in left)
    predicate = verb or "это" in left
    if (head, following) in (("а", "также"), ("но", "не"), ("а", "не"), ("и", "не"),
                            ("так", "как")):
        return False
    if not comma:
        # A hesitation may precede the second half of a shared predicate.
        # Even "и мы" is inconclusive until we know if a negation follows.
        if not verb:
            return False
        start = at + 1 if head in ("и", "но", "а") else at
        if start >= len(tokens):
            return False
        if tokens[start] in _TRANSITIONS:
            return True
        return (tokens[start] in _SUBJECTS and start + 1 < len(tokens)
                and bool(_predicate(tokens[start+1]) or _PAST.fullmatch(tokens[start+1])))
    if (head, following) in (
            ("то", "есть"), ("так", "что"), ("потому", "что"),
            ("другими", "словами"), ("таким", "образом"),
            ("как", "правило"), ("как", "видим"), ("как", "видите")):
        return predicate or at >= 5
    # Russian can restrict an object or condition a claim after the comma.
    # Chinese often needs that material before the noun or verb. A pause
    # and a finite verb on each side still cannot establish independence.
    if head in _DEPENDENT:
        return False
    if head == "и":
        # A coordinated copula shares the previous subject. In particular
        # a pause in a definition is not evidence of a new statement.
        if following in _COPULAS:
            return False
        # A conjunction between two list items is not a new clause.
        if any(k in _RELATIVE for k in left) and following not in _SUBJECTS:
            return False
        return (following in _SUBJECTS or following in _DISCOURSE
                or following == "это" or _predicate(following))
    if head in _SUBJECTS:
        return bool((pause or observed >= 5.) and following and following not in _OPEN)
    if head in _DISCOURSE or head in ("а", "но", "кроме"):
        if head in ("а", "но") and observed < 5. and not pause:
            return False
        return bool(following) or len(head) > 4
    if head in ("ну", "да", "нет", "вот", "так", "это", "просто", "именно", "правильно"):
        # A filler inside a noun phrase can separate a term from its
        # disambiguating context. Require an actual predicate to the left.
        return bool(following and verb)
    if at < 5 or duration < 2.6:
        return False
    if any(w.text.endswith(",") for w in words[at-3:at-1]):
        return False
    if _predicate(head) and (predicate or pause):
        return True
    return (predicate and head not in _OPEN and bool(following)
            and any(_predicate(k) for k in tokens[at+1:at+4]))


class SemanticRules:
    def __init__(self, terms: Iterable[str] = ()) -> None:
        # Index the *prefixes* too. A packet can end inside a glossary entry.
        self.prefixes: dict[tuple[str, ...], set[str]] = {}
        self.max_prefix = 0
        for phrase in (*_TERMS, *terms):
            words = tuple(map(_key, phrase.split()))
            for i in range(1, len(words)):
                self.prefixes.setdefault(words[:i], set()).add(words[i])
                self.max_prefix = max(i, self.max_prefix)

    def _open_tail(self, tokens: Sequence[str], following: str = "") -> int:
        if not tokens:
            return 0
        last = tokens[-1]
        for size in range(min(len(tokens), self.max_prefix), 0, -1):
            continuations = self.prefixes.get(tuple(tokens[-size:]))
            if continuations and (not following or following in continuations):
                return size
        for phrase in _OPERANDS:
            if last == phrase[-1] and tuple(tokens[-len(phrase):]) == phrase:
                return len(phrase)
        if last in _OPEN or _NUMBER.fullmatch(last) or _ADJECTIVE.fullmatch(last) or not last:
            return 1
        return 0

    def carry_count(self, words: Sequence[Word]) -> int:
        """Retain a short unfinished phrase across a forced acoustic cut."""
        if not words or words[-1].text.rstrip('»”")').endswith((".", "?", "!", ";")):
            return 0
        tail = [_key(w.text) for w in words[-6:]]
        # Carry the connector with a few tail words, e.g. "что если там".
        count = 0
        for size, token in enumerate(reversed(tail[-4:]), 1):
            if token == "то":
                break
            if token == "если":
                count = size
                break
        if tail[-2:] == ["потому", "что"]:
            count = max(count, 2)
        if tail[-1] in ("не", "ни"):
            # Keep a short negated clause, including its subject, intact.
            for size in range(1, min(6, len(words))):
                if words[-size-1].text.endswith((",", ";", ":")):
                    include_transition = tail[-size-1] in _TRANSITIONS and size < 5
                    count = max(count, size + int(include_transition))
                    break
        while count < len(tail):
            size = self._open_tail(tail[:len(tail) - count])
            if not size:
                break
            count += size
        return count

    def boundary(self, words: Sequence[Word], elapsed: float, **options) -> int:
        """Return the number of words for a forecast, without committing anything."""
        return self.choose(words, elapsed, **options)[0]

    def choose(self, words: Sequence[Word], elapsed: float, *, observed: float,
               safe_end: int, prefix: str = "", pauses: Sequence[float] = (),
               minimum: float = 0., continued_condition: bool = False) -> tuple[int, bool]:
        """Return the published length and whether this clause should inform the next."""
        tokens = [_key(w.text) for w in words]
        lead = [_key(w) for w in prefix.split()]
        conditional = "если" in lead
        candidates: list[tuple[float, int]] = []
        restart = 0
        for i, word in enumerate(words, 1):
            if round(word.end * 16000) > safe_end:
                break
            text = word.text.rstrip('»”")')
            duration = word.end - elapsed
            last = tokens[i-1]
            if last == "если":
                conditional = True
            if duration <= 0 or duration < minimum:
                continue
            # Only published words reach this path. The decoder has already
            # seen a following token or finalized the acoustic stream.
            if text.endswith(("?", "!")):
                # An attachment received after an early question is not
                # itself another question. Keep it with the following words.
                if any(tokens[:i]):
                    return i, False
                continue
            following = tokens[i] if i < len(tokens) else ""
            # "так, а ..." closes a contrast. It cannot be the first half
            # of "так как" or "так что". Respect longer glossary prefixes.
            tail = self._open_tail(lead + tokens[:i], following)
            if tail and not (tail == 1 and last == "так" and text.endswith(",")
                             and following in ("а", "но") and tokens[i-2:i] != ["не", "так"]):
                continue
            if text.endswith(".") and text.count(".") == 1:
                # A short acknowledgement often introduces the worked answer.
                # Keep it with the explanation, never with a preceding question.
                if elapsed > 0 and 2 <= i <= 3 and duration < 3. and last in (
                    "верно", "правильно", "хорошо", "точно", "отлично", "ясно", "понятно"
                ):
                    continue
                abbreviated = len(last) < 2 or last in _ABBREVIATIONS or last.isnumeric()
                continuation = i < len(tokens) and not words[i].text.lstrip('«“"(')[:1].isupper()
                if not abbreviated and not continuation and following != "то" and not conditional:
                    return i, False
                if conditional and following != "то" and "то" in tokens[:i] and not abbreviated:
                    return i, False
            if i == len(words) or i < 3:
                continue
            next_two = tokens[i:i+2]
            comma = text.endswith(",")
            if conditional or continued_condition:
                # A slowly spoken six-word premise can already be long.
                # Require an explicit consequence with a published continuation.
                if (comma and following in ("то", "тогда") and len(next_two) == 2
                        and next_two[1] not in ("есть", "что", "как")
                        and observed >= 5. and duration >= (3. if continued_condition else 3.8)
                        and (i + len(lead) >= 8 or i >= 6 and duration >= 5.)):
                    return i, False
                if conditional:
                    continue
            if tokens[i-2:i] == ["то", "есть"] or _paired_clause(words, tokens, i):
                continue
            gap = words[i].start - word.end
            pause = gap >= .40 or any(word.end - .16 <= p <= words[i].start + .16 for p in pauses)
            if (not restart and not lead and not continued_condition
                    and _restart(words, tokens, i, duration, pause, observed)):
                restart = i
            # A published quote after a colon or a clear clause near the
            # five-second mark need not wait for the next decoder packet.
            if _clause_start(words, tokens, i, duration, gap, observed):
                candidates.append((2.7, i))
                continue
            # The decoder sometimes omits the comma before a reformulation.
            # Keep both words of the marker with the explanation, and wait
            # for actual content after it before releasing the introduction.
            if (not comma and next_two == ["то", "есть"] and i + 2 < len(words)
                    and last not in ("или", "что", "вот") and i >= 6
                    and duration >= 3.8 and observed >= 5.):
                candidates.append((2.7, i))
                continue
            # A colon or semicolon can introduce a new conditional example.
            # A comma before "если" still binds the restriction to the claim.
            new_condition = following == "если" and text.endswith((":", ";"))
            if following in _DEPENDENT and not new_condition and next_two != ["то", "есть"]:
                # A restarted relative clause after hesitation can otherwise
                # hold a complete noun phrase for the rest of the stream.
                if (following in _RELATIVE and next_two == [following, following] and comma
                        and observed >= 5. and i >= 5 and duration >= 2.):
                    candidates.append((1., i))
                continue
            if duration < 3. and not (
                    duration >= 2.5 and text.endswith((";", ":"))
                    or duration >= 2.4 and i >= 4 and following in _SUBJECTS and (pause or comma)):
                continue
            transition = following in _TRANSITIONS or next_two in (
                ["потому", "что"], ["то", "есть"], ["так", "что"],
            )
            clause = transition or following in ("но", "а", "кроме")
            if following == "и" and len(next_two) > 1:
                clause = next_two[1] in _TRANSITIONS or next_two[1] in ("мы", "можно", "я", "вы")
            natural = text.endswith((";", ":")) or comma and (
                clause or following in _SUBJECTS or following == "ну")
            if comma and not natural:
                # Two successive short comma groups are usually a list.
                # Preserve the rest unless there is an explicit new clause.
                if (following in _COPULAS or _PARTICIPLE.fullmatch(following) or len(last) == 1
                        or any(w.text.endswith(",") for w in words[max(0, i-4):i-1])):
                    continue
            # A strong, explicit transition can precede the five-second
            # search window. Duration alone never authorizes a mid-word cut.
            # A subject plus a second published word after a comma can be
            # more informative than waiting for the next acoustic packet.
            new_subject = (comma and following in _SUBJECTS and len(next_two) == 2
                           and next_two[1] not in _OPEN and i >= 4 and duration >= 3.5)
            if observed < 5. and not (natural and transition or new_subject):
                continue
            priority = 0.
            if natural:
                priority = 3.
            elif i >= 6 and duration >= 5. and comma and following.isalpha() and following not in _OPEN:
                priority = 2.
            elif i >= 6 and gap >= .6 and following in _SUBJECTS:
                priority = 1.5
            elif i >= 6 and gap >= .8 and duration >= 5.5 and following in _COPULAS:
                priority = 1.
            elif observed >= 8. and i >= 6:
                if comma and not following.isdigit() and (pause or following in ("ну", "да", "во-первых")):
                    priority = 2.
                elif (pause and transition) or (clause and duration >= 6.):
                    priority = 1.
            if priority:
                candidates.append((priority - abs(4.8 - duration) * .12, i))
        return (max(candidates)[1], False) if candidates else (restart, bool(restart))

    def with_lookahead(self, words: Sequence[Word], hint: Word, elapsed: float, *,
                       observed: float, safe_end: int, pauses: Sequence[float],
                       minimum: float) -> tuple[int, bool] | None:
        """Use right-hand evidence only to release an already punctuated prefix."""
        keys = [_key(w.text) for w in words]
        if (len(words) < 4 or "если" in keys or hint.start > elapsed + observed
                or not any(w.text.endswith((",", ":", ";")) for w in words)):
            return None
        # Acoustic lookahead can advance the decision, but must not turn
        # an ordinary boundary into a bilingual prompt for the next cue.
        cut, joins_next = self.choose([*words, hint], elapsed, observed=observed, safe_end=safe_end,
                                     pauses=pauses, minimum=minimum)
        if not 0 < cut <= len(words) or not words[cut-1].text.endswith((",", ":", ";")):
            return None
        if cut == len(words):
            # A partial next word cannot disprove a glossary continuation.
            marker = _key(hint.text)
            if (self._open_tail(keys) or len(marker) < 2
                    or marker not in _DISCOURSE | _SUBJECTS | {"это", "кроме", "но", "если"}):
                return None
        return cut, joins_next

    def prediction(self, words: Sequence[Word], *, paused: bool) -> int | None:
        """Choose an idle-worker priority. Zero is reserved for confirmations."""
        if not words:
            return None
        text = words[-1].text.rstrip('»”")')
        if text.endswith((".", "?", "!", "…")):
            return 1 if any(_key(w.text) for w in words) else None
        if len(words) < 4 or self._open_tail([_key(w.text) for w in words]):
            return None
        if text.endswith((",", ";", ":")):
            return 2
        return 3 if paused else None
