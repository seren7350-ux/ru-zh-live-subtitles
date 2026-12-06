"""Adapted from WhisperLiveKit audio_processor._queue_tokens_for_translation.

Revision 474284dedb3f068e33ecf3245abf1fd2cefe9923, Apache-2.0.
Local change: use the last closed prefix to select a one-line Russian preview.
GigaAM publishes newly recognised words. Acoustic endpoints still own final cues.
"""

from collections.abc import Sequence

PUNCTUATION_MARKS = frozenset(".!?。！？")


def active_sentence(words: Sequence[str]) -> str:
    # Keep the final word even when it ends a sentence, so a just-completed
    # sentence stays readable until the first word of the next sentence.
    start = 0
    for index in range(len(words) - 2, -1, -1):
        if any(char in PUNCTUATION_MARKS for char in words[index]):
            start = index + 1
            break
    return " ".join(words[start:]).strip()
