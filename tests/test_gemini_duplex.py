"""Offline unit tests for the Gemini Live Duplex 1 (Live Interactions API) backend."""

from __future__ import annotations

import asyncio
import base64
import json
from contextlib import contextmanager
from io import BytesIO
from unittest.mock import patch

import httpx
import pytest
from PIL import Image
from websockets.exceptions import ConnectionClosedOK
from websockets.frames import Close

from openskydive.cli import _key_vendor
from openskydive.config import Config
from openskydive.live import TOOLS, make_backend
from openskydive.live.base import Usage
from openskydive.live.gemini_duplex import (
    DEFAULT_MODEL,
    SILENCE_CHUNK_B64,
    GeminiDuplexBackend,
    build_create_payload,
    build_interactions_url,
    build_ws_url,
    is_duplex_model,
    usage_from,
)
from openskydive.model_benchmarks import _model as bench_model
from openskydive.providers import _http
from openskydive.providers.base import ProviderError
from openskydive.server.session import Session
from openskydive.types import Frame


def _jpeg(w: int = 320, h: int = 180) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), "black").save(buf, "JPEG")
    return buf.getvalue()


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


class FakeSocket:
    """In-memory async WebSocket for deterministic offline tests."""

    def __init__(self, incoming: list[str | dict | Exception] | None = None, *, fail_send: Exception | None = None):
        self.sent: list[dict] = []
        self._incoming: list[str | dict | Exception] = list(incoming or [])
        self._fail_send = fail_send
        self.closed = False

    async def send(self, payload: str) -> None:
        if self._fail_send is not None:
            raise self._fail_send
        self.sent.append(json.loads(payload))

    async def recv(self) -> str:
        if not self._incoming:
            raise ConnectionClosedOK(Close(1000, "done"), None)
        item = self._incoming.pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, str) else json.dumps(item)


class FakeConnectCM:
    def __init__(self, sock: FakeSocket):
        self.sock = sock

    async def __aenter__(self) -> FakeSocket:
        return self.sock

    async def __aexit__(self, *_args) -> None:
        self.sock.closed = True


@contextmanager
def mock_http(handler):
    """Replace pooled httpx clients with a MockTransport handler."""
    orig = dict(_http._clients)
    _http._clients.clear()
    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with patch.object(_http, "client", return_value=mock_client):
        try:
            yield mock_client
        finally:
            asyncio.run(mock_client.aclose())
            _http._clients.clear()
            _http._clients.update(orig)


def test_factory_and_vendor_registration(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-12345678")
    cfg = Config()

    b = make_backend("gemini-duplex:", cfg)
    assert isinstance(b, GeminiDuplexBackend)
    assert b.model == DEFAULT_MODEL
    assert b.name == f"gemini-duplex:{DEFAULT_MODEL}"
    assert b.is_duplex is True
    assert b.max_fps == 1.0
    assert b.audio_rate == 16_000
    assert b.prefers_crops is False

    b2 = make_backend("gemini-duplex:models/gemini-live-1", cfg, silence_ms=300)
    assert isinstance(b2, GeminiDuplexBackend)
    assert b2.model == "gemini-live-1"
    assert b2.is_duplex is False

    assert _key_vendor("gemini-duplex:gemini-live-duplex-1") == "gemini"
    assert bench_model("gemini-duplex:gemini-live-duplex-1") == ("gemini", "gemini-live-duplex-1")


def test_missing_api_key_raises_provider_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="GEMINI_API_KEY"):
        make_backend("gemini-duplex:", Config())


