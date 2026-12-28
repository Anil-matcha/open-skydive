"""Regression tests for PCM pre-roll across different chunk sizes."""

import unittest

from openskydive.audio.vad import EnergyVAD

RATE = 16000
VOICED = b"\x00\x20"


class TestEnergyVAD(unittest.TestCase):
    def test_preroll_uses_audio_duration_not_chunk_count(self):
        for chunk_ms in (5, 30):
            with self.subTest(chunk_ms=chunk_ms):
                vad = EnergyVAD(rate=RATE)
                samples = RATE * chunk_ms // 1000
                for _ in range(600 // chunk_ms):
                    self.assertEqual(vad.feed(bytes(2 * samples)), [])
                for _ in range(90 // chunk_ms - 1):
                    self.assertEqual(vad.feed(VOICED * samples), [])
                (start,) = vad.feed(VOICED * samples)
                self.assertEqual(start.kind, "start")
                (end,) = vad.flush()
                # Exactly 300 ms of pre-roll, including all 90 ms of speech.
                self.assertEqual(end.pcm, bytes(2 * RATE * 210 // 1000) + VOICED * (RATE * 90 // 1000))

    def test_long_start_threshold_keeps_the_whole_onset(self):
        vad = EnergyVAD(rate=RATE, start_ms=400)
        chunk = VOICED * (RATE * 20 // 1000)
        for _ in range(19):
            self.assertEqual(vad.feed(chunk), [])
        (start,) = vad.feed(chunk)
        self.assertEqual(start.kind, "start")
        (end,) = vad.flush()
        self.assertEqual(end.pcm, chunk * 20)

    def test_flush_does_not_carry_speech_into_next_utterance(self):
        vad = EnergyVAD(rate=RATE)
        first = VOICED * (RATE * 90 // 1000)
        self.assertEqual(vad.feed(first)[0].kind, "start")
        self.assertEqual(vad.flush()[0].pcm, first)
        chunk = b"\x00\x30" * (RATE * 30 // 1000)
        self.assertEqual(vad.feed(chunk), [])
        self.assertEqual(vad.feed(chunk), [])
        self.assertEqual(vad.feed(chunk)[0].kind, "start")
        self.assertEqual(vad.flush()[0].pcm, chunk * 3)

    def test_flush_discards_unconfirmed_onset(self):
        vad = EnergyVAD(rate=RATE)
        self.assertEqual(vad.feed(VOICED * (RATE * 60 // 1000)), [])
        self.assertEqual(vad.flush(), [])
        chunk = b"\x00\x30" * (RATE * 30 // 1000)
        self.assertEqual(vad.feed(chunk), [])
        self.assertEqual(vad.feed(chunk), [])
        self.assertEqual(vad.feed(chunk)[0].kind, "start")
        self.assertEqual(vad.flush()[0].pcm, chunk * 3)
