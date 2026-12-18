"""Local English voice recognition policy, with scripted Whisper models."""

import asyncio
import sys
import types
from types import SimpleNamespace

import numpy as np
import pytest

from openskydive.audio.fast_english import FastEnglish
from openskydive.audio.voice import UnclearSpeech


class FakeWhisper:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def transcribe(self, samples, **kwargs):
        self.calls.append((samples, kwargs))
        return self.script.pop(0), None


def segment(text, score=-0.1, silence=0.0):
    return SimpleNamespace(text=text, avg_logprob=score, no_speech_prob=silence)


def test_load_checks_model_files_and_uses_cpu_local_model(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="missing local English model"):
        FastEnglish._load(tmp_path)
    (tmp_path / "model.bin").touch()
    (tmp_path / "tokenizer.json").touch()
    calls = []
    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=lambda *args, **kwargs: calls.append((args, kwargs)) or "model"),
    )
    assert FastEnglish._load(tmp_path) == "model"
    assert calls == [
        ((str(tmp_path),), {"device": "cpu", "compute_type": "int8", "cpu_threads": 6, "local_files_only": True})
    ]


def test_recognize_rejects_silence_and_preserves_whole_utterance():
    empty = FakeWhisper([iter(())])
    assert FastEnglish._recognize(empty, np.zeros(10), 1) == ("", float("-inf"))
    silence = FakeWhisper([[segment("hello", silence=0.8)]])
    assert FastEnglish._recognize(silence, np.zeros(10), 1) == ("", float("-inf"))
    speech = FakeWhisper([[segment(" open", -0.2), segment(" files ", -0.4)]])
    assert FastEnglish._recognize(speech, np.zeros(10), 3) == ("open files", -0.4)
    assert speech.calls[0][1]["initial_prompt"] is None


def recognizer(script):
    instance = FastEnglish.__new__(FastEnglish)
    instance.model = FakeWhisper([])
    instance.review = FakeWhisper([])
    results = iter(script)
    calls = []

    def recognize(_model, samples, beam):
        calls.append((samples, beam))
        return next(results)

    instance._recognize = recognize
    return instance, calls


def test_decode_rechecks_communication_and_returns_reviewed_text():
    voice, calls = recognizer([("send a text", -0.1), ("send a text", -0.2)])
    pcm = np.full(1600, 100, dtype="<i2").tobytes()
    assert voice._decode(pcm, 16000) == "send a text"
    assert [beam for _, beam in calls] == [1, 3]


@pytest.mark.parametrize("review", [("", -1.0), ("maybe", -0.9)])
def test_decode_refuses_unclear_reviewed_utterance(review):
    voice, _ = recognizer([("email Sam", -0.1), review])
    with pytest.raises(UnclearSpeech):
        voice._decode(np.full(1600, 100, dtype="<i2").tobytes(), 16000)


def test_decode_rechecks_low_confidence_and_skips_empty_audio():
    voice, calls = recognizer([("open browser", -0.8), ("open browser", -0.2)])
    assert voice._decode(b"\x00", 16000) == ""
    assert voice._decode(np.full(1600, 100, dtype="<i2").tobytes(), 16000) == "open browser"
    assert [beam for _, beam in calls] == [1, 3]


def test_decode_returns_empty_when_initial_recognition_is_silent():
    voice, calls = recognizer([("", float("-inf"))])
    assert voice._decode(np.zeros(1600, dtype="<i2").tobytes(), 16000) == ""
    assert [beam for _, beam in calls] == [1]


def test_async_transcribe_records_latency(monkeypatch):
    voice = FastEnglish.__new__(FastEnglish)
    voice._decode = lambda pcm, rate: f"{len(pcm)} bytes at {rate}"
    assert asyncio.run(voice.transcribe(b"abc", 16000)) == "3 bytes at 16000"
    assert voice.last_ms >= 0
