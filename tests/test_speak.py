import asyncio
import io
import threading
import time

import pytest

from openskydive.audio.speak import (
    Speaker,
    SpeakingPrinter,
    make_speaker,
    muted_while,
    result_phrase,
    spoken_text,
)
from openskydive.cli import build_parser
from openskydive.clock import SessionClock


def test_only_questions_problems_and_short_results_are_spoken():
    assert spoken_text('say: "Which file do you mean?"') == "Which file do you mean?"
    assert spoken_text('say: "Opening Chrome"') is None
    assert spoken_text("Result: done Opened the settings.") == "Opened the settings."
    assert spoken_text("Result: done ") == "Done."
    assert spoken_text("Result: error boom") == "Sorry, that didn't work."
    assert spoken_text("Result: timeout ") == "Sorry, I couldn't finish that."
    assert spoken_text("Result: asked ") is None and spoken_text("Result: stopped Esc") is None
    assert spoken_text("Confirm click 40 50? Press Y to allow or N to cancel (15 seconds).") == (
        "Press Y to allow, or N to cancel."
    )
    assert spoken_text("Missing details. Please say the complete search or message request.") == (
        "Please say the whole request."
    )
    quiet = (
        "turn 1: frame #3 age 120 ms",
        "cmd 1.1  click 40 50",
        "Planning: open mail",
        "Listening...",
        'Requested open "Notepad"',
        "Typed in Notepad.",
        "Ignored, did not sound like a command: that was a long meeting",
    )
    for log in quiet:
        assert spoken_text(log) is None, log


def test_result_phrase():
    assert result_phrase("done", "Sent.") == "Sent."
    assert result_phrase("done", None) == "Done."
    assert result_phrase("done", "Opened Notepad. Typed the list and saved it.") == "Opened Notepad."
    long = "Opened Notepad on the second display, typed the shopping list and saved it to the desktop."
    assert result_phrase("done", long) == "Done."
    assert result_phrase("max_turns") == result_phrase("unverified") == "Sorry, I couldn't finish that."
    assert result_phrase("asked") is None


def _recording_speaker(delay=0.0):
    heard = []

    def speak_one(text):
        time.sleep(delay)
        heard.append(text)

    return Speaker(speak_one, "test"), heard


def test_speaker_speaks_in_order_and_reports_while_busy(monkeypatch):
    monkeypatch.setattr("openskydive.audio.speak.MIC_TAIL_S", 0.0)
    speaker, heard = _recording_speaker(delay=0.05)
    speaker.say("one")
    speaker.say("  two \n words ")
    speaker.say("   ")
    assert speaker.speaking()
    speaker.close(wait_s=2)
    assert heard == ["one", "two words"]
    assert not speaker.speaking()


def test_a_failing_voice_never_stops_the_agent():
    calls = []

    def broken(text):
        calls.append(text)
        raise OSError("audio device gone")

    speaker = Speaker(broken, "test")
    speaker.say("a")
    speaker.say("b")
    speaker.close(wait_s=2)
    assert calls == ["a", "b"]


def test_speaking_printer_prints_everything_and_speaks_replies_once():
    speaker, heard = _recording_speaker()
    buf = io.StringIO()
    out = SpeakingPrinter(SessionClock(), speaker, buf)
    out("turn 1: frame #1")
    out('say: "Opening the browser"')
    out("Result: done It is merged.")
    out.finish("done", "It is merged.")
    out.speak(None)
    speaker.close(wait_s=2)
    assert heard == ["It is merged."]
    assert buf.getvalue().count("\n") == 3


def test_a_task_that_stops_to_ask_reads_the_question():
    speaker, heard = _recording_speaker()
    out = SpeakingPrinter(SessionClock(), speaker, io.StringIO())
    out('say: "Please sign in first, then tell me to continue."')
    out.finish("asked")
    speaker.close(wait_s=2)
    assert heard == ["Please sign in first, then tell me to continue."]


def test_microphone_is_silent_while_speaking():
    async def mic():
        for chunk in (b"\x01\x02", b"\x03\x04", b"\x05\x06"):
            yield chunk, 16000

    busy = iter([False, True, False])

    async def collect():
        return [c async for c, _ in muted_while(mic(), lambda: next(busy))]

    assert asyncio.run(collect()) == [b"\x01\x02", b"\x00\x00", b"\x05\x06"]


def test_system_voice_per_platform():
    found = {"spd-say": "/usr/bin/spd-say"}
    assert make_speaker("linux", which=found.get).name == "spd-say"
    assert make_speaker("linux", which={"espeak-ng": "/usr/bin/espeak-ng"}.get).name == "espeak-ng"
    assert make_speaker("darwin").name == "macOS say"
    with pytest.raises(RuntimeError, match="espeak-ng"):
        make_speaker("linux", which=lambda name: None)


def test_run_has_a_speak_option():
    assert build_parser().parse_args(["run", "--text", "x", "--speak"]).speak is True
    assert build_parser().parse_args(["run", "--text", "x"]).speak is False


@pytest.mark.skipif(not hasattr(threading, "get_native_id"), reason="needs threads")
def test_close_waits_for_queued_speech_then_returns():
    speaker, heard = _recording_speaker(delay=0.05)
    speaker.say("last words")
    started = time.monotonic()
    speaker.close(wait_s=2)
    assert heard == ["last words"] and time.monotonic() - started < 2
