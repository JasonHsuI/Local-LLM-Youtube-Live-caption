import argparse
import json
import queue
import subprocess
import sys
import threading
import time

import numpy as np
from faster_whisper.audio import decode_audio

from companion.host import EXTENSION_ID
from companion.protocol import Writer, read_message


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Exercise the real framed native messaging ASR pipeline.")
    parser.add_argument("audio")
    parser.add_argument("--preview", action="store_true", help="Pace audio in real time and verify bilingual previews.")
    parser.add_argument("--language", choices=("ja", "en", "auto"), default="ja")
    args = parser.parse_args()
    audio = decode_audio(args.audio)
    audio = np.concatenate((audio, np.zeros(16000, dtype=np.float32)))
    process = subprocess.Popen(
        [sys.executable, "-u", "-m", "companion.host", f"chrome-extension://{EXTENSION_ID}/"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    assert process.stdin is not None and process.stdout is not None
    writer = Writer(process.stdin)
    events: queue.Queue[dict] = queue.Queue()

    def read() -> None:
        assert process.stdout is not None
        try:
            while True:
                events.put(read_message(process.stdout))
        except EOFError:
            events.put({"type": "eof"})
        except (ValueError, OSError) as exc:
            events.put({"type": "error", "message": str(exc)})

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    started = time.monotonic()
    received = []
    try:
        writer.send({
            "type": "start", "sessionId": "native-smoke",
            "subtitleMode": "preview" if args.preview else "stable",
            "sourceLanguage": args.language,
            "glossary": [
                {"source": "ゲーム", "target": "遊戲", "mode": "translate"},
                {"source": "game", "target": "遊戲", "mode": "translate"},
            ],
        })
        while True:
            event = events.get(timeout=120)
            if event["type"] in ("error", "eof"):
                raise RuntimeError(f"Native startup failed: {event}")
            if event["type"] == "ready":
                break
        import base64

        for offset in range(0, len(audio), 4000):
            pcm = (np.clip(audio[offset:offset + 4000], -1, 1) * 32767).astype("<i2").tobytes()
            writer.send({"type": "audio", "sessionId": "native-smoke",
                         "pcm": base64.b64encode(pcm).decode("ascii")})
            if args.preview:
                time.sleep(len(pcm) / 2 / 16000)
        writer.send({"type": "stop", "sessionId": "native-smoke"})
        while True:
            event = events.get(timeout=120)
            received.append(event)
            if event["type"] in ("error", "eof"):
                raise RuntimeError(f"Native inference failed: {event}")
            if event["type"] == "stopped":
                break
        originals = [item for item in received if item["type"] == "caption" and item["final"]]
        translations = [item for item in received if item["type"] == "translation" and item["final"]]
        if not originals or not translations:
            raise RuntimeError(f"Missing bilingual output: {received}")
        original = "".join(item["original"] for item in originals)
        translation = "".join(item["translation"] for item in translations)
        if not all(item.get("sourceLanguage") in ("ja", "en") for item in originals):
            raise RuntimeError(f"Missing detected source language: {received}")
        if args.language != "auto" and any(item["sourceLanguage"] != args.language for item in originals):
            raise RuntimeError(f"Incorrect manual source language: {received}")
        if not ("ゲーム" in original or "game" in original.lower()) or "遊戲" not in translation or "游戏" in translation:
            raise RuntimeError(f"Invalid original/Traditional Chinese result: {received}")
        previews = [item for item in received if item["type"] == "caption" and not item["final"]]
        preview_translations = [
            item for item in received if item["type"] == "translation" and not item["final"]
        ]
        if args.preview and (not previews or not preview_translations):
            raise RuntimeError(f"Missing real bilingual previews: {received}")
        for preview in previews:
            final = next((item for item in originals if item["id"] == preview["id"]), None)
            if final is None or final["revision"] <= preview["revision"]:
                raise RuntimeError(f"Preview did not receive a newer final replacement: {preview}")
        print(json.dumps({
            "nativeMessaging": "passed", "original": original, "translation": translation,
            "mode": "preview" if args.preview else "stable",
            "language": args.language, "detectedLanguages": [item["sourceLanguage"] for item in originals],
            "previewCaptions": len(previews), "previewTranslations": len(preview_translations),
            "elapsedSeconds": round(time.monotonic() - started, 3),
            "events": [item["type"] for item in received],
        }, ensure_ascii=False, indent=2))
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=10)
        process.stdout.close()
        reader.join(timeout=2)


if __name__ == "__main__":
    main()
