"""Russian WER normalization and edit distance used in the published comparisons."""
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