def test_url_builders_and_http_to_ws_mapping():
    assert build_interactions_url() == "https://generativelanguage.googleapis.com/v1beta/interactions"
    assert build_ws_url() == "wss://generativelanguage.googleapis.com/v1beta/interactions/live"
    assert build_interactions_url("http://127.0.0.1:8080/v1beta") == "http://127.0.0.1:8080/v1beta/interactions"
    assert build_ws_url("http://127.0.0.1:8080/v1beta") == "ws://127.0.0.1:8080/v1beta/interactions/live"
    assert build_interactions_url("https://proxy.example.com/v1beta/interactions") == (
        "https://proxy.example.com/v1beta/interactions"
    )
    assert build_ws_url("ws://127.0.0.1:9000/v1beta/interactions/live") == (
        "ws://127.0.0.1:9000/v1beta/interactions/live"
    )
    assert is_duplex_model("gemini-live-duplex-1") and not is_duplex_model("gemini-live-1")


def test_create_payload_validation_and_thinking_level_rules():
    payload = build_create_payload(
        "models/gemini-live-duplex-1",
        system_instruction="Be concise.",
        tools=TOOLS,
        voice="Fola",
        language="en-US",
        silence_ms=300,  # ignored on Duplex 1
    )
    assert payload["model"] == "gemini-live-duplex-1"
    assert payload["store"] is False
    assert payload["system_instruction"] == "Be concise."
    gen = payload["generation_config"]
    assert gen["thinking_level"] == "low"
    assert gen["speech_config"] == [{"voice": "Fola", "language": "en-US"}]
    assert gen["audio_config"] == {"input_stream": "audio/pcm;rate=16000"}
    assert "vad_mode" not in gen["audio_config"]
    assert {t["name"] for t in payload["tools"]} == {"act", "find", "check", "say", "task", "draw"}
    assert all(t["type"] == "function" for t in payload["tools"])

    # minimal is rejected on gemini-live-duplex-1
    with pytest.raises(ValueError, match="thinking_level"):
        build_create_payload("gemini-live-duplex-1", thinking_level="minimal")
    with pytest.raises(ValueError, match="thinking_level"):
        GeminiDuplexBackend("gemini-live-duplex-1", api_key="k", thinking_level="MINIMAL")

    # gemini-live-1 allows minimal and silence_ms
    live1 = build_create_payload("gemini-live-1", thinking_level="MINIMAL", silence_ms=250)
    assert live1["generation_config"]["thinking_level"] == "minimal"
    assert live1["generation_config"]["audio_config"] == {
        "input_stream": "audio/pcm;rate=16000",
        "vad_mode": "auto",
        "silence_duration_ms": 250,
    }


