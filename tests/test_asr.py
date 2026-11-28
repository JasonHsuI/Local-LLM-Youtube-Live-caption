from types import SimpleNamespace

import numpy as np
import pytest

from companion.asr import Recognizer, is_filtered_closing_phrase


def test_asr_does_not_prime_non_speech_with_glossary_and_keeps_vad_filters():
    class Model:
        def transcribe(self, audio, **options):
            assert options["initial_prompt"] is None
            assert options["condition_on_previous_text"] is False
            assert options["vad_filter"] is True
            assert options["word_timestamps"] is True
            assert options["hallucination_silence_threshold"] == 1.0
            return iter([
                SimpleNamespace(text="そこに移動する", no_speech_prob=0.1, avg_logprob=-0.3),
                SimpleNamespace(text="架空の名前", no_speech_prob=0.9, avg_logprob=-0.3),
                SimpleNamespace(text="テストスーパーチャット", no_speech_prob=0.1, avg_logprob=-1.5),
            ]), None

    recognizer = Recognizer.__new__(Recognizer)
    recognizer.model = Model()
    assert recognizer.transcribe(np.zeros(16000, dtype=np.float32)) == "そこに移動する"


def test_genuine_thank_you_phrase_is_not_blacklisted():
    class Model:
        def transcribe(self, audio, **options):
            return iter([
                SimpleNamespace(text="ご視聴ありがとうございました", no_speech_prob=0.05, avg_logprob=-0.2),
            ]), None

    recognizer = Recognizer.__new__(Recognizer)
    recognizer.model = Model()
    assert recognizer.transcribe(np.zeros(16000, dtype=np.float32)) == "ご視聴ありがとうございました"


@pytest.mark.parametrize("language", ["ja", "en"])
def test_manual_source_language_is_passed_to_whisper(language):
    class Model:
        def transcribe(self, audio, **options):
            assert options["language"] == language
            assert options["task"] == "transcribe"
            return iter([SimpleNamespace(
                text=" Hello, everyone.", no_speech_prob=0.1, avg_logprob=-0.3,
            )]), None

    recognizer = Recognizer.__new__(Recognizer)
    recognizer.model = Model()
    assert recognizer.transcribe(np.zeros(16000), language) == "Hello, everyone."


@pytest.mark.parametrize("probabilities,expected", [
    ([("en", 0.8), ("ja", 0.1)], "en"),
    ([("ja", 0.8), ("en", 0.1)], "ja"),
    ([("fr", 0.7), ("en", 0.2), ("ja", 0.1)], "en"),
])
def test_auto_detection_is_limited_to_japanese_and_english(probabilities, expected):
    class Model:
        def detect_language(self, *, audio):
            return "fr", 0.7, probabilities

    recognizer = Recognizer.__new__(Recognizer)
    recognizer.model = Model()
    assert recognizer.detect_language(np.zeros(16000)) == expected


def test_invalid_language_and_missing_probabilities_are_errors():
    recognizer = Recognizer.__new__(Recognizer)
    recognizer.model = SimpleNamespace(detect_language=lambda **kwargs: ("en", 0.9, [("en", 0.9)]))
    with pytest.raises(ValueError, match="language"):
        recognizer.transcribe(np.zeros(16000), "auto")
    with pytest.raises(RuntimeError, match="probabilities"):
        recognizer.detect_language(np.zeros(16000))


@pytest.mark.parametrize("text", [
    "ご視聴ありがとうございました",
    " ご視聴ありがとうございました。 ",
    "ご視聴ありがとうございました！",
    "ご視聴 ありがとうございました...",
    "ご視聴ありがとうございました\n",
    "次回予告",
    " 次回予告。 ",
    "次回 予告！",
])
def test_configured_filter_matches_only_standalone_closing_phrase(text):
    assert is_filtered_closing_phrase(text)


@pytest.mark.parametrize("text", [
    "", "ありがとうございました", "Thank you for watching.",
    "皆さん、ご視聴ありがとうございました。",
    "ご視聴ありがとうございました。また明日。",
    "次回予告を見ます。",
    "これは次回予告です。",
])
def test_configured_filter_does_not_remove_other_speech(text):
    assert not is_filtered_closing_phrase(text)
