import os
import re
import sys
from pathlib import Path

import numpy as np

MODEL_DIR = Path(__file__).parent / "models" / "large-v3-turbo"
_dll_handles: list[object] = []


def is_filtered_closing_phrase(text: str) -> bool:
    return re.sub(r"[\s。、！？!?.,…]+", "", text) in {
        "ご視聴ありがとうございました", "次回予告",
    }


def prepare_cuda() -> None:
    if sys.platform != "win32":
        return
    import site

    directories = []
    for root in site.getsitepackages():
        nvidia = Path(root) / "nvidia"
        if nvidia.exists():
            directories.extend({p.parent for p in nvidia.rglob("*.dll")})
    if not directories:
        raise RuntimeError(
            "CUDA 12/cuDNN 9 DLLs are missing. Run scripts\\Install.ps1 again."
        )
    for directory in sorted(directories):
        _dll_handles.append(os.add_dll_directory(str(directory)))
    os.environ["PATH"] = os.pathsep.join(map(str, directories)) + os.pathsep + os.environ["PATH"]


class Recognizer:
    def __init__(self) -> None:
        if not MODEL_DIR.is_dir():
            raise FileNotFoundError(
                "Whisper model is missing. Run scripts\\Download-Model.ps1 first."
            )
        prepare_cuda()
        from faster_whisper import WhisperModel

        # Never download a model as a side effect of starting a capture session.
        self.model = WhisperModel(
            str(MODEL_DIR), device="cuda", compute_type="float16",
            local_files_only=True,
        )

    def detect_language(self, audio: np.ndarray) -> str:
        _, _, probabilities = self.model.detect_language(audio=audio)
        candidates = [(language, probability) for language, probability in probabilities
                      if language in ("ja", "en")]
        if len(candidates) != 2 or not all(np.isfinite(p) for _, p in candidates):
            raise RuntimeError("Whisper did not return valid Japanese/English language probabilities.")
        return max(candidates, key=lambda item: item[1])[0]

    def transcribe(self, audio: np.ndarray, language: str = "ja") -> str:
        if language not in ("ja", "en"):
            raise ValueError("Invalid ASR source language.")
        segments, _ = self.model.transcribe(
            audio, language=language, task="transcribe", beam_size=5,
            vad_filter=True, vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=False, initial_prompt=None,
            word_timestamps=True, hallucination_silence_threshold=1.0,
        )
        return "".join(
            segment.text for segment in segments
            if segment.no_speech_prob < 0.6 and segment.avg_logprob > -1.0
        ).strip()
