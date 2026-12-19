"""Probability-input port of ufal/whisper_streaming's Silero VADIterator.

Source: silero_vad_iterator.py at 6da90b44b7e50d79695e68166d2a2c7609c75abb.
It derives from snakers4/silero-vad at 94811cbe1207ec24bc0f5370b895364b8934936f.
The host owns the ONNX inference state. All coordinates are integer samples.
"""


class VADIterator:
    def __init__(self, threshold, negative_threshold, min_silence_samples, speech_pad_samples):
        self.threshold = threshold
        self.negative_threshold = negative_threshold
        self.min_silence_samples = min_silence_samples
        self.speech_pad_samples = speech_pad_samples
        self.triggered = False
        self.temp_end = 0
        self._ambiguous_samples = 0
        self.current_sample = 0

    def __call__(self, speech_prob, window_size_samples):
        self.current_sample += window_size_samples
        if self.temp_end and speech_prob >= self.negative_threshold:
            # A single uncertain frame late in a quiet gap need not restart
            # the silence timer. Count only ambiguous audio across the gap,
            # so sustained soft speech cannot be cut at an old pause.
            self._ambiguous_samples += window_size_samples
            tolerance = min(self.speech_pad_samples, self.min_silence_samples)
            if speech_prob >= self.threshold or self._ambiguous_samples > tolerance:
                self.temp_end = 0
        if speech_prob >= self.threshold and not self.triggered:
            self.triggered = True
            return {"start": max(0, self.current_sample - self.speech_pad_samples - window_size_samples)}
        if speech_prob < self.negative_threshold and self.triggered:
            if not self.temp_end:
                self.temp_end = self.current_sample
                self._ambiguous_samples = 0
            if self.current_sample - self.temp_end < self.min_silence_samples:
                return None
            speech_end = self.temp_end + self.speech_pad_samples - window_size_samples
            self.temp_end = 0
            self.triggered = False
            return {"end": int(speech_end)}
        return None
