import argparse
import json

import numpy as np
from faster_whisper.audio import decode_audio

from companion.audio import SAMPLE_RATE, Segmenter


def game_background(length: int) -> np.ndarray:
    time = np.arange(length, dtype=np.float32) / SAMPLE_RATE
    background = (
        0.018 * np.sin(2 * np.pi * 220 * time)
        + 0.008 * np.sin(2 * np.pi * 330 * time)
        + 0.005 * np.sin(2 * np.pi * 440 * time)
    ) * (0.8 + 0.2 * np.sin(2 * np.pi * 0.7 * time))
    rng = np.random.default_rng(7)
    for offset in range(0, length, SAMPLE_RATE):
        count = min(1280, length - offset)
        background[offset:offset + count] += (
            rng.normal(0, 0.05, count) * np.exp(-np.arange(count) / 300)
        )
    return background.astype(np.float32)


def mixed_game_audio(speech: np.ndarray) -> np.ndarray:
    lead = SAMPLE_RATE // 2
    length = lead + len(speech) + SAMPLE_RATE * 3
    audio = game_background(length)
    audio[lead:lead + len(speech)] += speech
    return np.clip(audio, -1, 1)


def collect(audio: np.ndarray, preview: bool = False) -> list[dict]:
    segmenter = Segmenter(preview=preview)
    results = []
    for offset in range(0, len(audio), 4000):
        samples = audio[offset:offset + 4000]
        pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        for utterance in segmenter.feed(pcm):
            results.append({
                "segment": utterance.segment, "revision": utterance.revision, "final": utterance.final,
                "start": round(utterance.start, 3), "end": round(utterance.end, 3),
                "speechEnd": round(utterance.speech_end, 3),
                "emittedAt": round((offset + len(samples)) / SAMPLE_RATE, 3),
            })
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure streaming speech end detection over synthetic game noise.")
    parser.add_argument("audio")
    args = parser.parse_args()
    speech = decode_audio(args.audio)
    mixed = mixed_game_audio(speech)
    background = game_background(len(mixed))
    noise_rms = float(np.sqrt(np.mean(background ** 2)))
    if noise_rms <= 0.003:
        raise RuntimeError("Noise fixture must exceed the previous volume gate.")
    noise_only = collect(background)
    if noise_only:
        raise RuntimeError(f"Non-speech background incorrectly produced segments: {noise_only}")
    stable = collect(mixed)
    previews = collect(mixed, preview=True)
    if not stable or not any(not result["final"] for result in previews):
        raise RuntimeError("Missing speech segments or preview snapshots.")
    detection_delay = max(result["emittedAt"] - result["speechEnd"] for result in stable)
    if detection_delay > 1.0:
        raise RuntimeError(f"Speech end detection was delayed by {detection_delay:.3f}s over game noise.")
    if stable[0]["emittedAt"] >= stable[0]["start"] + 8:
        raise RuntimeError("First short phrase waited for the maximum duration instead of a speech pause.")
    print(json.dumps({
        "noiseRms": round(noise_rms, 4), "noiseOnlySegments": len(noise_only),
        "speechEndDetectionDelaySeconds": round(detection_delay, 3),
        "stableSegments": stable, "previewSnapshots": previews,
    }, indent=2))


if __name__ == "__main__":
    main()
