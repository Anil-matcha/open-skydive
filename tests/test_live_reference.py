"""Reference frames reach only the realtime backend, never the action surface."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image

from openskydive.live.fake import FakeLiveBackend
from openskydive.live.reference import ReferenceWindow
from openskydive.server.session import HEADER
from test_server import client, send, until


def jpeg(color, size=(120, 80)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def reference(seq, payload):
    return HEADER.pack(4, 0.25, seq) + payload


def test_moving_preview_reaches_live_even_when_desktop_is_static(monkeypatch):
    async def run():
        delivered = asyncio.Queue()

        async def record(self, frame, note=""):
            await delivered.put((frame, note))
            return True

        monkeypatch.setattr(FakeLiveBackend, "send_frame", record)
        monkeypatch.setattr(FakeLiveBackend, "max_fps", 30.0)
        async with client() as (ws, s):
            await send(ws, "live.start", provider="fake:", reference_window=True)
            await until(ws, "live.state", on=True, reference_window=True)
            agent = s.live
            agent.idle_gap_s = 0.05
            original = s.ring.newest()
            first, note = await asyncio.wait_for(delivered.get(), 2)
            assert first is original and not note
            assert "REFERENCE - VIEW ONLY" in agent.backend.system
            for seq, color in enumerate(["red", "green", "blue"], start=1):
                await ws.send(reference(seq, jpeg(color)))
                combined, note = await asyncio.wait_for(delivered.get(), 2)
                assert "view-only" in note
                assert combined.width > original.width and combined.height == original.height
                assert combined.seq == original.seq and s.ring.latest(20) == [original]
                with Image.open(BytesIO(combined.jpeg)) as image:
                    assert min(image.getpixel((32, 32))) > 245  # unchanged white desktop
                    pixel = image.getpixel((original.width + 80, 55))
                    assert pixel.index(max(pixel)) == seq - 1
            # A stop must send a fresh, uncropped desktop even when unchanged.
            await ws.send(reference(4, b""))
            plain, note = await asyncio.wait_for(delivered.get(), 2)
            assert plain is original and not note
            assert agent.reference.image is None
            await send(ws, "live.stop")
            await until(ws, "live.state", on=False)
            assert agent.closed and not s.acted

    asyncio.run(run())


@pytest.mark.parametrize(
    ("create", "request_window"),
    [({}, False), ({"capture": "app"}, True), ({"target_app": "FixtureApp"}, True)],
)
def test_refuses_without_negotiation_or_in_private_mode(create, request_window):
    async def run():
        async with client(**create) as (ws, s):
            original = s.ring.newest()
            await ws.send(reference(1, jpeg("red")))
            await until(ws, "error", code="bad_event")
            await send(ws, "live.start", provider="fake:", reference_window=request_window)
            assert "reference_window" not in await until(ws, "live.state", on=True)
            await ws.send(reference(2, jpeg("blue")))
            await until(ws, "error", code="bad_event")
            assert s.live.reference.image is None and s.ring.newest() is original
            await send(ws, "live.stop")
            await until(ws, "live.state", on=False)

    asyncio.run(run())


def test_reference_does_not_survive_escape_or_reconnect():
    async def run():
        async with client() as (ws, s):
            await send(ws, "live.start", provider="fake:", reference_window=True)
            await until(ws, "live.state", on=True)
            agent = s.live
            s.media(reference(1, jpeg("green")))
            assert agent.reference.revision == 1
            await send(ws, "computer.input.nack", scope="escape", cmd_ids=[], released=[])
            await until(ws, "live.state", on=False)
            assert agent.reference.image is None
            await send(ws, "live.start", provider="fake:", reference_window=True)
            await until(ws, "live.state", on=True)
            assert s.live.reference.revision == 0
            await send(ws, "live.stop")
            await until(ws, "live.state", on=False)

    asyncio.run(run())


def test_reference_is_bounded_expires_and_will_not_replay():
    ref = ReferenceWindow()
    ref.receive(1, jpeg("red"))
    assert ref.revision == 1
    ref.expires = 0
    assert ref.revision == 0 and ref.image is None
    for seq, bad in enumerate([b"not JPEG", jpeg("blue", (481, 20)), b"x" * (256 * 1024 + 1)], start=2):
        with pytest.raises(ValueError):
            ref.receive(seq, bad)
        assert ref.revision == 0
    with pytest.raises(ValueError):
        ref.receive(1, jpeg("blue"))
