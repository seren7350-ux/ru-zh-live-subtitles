import re
from collections.abc import Sequence


def _normalize_term_text(text):
    return re.sub(r"\s+", "", text)


def terminology_hits(
    translation: str,
    required_terms: Sequence[Sequence[str]],
) -> tuple[int, int, tuple[tuple[str, ...], ...]]:
    """Count exact allowed phrases after removing whitespace only."""

    normalized_translation = _normalize_term_text(translation)
    missing: list[tuple[str, ...]] = []
    hits = 0
    for group in required_terms:
        normalized_group = tuple(_normalize_term_text(term) for term in group)
        if any(term in normalized_translation for term in normalized_group):
            hits += 1
        else:
            missing.append(tuple(group))
    return hits, len(required_terms), tuple(missing)
