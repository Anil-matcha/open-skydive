"""Google Gemini Live Duplex 1 backend via the Live Interactions API (v1beta).

`gemini-live-duplex-1` runs exclusively on Google's Live Interactions API
(`POST /v1beta/interactions` + `WSS /v1beta/interactions/live`), not on
`BidiGenerateContent`. Unlike turn-based Live models, Duplex 1 listens, sees
1 FPS video, thinks, and speaks on one continuous full-duplex timeline:

- Direct WebSocket clients must stream continuous 16 kHz mono PCM chunks
  (feeding zero-PCM keepalive every 100-500 ms during silence/tool execution)
  so inference does not stall or hit the 60-second `session_idle_timeout`.
- Output audio streams continuously without `output.interrupted`.
- Mid-session discrete text turns (`input`) are unsupported on Duplex 1; they
  remain supported when targeting `gemini-live-1` over Live Interactions.
- Server-initiated maintenance drains emit `interaction.requires_reconnection`,
  resuming directly on the same `interaction.id`.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import ssl
import time
from collections import deque
from typing import Any, AsyncIterator, Callable, Sequence
from urllib.parse import urlparse

import certifi
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from ..providers import _http
from ..providers.base import ProviderError
from ..redact import redact
from ..types import Frame, ToolSpec
from .base import LiveEvent, Usage, resample_pcm16

DEFAULT_MODEL = "gemini-live-duplex-1"
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_AUDIO_SAMPLE_RATE = 16_000
MAX_VIDEO_FPS = 1.0
KEEPALIVE_INTERVAL_S = 0.2  # 100-500 ms window required by Duplex 1 WebSocket
KEEPALIVE_CHUNK_BYTES = 3200  # 100 ms of 16 kHz 16-bit LE mono PCM silence
SILENCE_CHUNK_B64 = base64.b64encode(bytes(KEEPALIVE_CHUNK_BYTES)).decode("ascii")
DEFAULT_CONNECT_TIMEOUT_S = 30.0
DEFAULT_CLOSE_TIMEOUT_S = 2.0
VALID_THINKING_LEVELS = {"minimal", "low", "medium", "high"}
DUPLEX_THINKING_LEVELS = {"low", "medium", "high"}
DUPLEX_RATES_PER_MIN = {"audio": 0.09, "audio_video": 0.105, "standby": 0.02}


def is_duplex_model(model: str) -> bool:
    """True for Gemini Live Duplex models (e.g. `gemini-live-duplex-1`)."""
    return "duplex" in model.strip().lower()


def _parse_base(base_url: str) -> tuple[str, str, str]:
    parsed = urlparse((base_url or DEFAULT_BASE_URL).strip())
    scheme = (parsed.scheme or "https").lower()
    host = parsed.netloc or "generativelanguage.googleapis.com"
    segments = [s for s in parsed.path.split("/") if s]
    version = segments[0] if segments and segments[0].startswith("v") else "v1beta"
    return scheme, host, version


def build_interactions_url(base_url: str = DEFAULT_BASE_URL) -> str:
    """Build the REST `POST /v1beta/interactions` URL from a Gemini base URL."""
    raw = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme in {"http", "https"} and parsed.path.rstrip("/").endswith("/interactions"):
        return raw
    scheme, host, version = _parse_base(raw)
    http_scheme = "http" if scheme in {"http", "ws"} else "https"
    return f"{http_scheme}://{host}/{version}/interactions"


def build_ws_url(base_url: str = DEFAULT_BASE_URL) -> str:
    """Build the Live Interactions WebSocket URL from a Gemini base URL."""
    raw = (base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme in {"ws", "wss"} and parsed.path.rstrip("/").endswith("/interactions/live"):
        return raw
    scheme, host, version = _parse_base(raw)
    ws_scheme = "ws" if scheme in {"http", "ws"} else "wss"
    return f"{ws_scheme}://{host}/{version}/interactions/live"


def _decode_frame_events(raw: str | bytes | bytearray) -> list[dict[str, Any]]:
    """Decode one server frame into a list of event dicts (single or batch)."""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    data = json.loads(raw)
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        return [ev for ev in data["events"] if isinstance(ev, dict)]
    if isinstance(data, dict):
        return [data]
    raise ProviderError("Gemini Live Interactions sent a non-object WebSocket payload")


def _extract_modality_tokens(entries: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    if not isinstance(entries, list):
        return counts
    for item in entries:
        if not isinstance(item, dict):
            continue
        modality = str(item.get("modality") or "").upper()
        n = int(item.get("tokens") or item.get("token_count") or item.get("tokenCount") or 0)
        if modality and n > 0:
            counts[modality] = counts.get(modality, 0) + n
    return counts


def usage_from(meta: dict[str, Any]) -> Usage:
    """Parse a Live Interactions `usage` payload into token counts."""
    u = Usage()
    in_mod = _extract_modality_tokens(meta.get("input_tokens_by_modality"))
    if in_mod:
        for modality, n in in_mod.items():
            if modality == "AUDIO":
                u.in_audio += n
            elif modality in ("IMAGE", "VIDEO"):
                u.in_image += n
            else:
                u.in_text += n
    else:
        u.in_text += int(meta.get("total_input_tokens") or 0)

    out_mod = _extract_modality_tokens(meta.get("output_tokens_by_modality"))
    if out_mod:
        for modality, n in out_mod.items():
            if modality == "AUDIO":
                u.out_audio += n
            else:
                u.out_text += n
    else:
        u.out_text += int(meta.get("total_output_tokens") or 0)

    u.out_text += int(meta.get("total_thought_tokens") or 0)
    return u


def _usage_delta(current: Usage, previous: Usage) -> Usage:
    """Compute non-negative incremental delta between two cumulative snapshots."""
    return Usage(
        in_text=max(0, current.in_text - previous.in_text),
        in_audio=max(0, current.in_audio - previous.in_audio),
        in_image=max(0, current.in_image - previous.in_image),
        out_text=max(0, current.out_text - previous.out_text),
        out_audio=max(0, current.out_audio - previous.out_audio),
    )


def _is_leading_zero_pcm(chunk: bytes) -> bool:
    """True for empty or <= 4-byte all-zero leading PCM frames to discard."""
    return not chunk or (len(chunk) <= 4 and not any(chunk))


def build_create_payload(
    model: str,
    *,
    system_instruction: str = "",
    tools: Sequence[ToolSpec] = (),
    audio_rate: int = DEFAULT_AUDIO_SAMPLE_RATE,
    thinking_level: str | None = None,
    voice: str | None = None,
    language: str | None = None,
    silence_ms: int | None = None,
) -> dict[str, Any]:
    """Build the `POST /v1beta/interactions` request body."""
    bare_model = model.strip().removeprefix("models/")
    duplex = is_duplex_model(bare_model)

    audio_cfg: dict[str, Any] = {"input_stream": f"audio/pcm;rate={audio_rate}"}
    if not duplex and silence_ms is not None and silence_ms > 0:
        audio_cfg["vad_mode"] = "auto"
        audio_cfg["silence_duration_ms"] = int(silence_ms)

    gen_cfg: dict[str, Any] = {"audio_config": audio_cfg}
    if thinking_level is not None:
        level = thinking_level.strip().lower()
        allowed = DUPLEX_THINKING_LEVELS if duplex else VALID_THINKING_LEVELS
        if level not in allowed:
            raise ValueError(
                f"invalid thinking_level {thinking_level!r} for {bare_model}; allowed: {', '.join(sorted(allowed))}"
            )
        gen_cfg["thinking_level"] = level
    elif duplex:
        # "low" gives fastest tool-calling turnaround on Duplex 1 while staying valid.
        gen_cfg["thinking_level"] = "low"

    if voice or language:
        speech_entry: dict[str, str] = {}
        if voice:
            speech_entry["voice"] = voice
        if language:
            speech_entry["language"] = language
        gen_cfg["speech_config"] = [speech_entry]

    payload: dict[str, Any] = {
        "model": bare_model,
        "store": False,
        "generation_config": gen_cfg,
    }
    if system_instruction:
        payload["system_instruction"] = system_instruction
    if tools:
        payload["tools"] = [
            {
                "type": "function",
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            }
            for t in tools
        ]
    return payload


class GeminiDuplexBackend:
    """LiveBackend for Gemini Live Duplex 1 (and Live Interactions models)."""

    max_fps = MAX_VIDEO_FPS
    audio_rate = DEFAULT_AUDIO_SAMPLE_RATE
    prefers_crops = False

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        api_key: str | None,
        base_url: str = DEFAULT_BASE_URL,
        thinking_level: str | None = None,
        voice: str | None = None,
        language: str | None = None,
        silence_ms: int | None = None,
        keepalive_interval_s: float = KEEPALIVE_INTERVAL_S,
        max_reconnects: int = 1_000_000,
        connect_timeout_s: float = DEFAULT_CONNECT_TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
    ):
        if not api_key:
            raise ProviderError("no Gemini API key (set GEMINI_API_KEY)")
        self.model = (model or DEFAULT_MODEL).strip().removeprefix("models/")
        self.is_duplex = is_duplex_model(self.model)
        self.name = f"gemini-duplex:{self.model}"
        self._key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URL).strip()
        self.thinking_level = thinking_level
        self.voice = voice
        self.language = language
        self.silence_ms = silence_ms
        self.keepalive_interval_s = keepalive_interval_s
        self.max_reconnects = max_reconnects
        self.connect_timeout_s = connect_timeout_s
        self._clock = clock

        # Validate thinking_level eagerly so bad config fails cleanly before I/O.
        if thinking_level is not None:
            level = thinking_level.strip().lower()
            allowed = DUPLEX_THINKING_LEVELS if self.is_duplex else VALID_THINKING_LEVELS
            if level not in allowed:
                raise ValueError(
                    f"invalid thinking_level {thinking_level!r} for {self.model}; allowed: {', '.join(sorted(allowed))}"
                )

        self.interaction_id: str | None = None
        self._cm: Any = None
        self._ws: Any = None
        self._send_lock = asyncio.Lock()
        self._keepalive_task: asyncio.Task[None] | None = None
        self._keepalive_error: Exception | None = None
        self._pending_events: deque[dict[str, Any]] = deque()
        self._transcripts: dict[str, tuple[str, list[str]]] = {}
        self._last_usage = Usage()
        self._seen_audio_out = False
        self._closing = False
        self._terminal = False
        self._reconnecting = False
        self._reconnect_ready = asyncio.Event()
        self._reconnect_ready.set()
        self._last_send_at: float | None = None
        self._last_audio_at: float = 0.0
        self._last_frame_at: float = -1e9

        self.frames_sent = 0
        self.reconnects = 0
        self.audio_seconds = 0
        self.audio_video_seconds = 0
        self.standby_seconds = 0

    @property
    def idle_s(self) -> float:
        if self._last_send_at is None:
            return 0.0
        return max(0.0, self._clock() - self._last_send_at)

    @property
    def duration_cost_usd(self) -> float:
        """Estimated session-duration USD cost for duration-billed Duplex 1."""
        return (
            self.audio_seconds * DUPLEX_RATES_PER_MIN["audio"]
            + self.audio_video_seconds * DUPLEX_RATES_PER_MIN["audio_video"]
            + self.standby_seconds * DUPLEX_RATES_PER_MIN["standby"]
        ) / 60.0

    def _safe_error(self, text: str) -> str:
        return redact(text, extra=(self._key,))

    async def _create_interaction(self, system: str, tools: Sequence[ToolSpec]) -> str:
        payload = build_create_payload(
            self.model,
            system_instruction=system,
            tools=tools,
            audio_rate=self.audio_rate,
            thinking_level=self.thinking_level,
            voice=self.voice,
            language=self.language,
            silence_ms=self.silence_ms,
        )
        url = build_interactions_url(self.base_url)
        headers = {"x-goog-api-key": self._key, "content-type": "application/json"}
        resp = await _http.post_json(
            url,
            headers=headers,
            payload=payload,
            base_url=self.base_url,
            timeout=self.connect_timeout_s,
        )
        interaction_id = resp.get("id") if isinstance(resp, dict) else None
        if not isinstance(interaction_id, str) or not interaction_id:
            raise ProviderError("Gemini Live Interactions create response missing interaction id")
        return interaction_id

    async def _open_socket(self, interaction_id: str) -> None:
        ws_url = build_ws_url(self.base_url)
        ssl_ctx = ssl.create_default_context(cafile=certifi.where()) if ws_url.startswith("wss://") else None
        cm = connect(
            ws_url,
            ssl=ssl_ctx,
            additional_headers={"x-goog-api-key": self._key},
            max_size=16 << 20,
        )
        try:
            ws = await asyncio.wait_for(cm.__aenter__(), timeout=self.connect_timeout_s)
        except Exception as exc:
            raise ProviderError(f"Gemini Live Interactions connect failed: {self._safe_error(str(exc))}") from None

        self._cm = cm
        self._ws = ws
        try:
            await self._send_raw({"event_type": "interaction.connect", "id": interaction_id})
            await self._wait_connected()
        except Exception:
            await self._close_socket()
            raise

    async def _wait_connected(self) -> None:
        deadline = self._clock() + self.connect_timeout_s
        while True:
            remaining = deadline - self._clock()
            if remaining <= 0:
                raise ProviderError("Gemini Live Interactions handshake timed out waiting for interaction.connected")
            try:
                raw = await asyncio.wait_for(self._ws.recv(), timeout=remaining)
            except asyncio.TimeoutError:
                raise ProviderError(
                    "Gemini Live Interactions handshake timed out waiting for interaction.connected"
                ) from None
            except ConnectionClosed as exc:
                raise ProviderError(
                    f"Gemini Live Interactions closed during handshake ({exc.code}): {self._safe_error(exc.reason)}"
                ) from None

            events = _decode_frame_events(raw)
            connected = False
            for idx, ev in enumerate(events):
                etype = ev.get("event_type", "")
                if etype in {"interaction.connected", "interaction.created"}:
                    connected = True
                    for rest in events[idx + 1 :]:
                        self._pending_events.append(rest)
                    break
                if etype == "error":
                    raise ProviderError(f"Gemini Live Interactions error: {self._format_error_event(ev)}")
                self._pending_events.append(ev)
            if connected:
                return

    async def _close_socket(self) -> None:
        cm, self._cm = self._cm, None
        self._ws = None
        if cm is not None:
            with contextlib.suppress(Exception):
                await cm.__aexit__(None, None, None)

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        self._closing = False
        self._terminal = False
        self._keepalive_error = None
        self._pending_events.clear()
        self._transcripts.clear()
        self._last_usage = Usage()
        self._seen_audio_out = False
        self._last_frame_at = -1e9

        self.interaction_id = await self._create_interaction(system, tools)
        await self._open_socket(self.interaction_id)
        now = self._clock()
        self._last_send_at = now
        self._last_audio_at = now
        if self.is_duplex and self.keepalive_interval_s > 0:
            self._keepalive_task = asyncio.create_task(self._keepalive_loop())

    async def _send_raw(self, payload: dict[str, Any]) -> None:
        async with self._send_lock:
            ws = self._ws
            if ws is None:
                raise ProviderError("Gemini Live Interactions WebSocket is not connected")
            await ws.send(json.dumps(payload))
            self._last_send_at = self._clock()

    async def _keepalive_loop(self) -> None:
        """Stream continuous zero-PCM chunks so Duplex 1 never stalls or idles out."""
        try:
            while not self._closing and not self._terminal:
                await asyncio.sleep(self.keepalive_interval_s)
                if self._closing or self._terminal or self._reconnecting or self._ws is None:
                    continue
                if self._clock() - self._last_audio_at >= self.keepalive_interval_s:
                    await self._send_raw({"event_type": "input.audio.append", "data": SILENCE_CHUNK_B64})
                    self._last_audio_at = self._clock()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._keepalive_error = exc

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        if not pcm or self._closing or self._terminal or self._reconnecting or self._ws is None:
            return
        chunk = resample_pcm16(pcm, rate, self.audio_rate)
        if not chunk:
            return
        await self._send_raw(
            {
                "event_type": "input.audio.append",
                "data": base64.b64encode(chunk).decode("ascii"),
            }
        )
        self._last_audio_at = self._clock()

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        if self._closing or self._terminal or self._reconnecting or self._ws is None:
            return False
        now = self._clock()
        min_interval = 1.0 / min(max(self.max_fps, 0.05), MAX_VIDEO_FPS)
        if now - self._last_frame_at < min_interval:
            return False
        await self._send_raw(
            {
                "event_type": "input.video.append",
                "mime_type": frame.mime or "image/jpeg",
                "data": frame.b64(),
            }
        )
        self._last_frame_at = now
        self.frames_sent += 1
        return True

    async def send_text(self, text: str) -> None:
        """Send a discrete text turn (supported on `gemini-live-1`; no-op on Duplex 1)."""
        if not text or self._closing or self._terminal:
            return
        if self.is_duplex:
            # gemini-live-duplex-1 rejects mid-session discrete `input` turns.
            return
        await self._send_raw(
            {
                "event_type": "input",
                "content": [{"type": "text", "text": text}],
                "mode": "immediate",
            }
        )

    async def send_tool_result(self, call_id: str, name: str, result: dict[str, Any]) -> None:
        if self._closing or self._terminal:
            return
        if self._reconnecting:
            await asyncio.wait_for(self._reconnect_ready.wait(), timeout=self.connect_timeout_s)
        if self._closing or self._terminal or self._ws is None:
            return
        is_error = bool(isinstance(result, dict) and result.get("ok") is False)
        await self._send_raw(
            {
                "event_type": "function_result",
                "call_id": call_id,
                "name": name,
                "is_error": is_error,
                "result": result,
            }
        )

    def _format_error_event(self, ev: dict[str, Any]) -> str:
        err = ev.get("error")
        if isinstance(err, dict):
            code = err.get("code") or err.get("status")
            message = err.get("message") or ""
            text = f"{code}: {message}" if code and message else str(message or code or "error")
        else:
            text = str(err or "error")
        return self._safe_error(text)

    def _apply_cumulative_usage(self, raw_usage: Any) -> Usage | None:
        if not isinstance(raw_usage, dict):
            return None
        if "total_audio_seconds" in raw_usage:
            self.audio_seconds = int(raw_usage.get("total_audio_seconds") or 0)
        if "total_audio_video_seconds" in raw_usage:
            self.audio_video_seconds = int(raw_usage.get("total_audio_video_seconds") or 0)
        if "total_standby_seconds" in raw_usage:
            self.standby_seconds = int(raw_usage.get("total_standby_seconds") or 0)
        snapshot = usage_from(raw_usage)
        delta = _usage_delta(snapshot, self._last_usage)
        self._last_usage = Usage(
            in_text=max(self._last_usage.in_text, snapshot.in_text),
            in_audio=max(self._last_usage.in_audio, snapshot.in_audio),
            in_image=max(self._last_usage.in_image, snapshot.in_image),
            out_text=max(self._last_usage.out_text, snapshot.out_text),
            out_audio=max(self._last_usage.out_audio, snapshot.out_audio),
        )
        return delta if delta.total() > 0 else None

    def _translate_event(self, ev: dict[str, Any]) -> tuple[list[LiveEvent], str | None]:
        """Convert one server wire event into `(live_events, control)`.

        `control` is None, `"reconnect"`, or `"terminal"`.
        """
        etype = str(ev.get("event_type") or "")
        out: list[LiveEvent] = []

        if etype == "output.audio.append":
            data = ev.get("data")
            if isinstance(data, str) and data:
                raw_pcm = base64.b64decode(data)
                if not self._seen_audio_out and _is_leading_zero_pcm(raw_pcm):
                    return out, None
                self._seen_audio_out = True
                out.append(LiveEvent("audio_out", audio=raw_pcm))
            return out, None

        if etype == "output.transcript.start":
            tid = str(ev.get("transcript_id") or "")
            source = str(ev.get("source") or "model").lower()
            if tid:
                self._transcripts[tid] = (source, [])
            return out, None

        if etype == "output.transcript.delta":
            if str(ev.get("transcription_type") or "").lower() == "interim":
                return out, None
            text = ev.get("text")
            if not isinstance(text, str) or not text:
                return out, None
            tid = str(ev.get("transcript_id") or "")
            entry = self._transcripts.get(tid)
            if entry is not None:
                source, parts = entry
                parts.append(text)
            else:
                source = str(ev.get("source") or "model").lower()
                if tid:
                    self._transcripts[tid] = (source, [text])
            if source == "user":
                out.append(LiveEvent("transcript_in", text=text, final=False))
            else:
                out.append(LiveEvent("transcript_out", text=text))
            return out, None

        if etype == "output.transcript.stop":
            tid = str(ev.get("transcript_id") or "")
            entry = self._transcripts.pop(tid, None)
            if entry is not None:
                source, parts = entry
                joined = "".join(parts)
                if source == "user" and joined:
                    out.append(LiveEvent("transcript_in", text=joined, final=True))
                elif source == "model" and joined and self.is_duplex:
                    out.append(LiveEvent("turn_complete"))
            return out, None

        if etype == "function_call":
            args = ev.get("arguments")
            if not isinstance(args, dict):
                args = {}
            out.append(
                LiveEvent(
                    "tool_call",
                    call_id=str(ev.get("call_id") or ""),
                    name=str(ev.get("name") or ""),
                    args=args,
                )
            )
            return out, None

        if etype == "output.interrupted":
            out.append(LiveEvent("interrupted"))
            return out, None

        if etype == "interaction.status_update":
            delta = self._apply_cumulative_usage(ev.get("usage"))
            if delta is not None:
                out.append(LiveEvent("usage", usage=delta))
            status = str(ev.get("status") or "").lower()
            if status == "idle":
                out.append(LiveEvent("turn_complete"))
            elif status == "failed":
                out.append(LiveEvent("error", text=self._format_error_event(ev)))
                return out, "terminal"
            elif status in {"completed", "cancelled", "canceled"}:
                return out, "terminal"
            return out, None

        if etype == "usage_update":
            maybe_usage = ev.get("usage")
            u = usage_from(maybe_usage if isinstance(maybe_usage, dict) else ev)
            if u.total() > 0:
                out.append(LiveEvent("usage", usage=u))
            return out, None

        if etype == "interaction.requires_reconnection":
            return out, "reconnect"

        if etype in {"interaction.completed", "interaction.cancelled", "interaction.canceled"}:
            delta = self._apply_cumulative_usage(ev.get("usage"))
            if delta is not None:
                out.append(LiveEvent("usage", usage=delta))
            return out, "terminal"

        if etype == "error":
            out.append(LiveEvent("error", text=self._format_error_event(ev)))
            return out, None

        # Safely ignore output.audio.start/stop, media.standby/active, step.*, etc.
        return out, None

    async def _reconnect(self) -> bool:
        if self._closing or not self.interaction_id or self.reconnects >= self.max_reconnects:
            return False
        self._reconnecting = True
        self._reconnect_ready.clear()
        try:
            with contextlib.suppress(Exception):
                await self._send_raw({"event_type": "interaction.disconnect"})
            await self._close_socket()
            await self._open_socket(self.interaction_id)
            self.reconnects += 1
            self._last_audio_at = self._clock()
            return True
        finally:
            self._reconnecting = False
            self._reconnect_ready.set()

    async def _next_wire_events(self) -> list[dict[str, Any]]:
        if self._pending_events:
            out = list(self._pending_events)
            self._pending_events.clear()
            return out
        ws = self._ws
        if ws is None:
            raise ProviderError("Gemini Live Interactions WebSocket is not connected")
        try:
            raw = await ws.recv()
        except ConnectionClosed as exc:
            raise ProviderError(f"closed ({exc.code}): {self._safe_error(exc.reason)}") from None
        return _decode_frame_events(raw)

    async def events(self) -> AsyncIterator[LiveEvent]:
        while not self._closing and not self._terminal:
            try:
                wire_events = await self._next_wire_events()
            except ProviderError as exc:
                if not self._closing:
                    yield LiveEvent("error", text=self._safe_error(str(exc)))
                yield LiveEvent("closed")
                return

            for ev in wire_events:
                translated, control = self._translate_event(ev)
                for item in translated:
                    yield item
                if control == "terminal":
                    self._terminal = True
                    yield LiveEvent("closed")
                    return
                if control == "reconnect":
                    try:
                        ok = await self._reconnect()
                    except ProviderError as exc:
                        yield LiveEvent("error", text=self._safe_error(str(exc)))
                        yield LiveEvent("closed")
                        return
                    if not ok:
                        yield LiveEvent("closed")
                        return
                    break
        yield LiveEvent("closed")

    async def close(self) -> None:
        self._closing = True
        task, self._keepalive_task = self._keepalive_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if self._ws is not None and not self._terminal and self._keepalive_error is None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    self._send_raw({"event_type": "interaction.complete"}),
                    timeout=DEFAULT_CLOSE_TIMEOUT_S,
                )
        self._terminal = True
        await self._close_socket()


def create(model: str, config, **kw) -> GeminiDuplexBackend:
    thinking_level = kw.pop("thinking_level", None)
    if thinking_level is None:
        raw_level = getattr(config, "live_thinking_level", "")
        if isinstance(raw_level, str) and raw_level.strip():
            thinking_level = raw_level.strip()
    return GeminiDuplexBackend(
        model or DEFAULT_MODEL,
        api_key=config.api_key("gemini"),
        base_url=config.base_url("gemini") or DEFAULT_BASE_URL,
        thinking_level=thinking_level,
        **kw,
    )