def test_connect_rest_and_ws_handshake_and_http_skips_ssl():
    rest_calls: list[httpx.Request] = []
    ws_calls: list[tuple[str, object, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        rest_calls.append(req)
        return httpx.Response(200, json={"id": "int_live_abc123"})

    sock = FakeSocket(
        [
            {
                "events": [
                    {"event_type": "interaction.connected"},
                    {"event_type": "output.transcript.start", "transcript_id": "tr_1", "source": "model"},
                    {
                        "event_type": "output.transcript.delta",
                        "transcript_id": "tr_1",
                        "text": "Ready.",
                        "transcription_type": "final",
                    },
                    {"event_type": "output.transcript.stop", "transcript_id": "tr_1"},
                    {"event_type": "interaction.completed"},
                ]
            }
        ]
    )

    def fake_connect(url: str, **kwargs):
        ws_calls.append((url, kwargs.get("ssl"), kwargs.get("additional_headers") or {}))
        return FakeConnectCM(sock)

    with mock_http(handler), patch("openskydive.live.gemini_duplex.connect", fake_connect):

        async def run():
            b = GeminiDuplexBackend(
                api_key="test-secret-key",
                base_url="http://127.0.0.1:8080/v1beta",
                keepalive_interval_s=0.0,
            )
            await b.connect("System prompt", TOOLS)
            evs = [ev async for ev in b.events()]
            await b.close()
            return b, evs

        backend, evs = asyncio.run(run())

    assert len(rest_calls) == 1
    assert str(rest_calls[0].url) == "http://127.0.0.1:8080/v1beta/interactions"
    assert rest_calls[0].headers["x-goog-api-key"] == "test-secret-key"
    body = json.loads(rest_calls[0].content)
    assert body["model"] == "gemini-live-duplex-1" and body["store"] is False

    assert len(ws_calls) == 1
    assert ws_calls[0][0] == "ws://127.0.0.1:8080/v1beta/interactions/live"
    assert ws_calls[0][1] is None  # cleartext ws omits SSL
    assert ws_calls[0][2] == {"x-goog-api-key": "test-secret-key"}
    assert sock.sent[0] == {"event_type": "interaction.connect", "id": "int_live_abc123"}
    assert backend.interaction_id == "int_live_abc123"
    # Piggybacked events after interaction.connected in the same batch are preserved
    assert [(e.kind, e.text) for e in evs] == [
        ("transcript_out", "Ready."),
        ("turn_complete", ""),
        ("closed", ""),
    ]


def test_keepalive_streams_zero_pcm_and_clean_close_sends_complete():
    sock = FakeSocket([{"event_type": "interaction.connected"}])

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "int_keepalive"})

    with mock_http(handler), patch("openskydive.live.gemini_duplex.connect", return_value=FakeConnectCM(sock)):

        async def run():
            b = GeminiDuplexBackend(api_key="k", keepalive_interval_s=0.02)
            await b.connect("sys", [])
            await asyncio.sleep(0.08)
            await b.close()

        asyncio.run(run())

    event_types = [m["event_type"] for m in sock.sent]
    assert event_types[0] == "interaction.connect"
    assert "input.audio.append" in event_types
    assert "input.audio.stop" not in event_types
    assert event_types[-1] == "interaction.complete"
    audio_msgs = [m for m in sock.sent if m["event_type"] == "input.audio.append"]
    assert all(m["data"] == SILENCE_CHUNK_B64 for m in audio_msgs)


def test_keepalive_captures_send_error_and_close_skips_complete():
    class FlakySocket(FakeSocket):
        def __init__(self):
            super().__init__([{"event_type": "interaction.connected"}])
            self.calls = 0

        async def send(self, payload: str) -> None:
            self.calls += 1
            if self.calls >= 2:
                raise ConnectionClosedOK(Close(1006, "broken"), None)
            await super().send(payload)

    sock = FlakySocket()

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "int_err"})

    with mock_http(handler), patch("openskydive.live.gemini_duplex.connect", return_value=FakeConnectCM(sock)):

        async def run():
            b = GeminiDuplexBackend(api_key="k", keepalive_interval_s=0.01)
            await b.connect("sys", [])
            await asyncio.sleep(0.05)
            await b.close()
            return b

        backend = asyncio.run(run())

    assert backend._keepalive_error is not None
    assert sock.closed is True
    assert all(m["event_type"] != "interaction.complete" for m in sock.sent)


