import argparse
import json
import sys
import time

from faster_whisper.audio import decode_audio

from companion.asr import Recognizer
from companion.translation import Translator


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Run real local GPU ASR + Ollama on a Japanese WAV.")
    parser.add_argument("audio")
    args = parser.parse_args()
    audio = decode_audio(args.audio)
    started = time.monotonic()
    recognizer = Recognizer()
    load_seconds = time.monotonic() - started
    started = time.monotonic()
    original = recognizer.transcribe(audio)
    asr_seconds = time.monotonic() - started
    if "ゲーム" not in original:
        raise RuntimeError(f"Japanese test phrase was not correctly recognized: {original}")
    translator = Translator()
    try:
        translator.check()
        started = time.monotonic()
        translated = translator.translate(original, [
            {"source": "ゲーム", "target": "遊戲", "mode": "translate"},
        ])
        translation_seconds = time.monotonic() - started
        if "遊戲" not in translated or "游戏" in translated:
            raise RuntimeError(f"Traditional Chinese/glossary test failed: {translated}")
    finally:
        translator.close()
    print(json.dumps({
        "original": original, "translation": translated, "audioSeconds": len(audio) / 16000,
        "modelLoadSeconds": round(load_seconds, 3), "asrSeconds": round(asr_seconds, 3),
        "translationSeconds": round(translation_seconds, 3),
        "processingRealTimeFactor": round((asr_seconds + translation_seconds) / (len(audio) / 16000), 3),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
