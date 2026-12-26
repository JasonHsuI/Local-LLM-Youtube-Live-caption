import base64
import binascii
import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from companion.asr import Recognizer, is_filtered_closing_phrase
from companion.audio import Segmenter, Utterance
from companion.protocol import Writer, read_message
from companion.translation import DEFAULT_MODEL, Translator, validate_glossary

EXTENSION_ID = "lkpcfdojeppglfkcffphgpiapmgkmilo"
logger = logging.getLogger(__name__)


@dataclass
class Session:
    id: str
    glossary: list[dict[str, str]]
    segmenter: Segmenter | None = None
    translator: Translator | None = None
    mode: str = "stable"
    language: str = "ja"
    filter_thank_you: bool = True
    accepting: bool = False
    ready: bool = False
    cancelled: bool = False
    closed_segment: int = 0
    failed: bool = False
    stopping: bool = False
    started: float = field(default_factory=time.monotonic)


class Host:
    def __init__(self, writer: Writer) -> None:
        self.writer = writer
        self.session: Session | None = None
        self.recognizer: Recognizer | None = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="inference")
        self.slots = threading.BoundedSemaphore(3)
        self.lock = threading.RLock()
        self.final_count = 0
        self.pending_preview: tuple[Session, Utterance, list[dict[str, str]]] | None = None
        self.preview_scheduled = False

    def emit(self, session: Session, kind: str, **data: object) -> None:
        if not session.cancelled and not session.failed:
            self.writer.send({"type": kind, "sessionId": session.id, **data})

    def fail(self, session: Session, phase: str, exc: Exception) -> None:
        logger.error("%s failure", phase, exc_info=exc)
        session.accepting = False
        session.failed = True
        if not session.cancelled:
            self.writer.send({"type": "error", "sessionId": session.id, "phase": phase, "message": str(exc)})

    def start(self, message: dict) -> None:
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or not 1 <= len(session_id) <= 100:
            raise ValueError("Invalid session ID.")
        glossary = validate_glossary(message.get("glossary", []))
        mode = message.get("subtitleMode", "stable")
        if mode not in ("stable", "preview"):
            raise ValueError("Invalid subtitle mode.")
        language = message.get("sourceLanguage", "ja")
        if language not in ("ja", "en", "auto"):
            raise ValueError("Invalid source language.")
        filter_thank_you = message.get("filterThankYou", True)
        if not isinstance(filter_thank_you, bool):
            raise ValueError("Invalid closing phrase filter setting.")
        translator = Translator(message.get("model", DEFAULT_MODEL))
        if self.session:
            old = self.session
            old.cancelled = True
            old.accepting = False
            self.executor.submit(self.release, old)
        session = Session(session_id, glossary, translator=translator, mode=mode, language=language,
                          filter_thank_you=filter_thank_you)
        self.session = session
        self.emit(session, "status", message="正在檢查 Ollama 與載入 Whisper…")
        self.executor.submit(self.initialize, session)

    def initialize(self, session: Session) -> None:
        try:
            assert session.translator is not None
            session.translator.check()
            if self.recognizer is None:
                self.recognizer = Recognizer()
            session.segmenter = Segmenter(preview=session.mode == "preview")
            if not session.cancelled and not session.stopping:
                session.ready = True
                session.accepting = True
                self.emit(session, "ready", subtitleMode=session.mode, sourceLanguage=session.language)
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            self.fail(session, "startup", exc)
        except Exception as exc:
            # Third-party CUDA/model/HTTP libraries have heterogeneous exception types.
            self.fail(session, "startup", exc)

    def audio(self, message: dict) -> None:
        session = self.session
        if session is None or message.get("sessionId") != session.id or not session.accepting:
            return
        encoded = message.get("pcm")
        if not isinstance(encoded, str) or len(encoded) > 44_000:
            raise ValueError("Invalid audio payload.")
        try:
            pcm = base64.b64decode(encoded, validate=True)
        except binascii.Error as exc:
            raise ValueError("Invalid base64 audio.") from exc
        assert session.segmenter is not None
        try:
            for utterance in session.segmenter.feed(pcm):
                self.enqueue(session, utterance)
        except Exception as exc:
            self.fail(session, "vad", exc)

    def enqueue(self, session: Session, utterance: Utterance) -> None:
        glossary = list(session.glossary)
        with self.lock:
            if session.cancelled or session.failed:
                return
            if not utterance.final:
                if session.mode == "preview" and self.preview_current(session, utterance):
                    self.pending_preview = (session, utterance, glossary)
                    self.schedule_preview()
                return
            session.closed_segment = max(session.closed_segment, utterance.segment)
            if self.pending_preview and self.pending_preview[0] is session:
                if self.pending_preview[1].segment <= session.closed_segment:
                    self.pending_preview = None
            if not self.slots.acquire(blocking=False):
                self.fail(session, "backpressure", RuntimeError(
                    "辨識／翻譯速度落後直播，已停止以避免字幕無限延遲。請重試或換較小的 Ollama 模型。"
                ))
                return
            self.final_count += 1
            self.executor.submit(self.process_final, session, utterance, glossary)

    @staticmethod
    def preview_current(session: Session, utterance: Utterance) -> bool:
        return (not session.cancelled and not session.failed and not session.stopping
                and utterance.segment > session.closed_segment)

    def schedule_preview(self) -> None:
        if self.pending_preview and not self.preview_current(self.pending_preview[0], self.pending_preview[1]):
            self.pending_preview = None
        if self.pending_preview and not self.preview_scheduled and self.final_count == 0:
            self.preview_scheduled = True
            self.executor.submit(self.process_preview)

    def process_preview(self) -> None:
        with self.lock:
            job = self.pending_preview if self.final_count == 0 else None
            if job:
                self.pending_preview = None
        try:
            if job and self.preview_current(job[0], job[1]):
                self.process(*job)
        finally:
            with self.lock:
                self.preview_scheduled = False
                self.schedule_preview()

    def process_final(
        self, session: Session, utterance: Utterance, glossary: list[dict[str, str]],
    ) -> None:
        try:
            self.process(session, utterance, glossary)
        finally:
            self.slots.release()
            with self.lock:
                self.final_count -= 1
                self.schedule_preview()

    def process(
        self, session: Session, utterance: Utterance, glossary: list[dict[str, str]],
    ) -> None:
        try:
            if session.cancelled or session.failed:
                return
            if not utterance.final and not self.preview_current(session, utterance):
                return
            assert self.recognizer is not None and session.translator is not None
            started = time.monotonic()
            language = (self.recognizer.detect_language(utterance.audio)
                        if session.language == "auto" else session.language)
            text = self.recognizer.transcribe(utterance.audio, language=language)
            if session.filter_thank_you and is_filtered_closing_phrase(text):
                logger.info("Suppressed configured standalone closing phrase (segment %s).", utterance.segment)
                text = ""
            if session.cancelled or session.failed:
                return
            caption_id = f"{session.id}:{utterance.segment}"
            metadata = {
                "sequence": utterance.segment, "revision": utterance.revision, "final": utterance.final,
                "sourceLanguage": language,
            }
            if not text:
                if utterance.final:
                    self.emit(session, "discard", id=caption_id, **metadata)
                return
            if not utterance.final and not self.preview_current(session, utterance):
                return
            self.emit(session, "caption", id=caption_id, original=text, translation="",
                      start=utterance.start, end=utterance.end, **metadata)
            translated = session.translator.translate(
                text, glossary, commit=utterance.final, timeout=90 if utterance.final else 8,
                source_language=language,
            )
            if not utterance.final and not self.preview_current(session, utterance):
                return
            self.emit(session, "translation", id=caption_id, translation=translated,
                      processingSeconds=round(time.monotonic() - started, 3), **metadata)
        except Exception as exc:
            self.fail(session, "inference" if utterance.final else "preview", exc)

    @staticmethod
    def release(session: Session) -> None:
        if session.translator is not None:
            session.translator.close()

    def stop(self, message: dict) -> None:
        session = self.session
        if session is None or message.get("sessionId") != session.id:
            return
        if session.stopping:
            return
        session.stopping = True
        session.accepting = False
        with self.lock:
            if self.pending_preview and self.pending_preview[0] is session:
                self.pending_preview = None
        utterance = session.segmenter.flush() if session.segmenter is not None else None
        if utterance is not None and session.ready:
            self.enqueue(session, utterance)
        self.executor.submit(self.finish, session)

    def finish(self, session: Session) -> None:
        self.release(session)
        self.emit(session, "stopped")

    def handle(self, message: dict) -> None:
        command = message.get("type")
        if command == "start":
            self.start(message)
        elif command == "audio":
            self.audio(message)
        elif command == "stop":
            self.stop(message)
        elif command == "glossary":
            if self.session and message.get("sessionId") == self.session.id:
                self.session.glossary = validate_glossary(message.get("glossary"))
        elif command == "ping":
            self.writer.send({"type": "pong"})
        elif command == "listModels":
            translator = Translator()
            try:
                self.writer.send({"type": "models", "models": translator.list_models()})
            except Exception as exc:
                logger.exception("Cannot read local Ollama models")
                self.writer.send({"type": "error", "phase": "models", "message": str(exc)})
            finally:
                translator.close()
        else:
            raise ValueError(f"Unknown command: {command}")

    def close(self) -> None:
        with self.lock:
            if self.session:
                self.session.cancelled = True
                self.session.accepting = False
            self.pending_preview = None
        self.executor.shutdown(wait=True, cancel_futures=True)
        if self.session:
            self.release(self.session)


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    if len(sys.argv) < 2 or sys.argv[1] != f"chrome-extension://{EXTENSION_ID}/":
        logger.error("Unauthorized native messaging origin.")
        raise SystemExit(1)
    if os.name == "nt":
        import msvcrt

        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    writer = Writer(sys.stdout.buffer)
    host = Host(writer)
    try:
        while True:
            message = read_message(sys.stdin.buffer)
            try:
                host.handle(message)
            except (ValueError, KeyError, TypeError) as exc:
                logger.exception("Invalid native command")
                writer.send({"type": "error", "sessionId": message.get("sessionId"),
                             "phase": "protocol", "message": str(exc)})
    except EOFError:
        logger.info("Chrome disconnected; releasing companion.")
    except (ValueError, OSError) as exc:
        logger.exception("Native messaging transport failed: %s", exc)
    finally:
        host.close()


if __name__ == "__main__":
    main()
