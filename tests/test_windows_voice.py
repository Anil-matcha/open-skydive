"""Exercise Windows voice routing without a microphone, desktop, or planner."""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from openskydive.act import windows
from openskydive.audio import windows_voice as voice
from openskydive.audio.fast_english import FastEnglish
from openskydive.audio.voice import UnclearSpeech, stt_failure_reason


def test_fragments():
    output = []
    prepare = voice.SpeechFragments(output.append)
    assert not prepare("Open")
    assert output and prepare("Calculator.") == "Open Calculator."
    assert not prepare("Open Notepad and")
    assert prepare("write hello") == "Open Notepad and write hello"
    assert not prepare("Search for")
    assert prepare("stop listening") == "stop listening"
    assert prepare("Open Calculator") == "Open Calculator"
    assert not prepare("Open")
    prepare.deadline = 0
    assert prepare("Calculator") == "Calculator"


def test_routing(monkeypatch):
    monkeypatch.setattr(voice, "focused_notepad", lambda: None)
    assert voice.local_plan("Write hello") is None
    assert voice.local_plan("open Notepad and write a poem") is None
    assert voice.local_plan("Open Chrome and search for tests") is None
    assert voice.local_plan("Start a timer") is None
    assert voice.local_plan("Please open Calculator.") == ['open "Calculator"']
    assert voice.local_plan("close Paint") == ['close "Paint"']
    assert voice.local_plan("stop playing") == ["press mediastop"]
    assert voice.local_plan("open") == []
    assert voice.launch_first("open Chrome and search for tests") == ("Chrome", "search for tests")
    assert voice.launch_first("open Chrome and actually cancel") is None
    assert voice.launch_first("close Paint") is None
    monkeypatch.setattr(voice, "focused_notepad", lambda: (10, 20))
    assert voice.local_plan('type "one and two"') == ['type "one and two"']


@pytest.fixture
def brain():
    return NS(
        gate=NS(check=AsyncMock(return_value=NS(action="allow"))),
        executor=NS(release_all=Mock(), execute=AsyncMock(return_value=NS(error=None))),
        interrupted=asyncio.Event(),
        killswitch=NS(stopped=False),
        decider=None,
        hints=[],
    )


def test_new_editor_only(monkeypatch, brain):
    windows_seen = iter([{1: 0}, {1: 0, 2: 7, 3: 0}])
    monkeypatch.setattr(voice, "notepad_editors", lambda: next(windows_seen))
    write = Mock()
    monkeypatch.setattr(voice, "write_blank_notepad", write)
    text = "Open Notepad and write hello"
    assert asyncio.run(voice.run_local(voice.local_plan(text), brain, text, print))
    write.assert_called_once_with(3, "hello")
    assert brain.gate.check.await_count == 2
    brain.executor.execute.assert_awaited_once()


def test_local_refusals(monkeypatch, brain):
    def run(lines):
        return asyncio.run(voice.run_local(lines, brain, "request", print))

    focus = iter([(1, 2), (2, 3)])
    monkeypatch.setattr(voice, "focused_notepad", lambda: next(focus))
    assert not run(['type "hello"'])
    assert not run([])
    brain.interrupted.set()
    assert not run(['open "Paint"'])
    brain.interrupted.clear()
    brain.gate.check.return_value = NS(action="deny", reason="blocked")
    assert not run(['close "Paint"'])
    brain.executor.execute.assert_not_awaited()


@pytest.mark.parametrize("text", ["Open Calculator", "Open Chrome and search for tests", "Search for tests"])
def test_voice_file_dispatch(monkeypatch, brain, text):
    class Pipeline:
        def __init__(self, stt, decider, **options):
            self.final = options["on_final"]

        async def run(self, source):
            await self.final(text)

    async def source(path):
        yield b""

    monkeypatch.setattr(voice, "make_stt", lambda *a: NS(name="offline"))
    monkeypatch.setattr(voice, "wav_chunks", source)
    monkeypatch.setattr(voice, "VoicePipeline", Pipeline)
    args = NS(voice_model=None, voice_file="fixture.wav", voice_loop=False)
    plan = AsyncMock(return_value=NS(status="done", error=None, summary="ok"))
    assert asyncio.run(voice.listen(args, NS(stt="fake"), brain, None, plan, print)) == 0
    assert brain.executor.execute.await_count == int(text.startswith("Open"))
    if "search" in text.lower():
        plan.assert_awaited_once_with(text)
    else:
        plan.assert_not_awaited()


def test_recognition_segments():
    model = Mock()
    parts = [NS(text="open", avg_logprob=-0.1, no_speech_prob=0), NS(text=" app", avg_logprob=-0.6, no_speech_prob=0)]
    model.transcribe.return_value = (parts, None)
    assert FastEnglish._recognize(model, [], 1) == ("open app", -0.6)
    parts[1].no_speech_prob = 0.9
    assert FastEnglish._recognize(model, [], 3)[0] == ""
    assert model.transcribe.call_args.kwargs["initial_prompt"] is None
    assert "repeat" in stt_failure_reason(UnclearSpeech())


def test_app_resolution(monkeypatch, tmp_path):
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("ProgramData", str(tmp_path))
    launch = Mock()
    start = Mock()
    monkeypatch.setattr(windows.subprocess, "Popen", launch)
    monkeypatch.setattr(windows.os, "startfile", start, raising=False)
    monkeypatch.setattr(windows.shutil, "which", lambda exe: None)
    monkeypatch.setattr(windows, "packaged_apps", lambda: {"demo": "demo_id!App"})
    for action in (windows.open_windows_app, windows.close_windows_app):
        with pytest.raises(ValueError):
            action("../app.exe")
    with pytest.raises(FileNotFoundError):
        windows.open_windows_app("unavailable")
    windows.open_windows_app("Demo")
    start.assert_called_once_with(r"shell:AppsFolder\demo_id!App")
    exe = tmp_path / "System32" / "calc.exe"
    exe.parent.mkdir()
    exe.touch()
    windows.open_windows_app("Calculator")
    launch.assert_called_once_with([str(exe)], shell=False, close_fds=True)
