import threading

import numpy as np
import pytest

from companion.audio import Segmenter, Utterance
from companion.host import Host, Session


class Events:
    def __init__(self):
        self.messages = []

    def send(self, message):
        self.messages.append(message)


class FakeASR:
    def transcribe(self, audio, language="ja"):
        return "今日はゲームをします。"


class FakeTranslator:
    def __init__(self):
        self.commits = []

    def check(self):
        pass

    def translate(self, text, glossary, *, commit=True, timeout=90, source_language="ja"):
        self.commits.append(commit)
        return "今天要玩遊戲。"

    def close(self):
        pass


@pytest.mark.parametrize("fails", [False, True])
def test_model_listing_never_loads_asr_or_changes_active_session(monkeypatch, fails):
    closed = []

    class ModelList(FakeTranslator):
        def list_models(self):
            if fails:
                raise RuntimeError("Ollama unavailable")
            return ["custom:latest"]

        def close(self):
            closed.append(True)

    monkeypatch.setattr("companion.host.Translator", ModelList)
    writer = Events()
    host = Host(writer)
    session = Session("active", [], accepting=True)
    host.session = session
    try:
        host.handle({"type": "listModels"})
        assert host.recognizer is None
        assert host.session is session and session.accepting
        assert closed == [True]
        if fails:
            assert writer.messages[0]["type"] == "error"
            assert writer.messages[0]["message"] == "Ollama unavailable"
        else:
            assert writer.messages == [{"type": "models", "models": ["custom:latest"]}]
    finally:
        host.close()


def test_original_emitted_before_translation_and_stop_flushes_tail():
    writer = Events()
    host = Host(writer)
    host.recognizer = FakeASR()
    session = Session("one", [], translator=FakeTranslator(), ready=True, accepting=True)
    host.session = session
    host.audio({"sessionId": "wrong", "pcm": "invalid"})
    host.enqueue(session, Utterance(np.ones(16000, dtype=np.float32), 0, 1))
    host.stop({"sessionId": "one"})
    host.executor.submit(lambda: None).result(timeout=5)
    assert [event["type"] for event in writer.messages] == ["caption", "translation", "stopped"]
    assert writer.messages[0]["translation"] == ""
    assert writer.messages[1]["translation"] == "今天要玩遊戲。"
    host.close()


def test_cancelled_session_cannot_emit_old_results():
    writer = Events()
    host = Host(writer)
    session = Session("old", [], cancelled=True, translator=FakeTranslator())
    host.enqueue(session, Utterance(np.ones(16000), 0, 1))
    host.executor.submit(lambda: None).result(timeout=5)
    assert not writer.messages
    host.close()


def test_queue_overload_is_visible_and_stops_accepting():
    writer = Events()
    host = Host(writer)
    gate = threading.Event()
    host.executor.submit(gate.wait)
    session = Session("one", [], translator=FakeTranslator(), accepting=True)
    for segment in range(1, 4):
        host.enqueue(session, Utterance(np.ones(16000), 0, 1, segment=segment))
    host.enqueue(session, Utterance(np.ones(16000), 0, 1))
    assert writer.messages[-1]["phase"] == "backpressure"
    assert not session.accepting
    session.cancelled = True
    gate.set()
    host.close()


def test_stop_during_initialization_does_not_reenable_capture():
    writer = Events()
    host = Host(writer)
    host.recognizer = FakeASR()
    session = Session("one", [], translator=FakeTranslator(), stopping=True)
    host.initialize(session)
    assert not session.accepting
    assert not any(event["type"] == "ready" for event in writer.messages)
    host.close()


def drain(host):
    for _ in range(2):
        host.executor.submit(lambda: None).result(timeout=5)


def test_previews_translate_without_committing_and_final_keeps_same_id():
    writer = Events()
    host = Host(writer)
    host.recognizer = FakeASR()
    translator = FakeTranslator()
    session = Session("one", [], translator=translator, mode="preview")
    host.enqueue(session, Utterance(np.ones(24000), 0, 1.5, revision=1, final=False))
    drain(host)
    host.enqueue(session, Utterance(np.ones(48000), 0, 3, revision=2, final=True))
    drain(host)
    assert translator.commits == [False, True]
    assert {event["id"] for event in writer.messages} == {"one:1"}
    assert [event["final"] for event in writer.messages] == [False, False, True, True]
    assert [event["revision"] for event in writer.messages] == [1, 1, 2, 2]
    host.close()


def test_preview_queue_coalesces_instead_of_accumulating():
    writer = Events()
    host = Host(writer)
    host.recognizer = FakeASR()
    gate = threading.Event()
    host.executor.submit(gate.wait)
    session = Session("one", [], translator=FakeTranslator(), mode="preview")
    for revision in range(1, 21):
        host.enqueue(session, Utterance(np.ones(24000), 0, 1.5, revision=revision, final=False))
    assert host.pending_preview[1].revision == 20
    assert host.final_count == 0
    gate.set()
    drain(host)
    assert [event["revision"] for event in writer.messages] == [20, 20]
    host.close()


