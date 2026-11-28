import numpy as np
import pytest

from companion.audio import SAMPLE_RATE, VAD_FRAME, Segmenter, StreamingVAD


def pcm(seconds, amplitude):
    samples = np.full(int(seconds * SAMPLE_RATE), amplitude, dtype="<i2")
    return samples.tobytes()

def detector(frame):
    return 0.9 if float(np.max(np.abs(frame))) > 0.02 else 0.05


def segmenter(**kwargs):
    return Segmenter(detector=detector, **kwargs)


def test_silence_never_produces_caption():
    segmenter = Segmenter(detector=detector)
    for _ in range(40):
        assert segmenter.feed(pcm(0.25, 0)) == []
    assert segmenter.flush() is None
    assert len(segmenter.preroll) <= 4800


def test_phrase_waits_for_pause_and_preserves_preroll():
    segmenter = Segmenter(detector=detector)
    segmenter.feed(pcm(0.5, 0))
    for _ in range(4):
        assert segmenter.feed(pcm(0.25, 1000)) == []
    result = []
    for _ in range(3):
        result.extend(segmenter.feed(pcm(0.25, 0)))
    assert len(result) == 1
    assert result[0].start == pytest.approx(0.2, abs=0.032)
    assert result[0].end == pytest.approx(2.05, abs=0.064)
    assert result[0].final is True


def test_continuous_speech_is_bounded_to_eight_seconds():
    segmenter = Segmenter(detector=detector)
    result = []
    for _ in range(40):
        result.extend(segmenter.feed(pcm(0.25, 1000)))
    assert len(result) == 1
    assert len(result[0].audio) == SAMPLE_RATE * 8
    tail = segmenter.flush()
    assert tail is not None
    assert len(tail.audio) == SAMPLE_RATE * 2
    assert tail.start == 8


@pytest.mark.parametrize("data", [b"", b"x", bytes(32002)])
def test_invalid_pcm_rejected(data):
    with pytest.raises(ValueError):
        segmenter().feed(data)


def test_loud_non_speech_does_not_hold_short_phrase_for_eight_seconds():
    buffered = segmenter()
    results = []
    for _ in range(4):
        results.extend(buffered.feed(pcm(0.25, 1000)))
    for _ in range(3):
        results.extend(buffered.feed(pcm(0.25, 150)))
    assert len(results) == 1
    assert results[0].end < 1.65
    assert results[0].final


def test_preview_snapshots_are_cumulative_then_final_replaces_same_segment():
    buffered = segmenter(preview=True)
    results = []
    for _ in range(14):
        results.extend(buffered.feed(pcm(0.25, 1000)))
    final = buffered.flush()
    assert final is not None
    results.append(final)
    assert [result.final for result in results] == [False, False, True]
    assert [result.revision for result in results] == [1, 2, 3]
    assert {result.segment for result in results} == {1}
    assert [len(result.audio) for result in results] == sorted(len(result.audio) for result in results)
    assert len(final.audio) == 56000
    assert buffered.flush() is None


def test_stable_mode_never_emits_previews_and_short_speech_does_not_wait_for_preview_interval():
    stable = segmenter()
    assert stable.feed(pcm(0.75, 1000)) == []
    results = stable.feed(pcm(0.75, 0))
    assert len(results) == 1
    assert results[0].final
    assert results[0].end < 1.4


def test_transport_fragmentation_does_not_change_boundaries_or_drop_flush_tail():
    audio = pcm(0.75, 1000) + pcm(0.75, 0) + pcm(0.313, 1000)
    regular, fragmented = segmenter(), segmenter()
    first, second = [], []
    for offset in range(0, len(audio), 8000):
        first.extend(regular.feed(audio[offset:offset + 8000]))
    for offset in range(0, len(audio), 74):
        second.extend(fragmented.feed(audio[offset:offset + 74]))
    first.append(regular.flush())
    second.append(fragmented.flush())
    assert len(first) == len(second) == 2
    for a, b in zip(first, second):
        assert a is not None and b is not None
        assert (a.start, a.end, a.segment) == (b.start, b.end, b.segment)
        np.testing.assert_array_equal(a.audio, b.audio)
    assert first[-1].end == pytest.approx(len(audio) / 2 / SAMPLE_RATE)


def test_hysteresis_keeps_uncertain_syllable_inside_started_speech():
    probabilities = iter([0.7] * 6 + [0.4] * 20 + [0.1] * 18)
    buffered = Segmenter(detector=lambda _: next(probabilities))
    result = []
    for _ in range(44):
        result.extend(buffered.feed(pcm(VAD_FRAME / SAMPLE_RATE, 1000)))
    assert len(result) == 1
    assert result[0].end == pytest.approx(44 * VAD_FRAME / SAMPLE_RATE)


def test_bundled_streaming_vad_state_is_separate_per_session():
    first, second = StreamingVAD(), StreamingVAD()
    noise = np.random.default_rng(5).normal(0, 0.005, VAD_FRAME).astype(np.float32)
    silence = np.zeros(VAD_FRAME, dtype=np.float32)
    for _ in range(10):
        first(noise)
    assert second(silence) < 0.35
    assert not np.shares_memory(first.h, second.h)
    with pytest.raises(ValueError):
        first(np.zeros(20, dtype=np.float32))
