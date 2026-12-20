"""Russian WER normalization and edit distance used in the published comparisons."""
from collections import Counter
import re


def words(text):
    return re.findall(r"[^\W_]+", text.casefold().replace("ё", "е"), flags=re.UNICODE)


def distance(reference, actual):
    row = list(range(len(actual) + 1))
    for i, expect in enumerate(reference, 1):
        next_row = [i]
        for j, got in enumerate(actual, 1):
            next_row.append(min(row[j] + 1, next_row[-1] + 1, row[j - 1] + (got != expect)))
        row = next_row
    return row[-1]


def aligned_errors(reference: list[str], actual: list[str]) -> Counter:
    """Minimum edit count. Break ties by preferring a diagonal alignment."""
    row = [(j, 0, 0, j) for j in range(len(actual) + 1)]
    for i, target in enumerate(reference, 1):
        updated = [(i, 0, i, 0)]
        for j, token in enumerate(actual, 1):
            cost = int(token != target)
            d, s, missing, extra = row[j-1]
            diagonal = d + cost, s + cost, missing, extra
            d, s, missing, extra = row[j]
            deletion = d + 1, s, missing + 1, extra
            d, s, missing, extra = updated[-1]
            insertion = d + 1, s, missing, extra + 1
            updated.append(min(diagonal, deletion, insertion, key=lambda item: item[0]))
        row = updated
    edits, substitutions, deletions, insertions = row[-1]
    return Counter(words=len(reference), edits=edits, substitutions=substitutions,
                   deletions=deletions, insertions=insertions)