def test_audio_resample_frame_fps_cap_text_and_tool_result():
    clock = FakeClock(10.0)
    sock = FakeSocket([{"event_type": "interaction.connected"}])

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "int_media"})

    with mock_http(handler), patch("openskydive.live.gemini_duplex.connect", return_value=FakeConnectCM(sock)):

        async def run():
            b = GeminiDuplexBackend(api_key="k", keepalive_interval_s=0.0, clock=clock)
            await b.connect("sys", TOOLS)
            # 100 ms of 24 kHz PCM16LE -> resampled to ~1600 samples (3200 bytes) at 16 kHz
            pcm_24k = b"\x01\x02" * 2400
            await b.send_audio(pcm_24k, 24_000)

            f1 = Frame(_jpeg(), 320, 180, t=1.0, seq=1)
            f2 = Frame(_jpeg(), 320, 180, t=1.2, seq=2)
            assert await b.send_frame(f1) is True
            clock.advance(0.4)
            assert await b.send_frame(f2) is False  # < 1.0 s cap
            clock.advance(0.7)
            assert await b.send_frame(f2) is True  # >= 1.0 s allowed

            # Duplex 1 ignores mid-session send_text cleanly
            await b.send_text("delegated task note")

            await b.send_tool_result("c1", "act", {"ok": True, "done": ["click 1 2 (ok)"]})
            await b.send_tool_result("c2", "find", {"ok": False, "error": "not found"})
            await b.close()
            return b

        backend = asyncio.run(run())

    assert backend.frames_sent == 2
    sent_types = [m["event_type"] for m in sock.sent]
    assert "input" not in sent_types
    audio_msg = next(m for m in sock.sent if m["event_type"] == "input.audio.append")
    decoded = base64.b64decode(audio_msg["data"])
    assert abs(len(decoded) // 2 - 1600) <= 1

    video_msgs = [m for m in sock.sent if m["event_type"] == "input.video.append"]
    assert len(video_msgs) == 2 and video_msgs[0]["mime_type"] == "image/jpeg"

    tool_msgs = [m for m in sock.sent if m["event_type"] == "function_result"]
    assert tool_msgs == [
        {
            "event_type": "function_result",
            "call_id": "c1",
            "name": "act",
            "is_error": False,
            "result": {"ok": True, "done": ["click 1 2 (ok)"]},
        },
        {
            "event_type": "function_result",
            "call_id": "c2",
            "name": "find",
            "is_error": True,
            "result": {"ok": False, "error": "not found"},
        },
    ]


def test_send_text_uses_immediate_mode_for_gemini_live_1():
    sock = FakeSocket([{"event_type": "interaction.connected"}])

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "int_live1"})

    with mock_http(handler), patch("openskydive.live.gemini_duplex.connect", return_value=FakeConnectCM(sock)):

        async def run():
            b = GeminiDuplexBackend("gemini-live-1", api_key="k", keepalive_interval_s=0.0)
            await b.connect("sys", [])
            await b.send_text("Stop and summarize.")
            await b.close()

        asyncio.run(run())

    text_msg = next(m for m in sock.sent if m["event_type"] == "input")
    assert text_msg == {
        "event_type": "input",
        "content": [{"type": "text", "text": "Stop and summarize."}],
        "mode": "immediate",
    }


