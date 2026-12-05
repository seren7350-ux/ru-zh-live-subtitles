"""Verbatim GigaAM-v4 token timestamp and publication functions (MIT, e9bbf2e)."""


from dataclasses import dataclass
from typing import List, Optional


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class TranscriptionResult:
    text: str
    words: Optional[List[Word]] = None

    def __str__(self) -> str:
        return self.text


def tokens_to_transcription(tokenizer, token_ids, token_frames, frame_shift=None):
    """Decode tokens with optional word timestamps on the supplied frame grid."""
    return TranscriptionResult(
        text=tokenizer.decode(token_ids),
        words=(
            frames_to_words(tokenizer, token_ids, token_frames, frame_shift)
            if frame_shift is not None
            else None
        ),
    )


def frames_to_words(
    tokenizer,
    token_ids: List[int],
    token_frames: List[int],
    frame_shift: float,
) -> List[Word]:
    """
    Convert token-level frame indices to word-level timestamps.
    Groups tokens into words at word boundaries (space or sentencepiece '▁' prefix).
    """
    words: List[Word] = []
    current_chars: List[str] = []
    current_frames: List[int] = []

    def commit():
        if not current_chars:
            return
        text = "".join(current_chars).strip()
        if not text:
            current_chars.clear()
            current_frames.clear()
            return
        start = current_frames[0] * frame_shift
        end = (current_frames[-1] + 1) * frame_shift
        words.append(Word(text=text, start=start, end=end))
        current_chars.clear()
        current_frames.clear()

    for token_id, frame in zip(token_ids, token_frames):
        char = tokenizer.id_to_str(token_id)
        if char.startswith("▁"):
            commit()
            char = char[1:]
        elif char == " ":
            commit()
            continue
        current_chars.append(char)
        current_frames.append(frame)

    commit()
    return words


def _publish(self, tokenizer, state, final):
        count = len(state.tokens)
        if self.word_timestamps and not final:
            for index in range(count - 1, -1, -1):
                piece = tokenizer.id_to_str(state.tokens[index])
                if piece == " " or piece.startswith("▁"):
                    count = index + 1 if piece == " " else index
                    break
            else:
                count = 0
        result = tokens_to_transcription(
            tokenizer,
            state.tokens[:count],
            state.frames[:count],
            self._frame_ms / 1000 if self.word_timestamps else None,
        )
        if result.words is not None:
            result.words = result.words[state.published_words :]
            state.published_words += len(result.words)
            if final:
                for word in result.words:
                    word.end = min(word.end, self._samples / self.sample_rate)
        elif not final:
            result.text = result.text.rstrip("\ufffd")
        text = result.text
        result.text = text[len(state.published) :]
        state.published = text
        return result