def test_final_has_priority_over_queued_preview():
    writer = Events()
    host = Host(writer)
    host.recognizer = FakeASR()
    gate = threading.Event()
    host.executor.submit(gate.wait)
    session = Session("one", [], translator=FakeTranslator(), mode="preview")
    host.enqueue(session, Utterance(np.ones(24000), 0, 1.5, final=False))
    host.enqueue(session, Utterance(np.ones(32000), 0, 2, revision=2))
    gate.set()
    drain(host)
    assert [event["final"] for event in writer.messages] == [True, True]
    host.close()


def test_inflight_preview_translation_cannot_overwrite_closed_utterance():
    started, release = threading.Event(), threading.Event()

    class BlockingTranslator(FakeTranslator):
        def translate(self, text, glossary, *, commit=True, timeout=90, source_language="ja"):
            if not commit:
                started.set()
                assert release.wait(timeout=5)
            return super().translate(text, glossary, commit=commit, timeout=timeout, source_language=source_language)

    writer = Events()
    host = Host(writer)
    host.recognizer = FakeASR()
    session = Session("one", [], translator=BlockingTranslator(), mode="preview")
    host.enqueue(session, Utterance(np.ones(24000), 0, 1.5, final=False))
    assert started.wait(timeout=5)
    host.enqueue(session, Utterance(np.ones(32000), 0, 2, revision=2))
    release.set()
    drain(host)
    assert [(event["type"], event["final"]) for event in writer.messages] == [
        ("caption", False), ("caption", True), ("translation", True),
    ]
    host.close()


def test_empty_final_discards_preview_instead_of_promoting_unconfirmed_text():
    class EmptyASR:
        def transcribe(self, audio, language="ja"):
            return ""

    writer = Events()
    host = Host(writer)
    host.recognizer = EmptyASR()
    session = Session("one", [], translator=FakeTranslator(), mode="preview")
    host.enqueue(session, Utterance(np.ones(32000), 0, 2, revision=2))
    drain(host)
    assert len(writer.messages) == 1
    assert writer.messages[0]["type"] == "discard"
    assert session.translator.commits == []
    host.close()


def test_stop_flushes_pending_audio_as_final_and_removes_pending_preview():
    writer = Events()
    host = Host(writer)
    host.recognizer = FakeASR()
    buffered = Segmenter(detector=lambda _: 0.9, preview=True)
    session = Session("one", [], segmenter=buffered, translator=FakeTranslator(),
                      mode="preview", ready=True, accepting=True)
    host.session = session
    gate = threading.Event()
    host.executor.submit(gate.wait)
    for _ in range(7):
        for utterance in buffered.feed(np.ones(4000, dtype="<i2").tobytes()):
            host.enqueue(session, utterance)
    host.stop({"sessionId": "one"})
    assert host.pending_preview is None
    gate.set()
    drain(host)
    assert [event["type"] for event in writer.messages] == ["caption", "translation", "stopped"]
    assert writer.messages[0]["final"]
    assert writer.messages[0]["end"] == 1.75
    host.close()


def test_unknown_mode_is_not_silently_accepted():
    host = Host(Events())
    try:
        with pytest.raises(ValueError, match="mode"):
            host.start({"sessionId": "one", "subtitleMode": "bad"})
    finally:
        host.close()


@pytest.mark.parametrize("final", [False, True])
def test_glossary_is_only_sent_to_translation_not_speech_recognition(final):
    class AudioOnlyASR:
        def transcribe(self, audio, language="ja"):
            return "そこに移動する"

    class GlossaryTranslator(FakeTranslator):
        def translate(self, text, glossary, *, commit=True, timeout=90, source_language="ja"):
            assert text == "そこに移動する"
            assert glossary == rules
            return super().translate(text, glossary, commit=commit, timeout=timeout, source_language=source_language)

    rules = [
        {"source": "テストスーパーチャット", "target": "Test SuperChat", "mode": "translate"},
        {"source": "架空の名前", "target": "", "mode": "preserve"},
    ]
    writer = Events()
    host = Host(writer)
    host.recognizer = AudioOnlyASR()
    session = Session("one", rules, translator=GlossaryTranslator(), mode="preview")
    try:
        host.enqueue(session, Utterance(np.ones(32000), 0, 2, final=final))
        drain(host)
        assert [event["type"] for event in writer.messages] == ["caption", "translation"]
        assert writer.messages[0]["original"] == "そこに移動する"
    finally:
        host.close()