def test_events_parsing_overlapping_transcripts_usage_deltas_and_redaction():
    secret = "AIza" + "S" * 35  # synthetic key assembled at runtime for secret scanners
    b = GeminiDuplexBackend(api_key=secret, keepalive_interval_s=0.0)
    b._ws = FakeSocket(
        [
            {"event_type": "output.audio.start", "mime_type": "audio/pcm;rate=24000"},
            # Leading <= 4-byte zero PCM frame must be discarded
            {"event_type": "output.audio.append", "data": base64.b64encode(b"\x00\x00\x00\x00").decode()},
            {"event_type": "output.audio.append", "data": base64.b64encode(b"\x10\x20\x30\x40").decode()},
            # Overlapping user + model transcripts with interim skipped
            {"event_type": "output.transcript.start", "transcript_id": "u1", "source": "user"},
            {"event_type": "output.transcript.start", "transcript_id": "m1", "source": "model"},
            {
                "event_type": "output.transcript.delta",
                "transcript_id": "u1",
                "text": "op",
                "transcription_type": "interim",
            },
            {
                "event_type": "output.transcript.delta",
                "transcript_id": "u1",
                "text": "open ",
                "transcription_type": "final",
            },
            {
                "event_type": "output.transcript.delta",
                "transcript_id": "m1",
                "text": "Opening ",
                "transcription_type": "final",
            },
            {
                "event_type": "output.transcript.delta",
                "transcript_id": "u1",
                "text": "Notepad",
                "transcription_type": "final",
            },
            {"event_type": "output.transcript.stop", "transcript_id": "u1"},
            {
                "event_type": "function_call",
                "call_id": "fc1",
                "name": "act",
                "arguments": {"lines": ['open "Notepad"']},
            },
            {"event_type": "step.start", "step_type": "echo"},
            {"event_type": "media.standby"},
            {"event_type": "media.active"},
            {
                "event_type": "interaction.status_update",
                "status": "in_progress",
                "usage": {
                    "total_input_tokens": 100,
                    "total_output_tokens": 40,
                    "total_thought_tokens": 20,
                    "total_audio_seconds": 30,
                    "total_audio_video_seconds": 60,
                    "total_standby_seconds": 0,
                },
            },
            # Second cumulative status update must emit ONLY the incremental delta!
            {
                "event_type": "interaction.status_update",
                "status": "idle",
                "usage": {
                    "total_input_tokens": 150,
                    "total_output_tokens": 55,
                    "total_thought_tokens": 30,
                    "total_audio_seconds": 30,
                    "total_audio_video_seconds": 120,
                    "total_standby_seconds": 30,
                },
            },
            {"event_type": "error", "error": {"code": "quota_exceeded", "message": f"denied for {secret}"}},
            {"event_type": "interaction.completed"},
        ]
    )

    events = asyncio.run(_collect(b))
    assert [e.audio for e in events if e.kind == "audio_out"] == [b"\x10\x20\x30\x40"]

    user_tx = [(e.text, e.final) for e in events if e.kind == "transcript_in"]
    assert user_tx == [("open ", False), ("Notepad", False), ("open Notepad", True)]

    model_tx = [e.text for e in events if e.kind == "transcript_out"]
    assert model_tx == ["Opening "]

    tool_calls = [(e.call_id, e.name, e.args) for e in events if e.kind == "tool_call"]
    assert tool_calls == [("fc1", "act", {"lines": ['open "Notepad"']})]

    usages = [e.usage for e in events if e.kind == "usage" and e.usage is not None]
    assert len(usages) == 2
    assert (usages[0].in_text, usages[0].out_text) == (100, 60)
    assert (usages[1].in_text, usages[1].out_text) == (50, 25)
    total = Usage()
    for u in usages:
        total.add(u)
    assert (total.in_text, total.out_text) == (150, 85)

    assert (b.audio_seconds, b.audio_video_seconds, b.standby_seconds) == (30, 120, 30)
    expected_duration_cost = (30 * 0.09 + 120 * 0.105 + 30 * 0.02) / 60.0
    assert abs(b.duration_cost_usd - expected_duration_cost) < 1e-12

    errors = [e.text for e in events if e.kind == "error"]
    assert len(errors) == 1 and secret not in errors[0] and "[redacted]" in errors[0]
    assert events[-1].kind == "closed"


def test_usage_from_modality_breakdown():
    u = usage_from(
        {
            "input_tokens_by_modality": [
                {"modality": "audio", "tokens": 200},
                {"modality": "video", "tokens": 300},
                {"modality": "text", "tokens": 50},
            ],
            "output_tokens_by_modality": [
                {"modality": "audio", "tokens": 400},
                {"modality": "text", "tokens": 20},
            ],
            "total_thought_tokens": 10,
        }
    )
    assert (u.in_audio, u.in_image, u.in_text, u.out_audio, u.out_text) == (200, 300, 50, 400, 30)


def test_reconnection_resumes_same_interaction_id():
    sock1 = FakeSocket(
        [
            {"event_type": "interaction.connected"},
            {"event_type": "output.transcript.start", "transcript_id": "m1", "source": "model"},
            {"event_type": "output.transcript.delta", "transcript_id": "m1", "text": "Part 1."},
            {"event_type": "interaction.requires_reconnection"},
        ]
    )
    sock2 = FakeSocket(
        [
            {"event_type": "interaction.connected"},
            # After reconnect, output.audio.append may arrive without output.audio.start
            {"event_type": "output.audio.append", "data": base64.b64encode(b"\x01\x02\x03\x04\x05\x06").decode()},
            {"event_type": "interaction.completed"},
        ]
    )

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "int_reconnect_99"})

    cms = [FakeConnectCM(sock1), FakeConnectCM(sock2)]
    with mock_http(handler), patch("openskydive.live.gemini_duplex.connect", side_effect=cms):

        async def run():
            b = GeminiDuplexBackend(api_key="k", keepalive_interval_s=0.0)
            await b.connect("sys", [])
            evs = [ev async for ev in b.events()]
            await b.close()
            return b, evs

        backend, evs = asyncio.run(run())

    assert backend.reconnects == 1
    assert sock1.sent == [
        {"event_type": "interaction.connect", "id": "int_reconnect_99"},
        {"event_type": "interaction.disconnect"},
    ]
    assert sock2.sent == [{"event_type": "interaction.connect", "id": "int_reconnect_99"}]
    assert any(e.kind == "transcript_out" and e.text == "Part 1." for e in evs)
    assert any(e.kind == "audio_out" and e.audio == b"\x01\x02\x03\x04\x05\x06" for e in evs)
    assert evs[-1].kind == "closed"


