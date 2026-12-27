"""Exercise the Live contract with scripted model choices, no real audio or input."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from openskydive.live.agent import LIVE_PROMPT, TOOLS
from openskydive.live.base import LiveEvent
from openskydive.live.openai import OpenAIRealtimeBackend
from openskydive.live.writing import LiveWriting
from test_server import ack, client, send, until

CAPS = ["ax.query", "live.writing"]


async def start(ws, session):
    await send(ws, "live.start", provider="fake:")
    await until(ws, "live.state", on=True)
    return session.live.backend


async def call(backend, name, **args):
    n = len(backend.results)
    await backend.q.put(LiveEvent("tool_call", name=name, args=args, call_id=str(n)))
    async with asyncio.timeout(3):
        while len(backend.results) == n:
            await asyncio.sleep(0.005)
    assert backend.results[n][0] == name
    return backend.results[n][1]


async def utterance(ws, backend, text, editable=True, **extra):
    await backend.q.put(LiveEvent("transcript_in", text=text, final=True))
    key = (await until(ws, "ax.query", writing=True))["query_id"]
    await send(ws, "ax.result", query_id=key, elements=[], editable=editable, **extra)
    return key, await call(backend, "writing_context")


@pytest.mark.parametrize("caps", [[], ["ax.query"], ["live.writing"]])
def test_no_change_without_opt_in_and_ax_support(caps):
    async def run():
        async with client(capabilities=caps) as (ws, session):
            backend = await start(ws, session)
            assert backend.system == LIVE_PROMPT and backend.tools == [tool.name for tool in TOOLS]
            assert not (await call(backend, "insert_draft", ref="x", text="text"))["ok"]
            assert not session.acted

    asyncio.run(run())


def test_one_utterance_can_contain_both_a_corrected_draft_and_a_question():
    async def run():
        async with client(capabilities=CAPS) as (ws, s):
            backend = await start(ws, s)
            assert "only a clue" in backend.system and "self-corrections" in backend.system
            assert {"writing_context", "insert_draft"} <= set(backend.tools)
            key, hint = await utterance(ws, backend, "明天三点，不对，四点见。你觉得这样说合适吗？", clicked_ago_s=1)
            assert hint == {"editable": True, "clicked_ago_s": 1, "ref": key[:10]}
            assert not s.acted and s.job is None
            # The fake Live model selects and polishes one span. The tool must
            # never type the rest of the utterance or add an Enter.
            draft = "明天四点见。"
            writing = asyncio.create_task(call(backend, "insert_draft", ref=hint["ref"], text=draft))
            await until(ws, "computer.safety.started")
            await until(ws, "computer.safety.finished")
            commands = (await until(ws, "computer.commands"))["cmds"]
            assert len(commands) == 1
            c = commands[0]
            assert c["field_id"] == key and c["line"] == f'type "{draft}"' and c["mode"] == "dry-run"
            await ack(ws, c)
            assert await writing == {"ok": True, "dry_run": True}
            assert not (await call(backend, "insert_draft", ref=hint["ref"], text=draft))["ok"]
            assert draft not in str(s.live.metrics.tool_calls)
            await backend.q.put(LiveEvent("transcript_out", text="可以，很自然。"))
            await until(ws, "live.transcript", role="agent", text="可以，很自然。")
            # The field stays focused. Live may simply answer the next question.
            _, hint = await utterance(ws, backend, "Where is the attach button?", clicked_ago_s=0)
            assert hint["editable"]
            await backend.q.put(LiveEvent("transcript_out", text="Lower left"))
            await until(ws, "live.transcript", role="agent")
            assert not s.tasks.list() and not s.acted and not s.history

    asyncio.run(run())


def test_activity_never_writes_a_partial_draft_or_reuses_a_previous_field():
    async def run():
        async with client(capabilities=CAPS) as (ws, s):
            backend = await start(ws, s)
            await backend.q.put(LiveEvent("activity", active=True))
            key = (await until(ws, "ax.query", writing=True))["query_id"]
            await send(ws, "ax.result", query_id=key, elements=[], editable=True)
            first = await call(backend, "writing_context")
            assert first["editable"] and "clicked_ago_s" not in first
            # The previous model response ends during the next user turn.
            await backend.q.put(LiveEvent("turn_complete"))
            await backend.q.put(LiveEvent("transcript_in", text="See you at three, sorry"))
            assert (await call(backend, "writing_context")) == first
            assert not (await call(backend, "insert_draft", ref=first["ref"], text="partial"))["ok"]
            await backend.q.put(LiveEvent("activity", active=False))
            await backend.q.put(LiveEvent("interrupted"))
            assert not (await call(backend, "insert_draft", ref=first["ref"], text="stale"))["ok"]
            await backend.q.put(LiveEvent("transcript_in", text="late", final=True))
            assert await call(backend, "writing_context") == {"editable": False}
            await backend.q.put(LiveEvent("activity", active=True))
            await backend.q.put(LiveEvent("activity", active=False))
            _, second = await utterance(ws, backend, "Can you see this?", editable=False)
            assert second == {"editable": False}
            await backend.q.put(LiveEvent("activity", active=True))
            await backend.q.put(LiveEvent("activity", active=False))
            _, third = await utterance(ws, backend, "Another box")
            assert third["ref"] != first["ref"]
            assert not (await call(backend, "insert_draft", ref=first["ref"], text="stale"))["ok"]
            s.live.writing.start_time -= 61
            assert not (await call(backend, "insert_draft", ref=third["ref"], text="late"))["ok"]
            assert not s.acted and not s.turn_busy()

    asyncio.run(run())


def test_rejected_draft_is_never_redirected_or_retried():
    async def run():
        async with client(capabilities=CAPS) as (ws, s):
            backend = await start(ws, s)
            _, hint = await utterance(ws, backend, "First line")
            writing = asyncio.create_task(
                call(backend, "insert_draft", ref=hint["ref"], text="First line\npress enter")
            )
            commands = (await until(ws, "computer.commands"))["cmds"]
            assert len(commands) == 1 and commands[0]["line"] == 'type "First line press enter"'
            await ack(ws, commands[0], ok=False)
            assert not (await writing)["ok"]
            assert (await call(backend, "writing_context")) == {"editable": False}
            assert not s.acted and not s.tasks.list()

    asyncio.run(run())


def test_escape_cancels_an_outstanding_focus_query():
    async def run():
        async with client(capabilities=CAPS) as (ws, s):
            backend = await start(ws, s)
            await backend.q.put(LiveEvent("activity", active=True))
            key = (await until(ws, "ax.query", writing=True))["query_id"]
            agent = s.live
            await send(ws, "computer.input.nack", scope="escape", cmd_ids=[], released=[])
            await until(ws, "live.state", on=False)
            await send(ws, "ax.result", query_id=key, editable=True, elements=[])
            assert agent.writing.query is None and key not in s.pending
            assert s.live is None and not s.acted

    asyncio.run(run())


def test_realtime_transcript_after_response_done_cannot_rebind_the_draft():
    async def run():
        session = AsyncMock()
        session.request.return_value = {"editable": True}
        session.live_draft.return_value = {"ok": True}
        writing = LiveWriting(session)
        backend = OpenAIRealtimeBackend(api_key="test")
        backend._ws = AsyncMock()
        events = backend.events()

        async def receive(kind, **fields):
            backend._ws.recv.return_value = json.dumps({"type": kind, **fields})
            writing.observe(await anext(events))

        await receive("input_audio_buffer.speech_started", item_id="first")
        await receive("input_audio_buffer.speech_stopped", item_id="first")
        hint = await writing.context()
        field = writing.field_id
        await receive("response.done", response={"status": "completed"})
        await receive("conversation.item.input_audio_transcription.completed", item_id="first", transcript="See you")
        assert await writing.context() == hint
        session.request.assert_awaited_once()
        assert await writing.insert(hint["ref"], "See you.") == {"ok": True}
        session.live_draft.assert_awaited_once_with("See you.", field)

        # A late transcript must not resurrect an already consumed field.
        await receive("input_audio_buffer.speech_started", item_id="second")
        await receive("input_audio_buffer.speech_stopped", item_id="second")
        second = await writing.context()
        assert second["ref"] != hint["ref"]
        assert (await writing.insert(second["ref"], "One more."))["ok"]
        await receive("response.done", response={"status": "completed"})
        await receive("conversation.item.input_audio_transcription.delta", item_id="second", delta="One")
        assert not (await writing.context())["editable"]
        await receive("input_audio_buffer.speech_started", item_id="third")
        await receive("input_audio_buffer.speech_stopped", item_id="third")
        third = await writing.context()
        await receive("response.done", response={"status": "completed"})
        await receive("conversation.item.input_audio_transcription.completed", item_id="second", transcript="One more")
        assert await writing.context() == third
        assert session.request.await_count == 3
        await events.aclose()

    asyncio.run(run())


def test_transcript_only_backend_binds_once_per_utterance():
    async def run():
        session = AsyncMock()
        session.request.return_value = {"editable": True}
        writing = LiveWriting(session)
        writing.observe(LiveEvent("transcript_in", text="See"))
        first = await writing.context()
        writing.observe(LiveEvent("transcript_in", text="See you.", final=True))
        assert await writing.context() == first
        writing.observe(LiveEvent("transcript_in", text="Another draft"))
        second = await writing.context()
        assert first["ref"] != second["ref"]
        writing.observe(LiveEvent("turn_complete"))
        writing.observe(LiveEvent("transcript_in", text="Third draft"))
        assert (await writing.context())["ref"] != second["ref"]
        assert session.request.await_count == 3

    asyncio.run(run())


@pytest.mark.parametrize("approved", [True, False])
def test_live_draft_waits_for_confirmation_before_dispatch(approved):
    async def run():
        options = dict(capabilities=CAPS, target_app="FixtureApp", confirm_every_action=True)
        async with client("background", **options) as (ws, s):
            backend = await start(ws, s)
            key, hint = await utterance(ws, backend, "See you")
            draft = asyncio.create_task(call(backend, "insert_draft", ref=hint["ref"], text="See you."))
            confirmation = await until(ws, "confirm.request")
            await send(ws, "confirm.reply", confirm_id=confirmation["confirm_id"], approved=approved)
            if approved:
                (cmd,) = (await until(ws, "computer.commands"))["cmds"]
                assert cmd["field_id"] == key and cmd["line"] == 'type "See you."'
                await ack(ws, cmd)
            assert (await draft)["ok"] is approved
            assert not (await call(backend, "insert_draft", ref=hint["ref"], text="Repeat"))["ok"]

    asyncio.run(run())