@pytest.mark.parametrize("mode", ["stable", "preview"])
@pytest.mark.parametrize("language", ["ja", "en", "auto"])
def test_source_language_reaches_asr_translation_and_caption_events(language, mode):
    detected = []
    expected = "en" if language == "auto" else language

    class ASR:
        def detect_language(self, audio):
            detected.append(True)
            return "en"

        def transcribe(self, audio, language="ja"):
            assert language == expected
            return "Let's play a game."

    class Translation(FakeTranslator):
        def translate(self, text, glossary, *, commit=True, timeout=90, source_language="ja"):
            assert source_language == expected
            assert commit == (mode == "stable")
            return "來玩遊戲吧。"

    writer = Events()
    host = Host(writer)
    host.recognizer = ASR()
    session = Session("one", [], translator=Translation(), mode=mode, language=language)
    try:
        host.enqueue(session, Utterance(np.ones(32000), 0, 2, final=mode == "stable"))
        drain(host)
        assert [event["type"] for event in writer.messages] == ["caption", "translation"]
        assert all(event["sourceLanguage"] == expected for event in writer.messages)
        assert bool(detected) == (language == "auto")
    finally:
        host.close()


def test_unknown_source_language_is_rejected_before_initialization():
    host = Host(Events())
    try:
        with pytest.raises(ValueError, match="source language"):
            host.start({"sessionId": "one", "sourceLanguage": "fr"})
        assert host.session is None
    finally:
        host.close()


def test_auto_language_is_redetected_on_each_preview_revision_and_next_utterance():
    languages = iter(["en", "ja", "en"])

    class ASR:
        def detect_language(self, audio):
            return next(languages)

        def transcribe(self, audio, language="ja"):
            return "Hello." if language == "en" else "こんにちは。"

    class Translation(FakeTranslator):
        def translate(self, text, glossary, *, commit=True, timeout=90, source_language="ja"):
            assert text == ("Hello." if source_language == "en" else "こんにちは。")
            return "你好。"

    writer = Events()
    host = Host(writer)
    host.recognizer = ASR()
    session = Session("one", [], translator=Translation(), language="auto", mode="preview")
    try:
        for segment, revision, final in [(1, 1, False), (1, 2, True), (2, 1, True)]:
            host.enqueue(session, Utterance(np.ones(32000), 0, 2, segment=segment,
                                           revision=revision, final=final))
            drain(host)
        captions = [event for event in writer.messages if event["type"] == "caption"]
        assert [event["sourceLanguage"] for event in captions] == ["en", "ja", "en"]
        assert captions[0]["id"] == captions[1]["id"]
        assert captions[2]["id"] != captions[1]["id"]
    finally:
        host.close()


@pytest.mark.parametrize("final", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("text", ["ご視聴ありがとうございました。", "次回予告。"])
def test_closing_phrase_filter_applies_before_caption_and_translation(final, enabled, text):
    class ClosingASR(FakeASR):
        def transcribe(self, audio, language="ja"):
            return text

    writer = Events()
    host = Host(writer)
    host.recognizer = ClosingASR()
    translator = FakeTranslator()
    session = Session("one", [], translator=translator, mode="preview", filter_thank_you=enabled)
    try:
        host.enqueue(session, Utterance(np.ones(32000), 0, 2, final=final))
        drain(host)
        expected = (["discard"] if final else []) if enabled else ["caption", "translation"]
        assert [event["type"] for event in writer.messages] == expected
        assert translator.commits == ([] if enabled else [final])
    finally:
        host.close()


def test_filtered_final_discards_previous_nonfiltered_preview():
    texts = iter(["ご視聴", "ご視聴ありがとうございました"])

    class ASR(FakeASR):
        def transcribe(self, audio, language="ja"):
            return next(texts)

    writer = Events()
    host = Host(writer)
    host.recognizer = ASR()
    translator = FakeTranslator()
    session = Session("one", [], translator=translator, mode="preview", filter_thank_you=True)
    try:
        host.enqueue(session, Utterance(np.ones(24000), 0, 1.5, final=False))
        drain(host)
        host.enqueue(session, Utterance(np.ones(32000), 0, 2, revision=2))
        drain(host)
        assert [event["type"] for event in writer.messages] == ["caption", "translation", "discard"]
        assert writer.messages[0]["id"] == writer.messages[-1]["id"]
        assert translator.commits == [False]
    finally:
        host.close()


@pytest.mark.parametrize("enabled", [None, True, False])
def test_start_restores_closing_filter_setting_and_defaults_to_enabled(monkeypatch, enabled):
    monkeypatch.setattr("companion.host.Translator", lambda model: FakeTranslator())
    writer = Events()
    host = Host(writer)
    host.recognizer = FakeASR()
    message = {"sessionId": "one"}
    if enabled is not None:
        message["filterThankYou"] = enabled
    try:
        host.start(message)
        drain(host)
        assert host.session.filter_thank_you is (enabled if enabled is not None else True)
        assert [event["type"] for event in writer.messages] == ["status", "ready"]
    finally:
        host.close()


def test_invalid_closing_filter_setting_is_rejected():
    host = Host(Events())
    try:
        with pytest.raises(ValueError, match="filter setting"):
            host.start({"sessionId": "one", "filterThankYou": "false"})
        assert host.session is None
    finally:
        host.close()