def test_session_live_start_wires_gemini_duplex_backend(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-session-key-123456")
    tool_done = asyncio.Event()

    class CoordinatedSocket(FakeSocket):
        async def send(self, payload: str) -> None:
            await super().send(payload)
            if self.sent[-1].get("event_type") == "function_result":
                tool_done.set()

        async def recv(self) -> str:
            if len(self._incoming) == 1 and isinstance(self._incoming[0], dict):
                if self._incoming[0].get("event_type") == "interaction.completed":
                    await asyncio.wait_for(tool_done.wait(), timeout=2.0)
            return await super().recv()

    sock = CoordinatedSocket(
        [
            {"event_type": "interaction.connected"},
            {"event_type": "function_call", "call_id": "say_1", "name": "say", "arguments": {"text": "Hello"}},
            {"event_type": "interaction.completed"},
        ]
    )

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "int_session_1"})

    with mock_http(handler), patch("openskydive.live.gemini_duplex.connect", return_value=FakeConnectCM(sock)):

        async def run():
            cfg = Config(
                provider="fake:scripted",
                decider="local",
                grounder="",
                live_provider="gemini-duplex:gemini-live-duplex-1",
            )
            emitted: list[tuple[str, dict]] = []

            class DummyWS:
                async def send(self, msg):
                    if isinstance(msg, str):
                        obj = json.loads(msg)
                        emitted.append((obj["type"], obj.get("data", {})))

            s = Session(cfg, ws=DummyWS())
            s.ring.push(Frame(_jpeg(), 320, 180, s.clock.now()))
            # Override keepalive to 0 so test exits immediately on interaction.completed
            orig_create = GeminiDuplexBackend.__init__

            def fast_init(self, *args, **kwargs):
                kwargs["keepalive_interval_s"] = 0.0
                orig_create(self, *args, **kwargs)

            with patch.object(GeminiDuplexBackend, "__init__", fast_init):
                await s.live_start()
                await asyncio.sleep(0.05)
                if s.live is not None:
                    await s.live_stop()
            return emitted

        emitted = asyncio.run(run())

    live_states = [d for t, d in emitted if t == "live.state"]
    assert any(d.get("on") is True and d.get("provider") == "gemini-duplex:gemini-live-duplex-1" for d in live_states)
    assert any(t == "say" and d.get("text") == "Hello" for t, d in emitted)
    assert any(m["event_type"] == "function_result" and m["call_id"] == "say_1" for m in sock.sent)


def test_make_backend_propagates_live_thinking_level(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-thinking-key-123456")
    cfg = Config(live_thinking_level="medium")
    backend = make_backend("gemini-duplex:gemini-live-duplex-1", cfg)
    assert isinstance(backend, GeminiDuplexBackend)
    assert backend.thinking_level == "medium"

    bad_cfg = Config(live_thinking_level="minimal")
    with pytest.raises(ValueError, match="thinking_level"):
        make_backend("gemini-duplex:gemini-live-duplex-1", bad_cfg)


async def _collect(backend: GeminiDuplexBackend):
    return [ev async for ev in backend.events()]
