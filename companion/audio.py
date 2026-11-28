from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 16_000
VAD_FRAME = 512


class StreamingVAD:
    """Preserve Silero's recurrent state across incoming 32 ms audio frames."""

    def __init__(self) -> None:
        from faster_whisper.vad import get_vad_model

        self.model = get_vad_model().session
        if {item.name for item in self.model.get_inputs()} != {"input", "h", "c"}:
            raise RuntimeError("Unsupported bundled Silero VAD model. Reinstall companion dependencies.")
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros_like(self.h)
        self.context = np.zeros(64, dtype=np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        if frame.shape != (VAD_FRAME,):
            raise ValueError("Streaming VAD requires exactly 512 mono samples.")
        inputs = np.concatenate((self.context, frame))[None, :]
        probabilities, self.h, self.c = self.model.run(
            None, {"input": inputs, "h": self.h, "c": self.c},
        )
        self.context = frame[-64:].copy()
        probability = float(probabilities[0])
        if not np.isfinite(probability) or not 0 <= probability <= 1:
            raise RuntimeError("Silero VAD returned an invalid speech probability.")
        return probability


@dataclass
class Utterance:
    audio: np.ndarray
    start: float
    end: float
    segment: int = 1
    revision: int = 1
    final: bool = True
    speech_end: float = 0.0


class Segmenter:
    """Speech-aware phrase buffering with cumulative, replaceable preview snapshots."""

    def __init__(
        self, detector: Callable[[np.ndarray], float] | None = None,
        silence_seconds: float = 0.55, max_seconds: float = 8.0,
        preview: bool = False, preview_seconds: float = 1.5,
    ) -> None:
        self.detector = detector if detector is not None else StreamingVAD()
        self.silence_limit = int(silence_seconds * SAMPLE_RATE)
        self.max_samples = int(max_seconds * SAMPLE_RATE)
        self.preroll_limit = int(0.3 * SAMPLE_RATE)
        self.preview_interval = int(preview_seconds * SAMPLE_RATE) if preview else None
        self.next_preview = 0
        self.min_speech_samples = int(0.16 * SAMPLE_RATE)
        self.pending = np.empty(0, dtype=np.float32)
        self.cursor = 0
        self.preroll = np.empty(0, dtype=np.float32)
        self.parts: list[np.ndarray] = []
        self.length = 0
        self.silent = 0
        self.speech_samples = 0
        self.start_sample = 0
        self.last_speech_sample = 0
        self.segment = 0
        self.revision = 0

    def feed(self, pcm: bytes) -> list[Utterance]:
        if len(pcm) == 0 or len(pcm) % 2 or len(pcm) > SAMPLE_RATE * 2:
            raise ValueError("Audio must contain a positive duration up to 1 second of PCM16 at 16 kHz.")
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        samples = np.concatenate((self.pending, samples))
        result: list[Utterance] = []
        complete = len(samples) // VAD_FRAME * VAD_FRAME
        for offset in range(0, complete, VAD_FRAME):
            result.extend(self.frame(samples[offset:offset + VAD_FRAME]))
        self.pending = samples[complete:].copy()
        return result

    def frame(self, frame: np.ndarray, count: int = VAD_FRAME, preview: bool = True) -> list[Utterance]:
        probability = self.detector(frame)
        # Hysteresis prevents uncertain speech transitions from clipping quiet syllables.
        voiced = probability >= (0.35 if self.parts else 0.5)
        audio = frame[:count]
        if not self.parts and voiced:
            self.segment += 1
            self.revision = 0
            self.start_sample = self.cursor - len(self.preroll)
            self.parts = [self.preroll] if len(self.preroll) else []
            self.length = len(self.preroll)
            self.next_preview = self.length + (self.preview_interval or 0)
            self.preroll = np.empty(0, dtype=np.float32)
        result = []
        if self.parts or voiced:
            self.parts.append(audio.copy())
            self.length += count
            self.speech_samples += count if voiced else 0
            if voiced:
                self.last_speech_sample = self.cursor + count
            self.silent = 0 if voiced else self.silent + count
            if self.silent >= self.silence_limit or self.length >= self.max_samples:
                final = self.finish()
                if final is not None:
                    result.append(final)
            elif (preview and self.preview_interval and voiced and self.length >= self.next_preview
                  and self.speech_samples >= self.min_speech_samples):
                result.append(self.snapshot(final=False))
                self.next_preview = self.length + self.preview_interval
        else:
            self.preroll = np.concatenate((self.preroll, audio))[-self.preroll_limit:]
        self.cursor += count
        return result

    def snapshot(self, final: bool) -> Utterance:
        samples = np.concatenate(self.parts)
        self.revision += 1
        return Utterance(
            samples, self.start_sample / SAMPLE_RATE,
            (self.start_sample + len(samples)) / SAMPLE_RATE,
            self.segment, self.revision, final,
            self.last_speech_sample / SAMPLE_RATE,
        )

    def finish(self) -> Utterance | None:
        utterance = (
            self.snapshot(final=True)
            if self.parts and self.speech_samples >= self.min_speech_samples else None
        )
        self.parts = []
        self.length = 0
        self.silent = 0
        self.speech_samples = 0
        self.preroll = np.empty(0, dtype=np.float32)
        return utterance

    def flush(self) -> Utterance | None:
        if len(self.pending):
            count = len(self.pending)
            padded = np.pad(self.pending, (0, VAD_FRAME - count))
            self.pending = np.empty(0, dtype=np.float32)
            result = self.frame(padded, count=count, preview=False)
            if result:
                return result[-1]
        return self.finish()
