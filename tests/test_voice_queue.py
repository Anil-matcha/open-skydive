"""Offline checks for Workers AI transcription and opt-in Windows queueing."""

import asyncio
import base64
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from openskydive.audio import stt
from openskydive.audio import windows_voice as voice
from openskydive.cli import main, voice_check
from openskydive.config import Config
from openskydive.decide.fake import FakeDecider
from openskydive.decide.local import LocalDecider

SPEC = "cloudflare:whisper-large-v3-turbo"


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a" * 32)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "mock")
    monkeypatch.delenv("CLOUDFLARE_AUTH_TOKEN", raising=False)
    return Config(stt=SPEC)


@pytest.mark.parametrize("language", ["ur", ""])
def test_cloudflare(monkeypatch, cloud, language):
    cloud.stt_language = language
    speech = stt.make_stt(SPEC, cloud)
    pcm = bytes(3200)

    def respond(req):
        assert (
            str(req.url)
            == f"https://api.cloudflare.com/client/v4/accounts/{'a' * 32}/ai/run/@cf/openai/whisper-large-v3-turbo"
        )
        assert req.headers["authorization"] == "Bearer mock"
        body = json.loads(req.content)
        assert base64.b64decode(body["audio"]) == stt.pcm_to_wav(pcm, 16000)
        assert body["task"] == "transcribe"
        assert body.get("language") == (language or None)
        return httpx.Response(200, json={"success": True, "result": {"text": "  سلام "}})

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(stt, "client", lambda origin: client)
            assert await speech.transcribe(pcm, 16000) == "سلام"

    asyncio.run(check())
    assert not stt.voice_stays_local(cloud)


@pytest.mark.parametrize("status", [200, 307, 401, 429])
def test_cloudflare_fails_closed(monkeypatch, cloud, status):
    post = AsyncMock(return_value=httpx.Response(status, json={"success": False, "errors": ["private"]}))
    monkeypatch.setattr(stt, "client", lambda origin: NS(post=post))
    with pytest.raises(RuntimeError) as error:
        asyncio.run(stt.make_stt(SPEC, cloud).transcribe(bytes(32), 16000))
    assert "private" not in str(error.value)
    assert post.await_args.kwargs["follow_redirects"] is False


def test_cloudflare_invalid_config(monkeypatch, cloud):
    monkeypatch.setattr(stt, "client", lambda origin: pytest.fail("unexpected network access"))
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "../other")
    with pytest.raises(ValueError, match="CLOUDFLARE_ACCOUNT_ID"):
        asyncio.run(stt.make_stt(SPEC, cloud).transcribe(bytes(32), 16000))
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN")
    with pytest.raises(stt.MissingSTTKey):
        asyncio.run(stt.make_stt(SPEC, cloud).transcribe(bytes(32), 16000))


def test_cloudflare_doctor(monkeypatch, cloud):
    status, fix = voice_check(cloud)
    assert "https://api.cloudflare.com" in status and fix is None
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID")
    assert "CLOUDFLARE_ACCOUNT_ID" in voice_check(cloud)[1]


def test_queue_requires_loop():
    with pytest.raises(SystemExit, match="requires --voice-loop"):
        main(["run", "--voice", "--voice-queue"])


def session(monkeypatch, texts, *, decider=None, queue=True, result="done"):
    """Hold the first planner call until all synthetic speech has been delivered."""
    release = asyncio.Event()
    heard = []
    output = []
    kill = NS(stopped=False)
    kill.trigger = lambda reason: setattr(kill, "stopped", True)
    gate = NS(confirm=None)

    def brain():
        return NS(
            decider=decider or LocalDecider(),
            executor=NS(release_all=Mock()),
            killswitch=kill,
            gate=gate,
            provider=None,
            interrupted=asyncio.Event(),
            interrupt=Mock(),
        )

    async def plan(text):
        heard.append(text)
        await release.wait()
        return NS(status=result, error=None, summary="untrusted screen content")

    async def chunks():
        for _ in texts:
            yield b"\x00\x20" * 3200, 16000
            yield bytes(32000), 16000
            await asyncio.sleep(0)
        release.set()

    monkeypatch.setattr(voice, "make_stt", lambda *a: NS(name="mock", transcribe=AsyncMock(side_effect=texts)))
    monkeypatch.setattr(voice, "mic_chunks", chunks)
    monkeypatch.setattr(voice, "packaged_apps", lambda: {})
    args = NS(voice_model=None, voice_loop=True, voice_queue=queue, voice_file=None)
    listen = voice.listen(args, NS(stt="fake"), brain(), brain, plan, output.append)
    asyncio.run(asyncio.wait_for(listen, 5))
    return heard, output, kill.stopped


def test_fifo_without_summary_carryover(monkeypatch):
    requests = ["OpenSkydive, summarize one", "OpenSkydive, summarize two", "اوپن اسکائی ڈائیو، خلاصہ بتاؤ"]
    heard, output, _ = session(monkeypatch, requests)
    assert heard == ["summarize one", "summarize two", "خلاصہ بتاؤ"]
    assert sum("Queued voice request" in line for line in output) == 2


def test_no_ambient_commands_or_synthetic_address(monkeypatch):
    decider = FakeDecider({"addressed_to_agent": 0.1})
    texts = ["OpenSkydive, summarize one", "close the door behind you"]
    assert not session(monkeypatch, texts, decider=decider)[0]
    assert [call["text"] for call in decider.calls] == texts
    assert not session(monkeypatch, ["close the door behind you", "play outside", "help me cook", "press here"])[0]


@pytest.mark.parametrize("control", ["stop listening", "cancel", "OpenSkydive, cancel"])
def test_control_preempts_queue(monkeypatch, control):
    heard, _, stopped = session(monkeypatch, ["OpenSkydive, summarize one", "OpenSkydive, summarize two", control])
    assert heard == ["summarize one"]
    assert stopped == (control == "stop listening")


def test_cancel_allows_new_request(monkeypatch):
    texts = ["OpenSkydive, summarize one", "OpenSkydive, summarize two", "cancel", "OpenSkydive, summarize three"]
    heard, _, stopped = session(monkeypatch, texts)
    assert not stopped
    assert heard == ["summarize one", "summarize three"]


@pytest.mark.parametrize("result", ["asked", "failed"])
def test_do_not_run_followups_on_uncertain_result(monkeypatch, result):
    heard, _, _ = session(monkeypatch, ["OpenSkydive, summarize one", "OpenSkydive, summarize two"], result=result)
    assert heard == ["summarize one"]


def test_bounded_queue(monkeypatch):
    heard, output, _ = session(monkeypatch, [f"OpenSkydive, summarize {i}" for i in range(8)])
    assert heard == [f"summarize {i}" for i in range(7)]
    assert any("queue full" in line for line in output)


def test_replacement_is_still_default(monkeypatch):
    heard, output, _ = session(monkeypatch, ["summarize one", "summarize two"], queue=False)
    assert heard == ["summarize one", "summarize two"]
    assert "Cancelling previous task." in output
