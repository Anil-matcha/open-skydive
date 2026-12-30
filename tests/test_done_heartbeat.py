import asyncio
from dataclasses import replace

import pytest

from openskydive.decide.fake import FakeDecider

from test_brain import clicks, make


def run_on_heartbeat(score, *, late=None, block=False, cancel=False, change_twice=False):
    checked = []
    verifying = asyncio.Event()

    class Judge(FakeDecider):
        async def decide(self, questions, *, images=(), **kwargs):
            if questions[0].name == "step_done":
                frame = images[0]
                checked.append(frame.jpeg)
                verifying.set()
                if cancel:
                    await asyncio.Event().wait()
                if score is None:
                    raise TimeoutError("offline verifier")
                self.answers["step_done"] = score if len(checked) == 1 else late
                if late is not None and len(checked) == 1:
                    brain.ring.push(replace(frame, t=frame.t + 1, changed=True, jpeg=b"response"))
                    if block:
                        await asyncio.Event().wait()
                elif change_twice:
                    brain.ring.push(replace(frame, t=frame.t + 1, changed=True, jpeg=b"newer"))
            return await super().decide(questions, images=images, **kwargs)

    brain, provider, backend, _ = make(
        ["click 10 10\n", 'done "selected"\n'],
        decider=Judge({"risk": 0}),
        max_turns=2,
        dry_run=False,
        early_done_threshold=None,
        app_response_timeout_s=0.05,
    )
    initial = brain.ring.newest()

    async def run():
        before = asyncio.all_tasks()
        task = asyncio.create_task(brain.run("select the row"))
        while not clicks(backend) and not task.done():
            await asyncio.sleep(0)
        brain.ring.push(replace(initial, t=brain.clock.now() + 0.01, changed=False))
        if cancel:
            await verifying.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            result = None
        else:
            result = await task
        assert len(clicks(backend)) == 1 and len(provider.calls) == 2
        assert asyncio.all_tasks() <= before
        return result

    return asyncio.run(asyncio.wait_for(run(), 2)), checked


def test_done_rechecks_when_late_response_invalidates_a_positive_verdict():
    result, checked = run_on_heartbeat(0.9, late=0.1)
    assert len(checked) == 2 and checked[-1] == b"response"
    assert result.status == "unverified" and result.verified_p == 0.1


def test_done_waits_for_late_success_after_a_negative_verdict():
    result, checked = run_on_heartbeat(0.1, late=0.9)
    assert len(checked) == 2 and checked[-1] == b"response"
    assert result.status == "done" and result.verified_p == 0.9


def test_done_cancels_the_superseded_verdict():
    result, checked = run_on_heartbeat(0.1, late=0.9, block=True)
    assert len(checked) == 2 and result.status == "done"


def test_second_change_cannot_use_an_old_verdict_or_start_a_third_check():
    result, checked = run_on_heartbeat(0.1, late=0.9, change_twice=True)
    assert len(checked) == 2 and result.status == "unverified"


def test_missing_verdict_does_not_replay_the_action():
    result, checked = run_on_heartbeat(None)
    assert len(checked) == 1 and result.status == "unverified"


def test_done_checks_an_unchanged_screen_once():
    result, checked = run_on_heartbeat(0.9)
    assert len(checked) == 1 and result.status == "done"


def test_cancel_joins_both_the_verifier_and_the_frame_wait():
    run_on_heartbeat(0.9, cancel=True)


@pytest.mark.parametrize("new_pixels", [True, False], ids=["fresh-frame", "gate-timestamp-only"])
def test_a_positive_verdict_cannot_hide_a_late_failure(new_pixels):
    checked = []

    class Judge(FakeDecider):
        async def decide(self, questions, *, images=(), **kwargs):
            if questions[0].name == "step_done":
                checked.append(images[0].jpeg)
                self.answers["step_done"] = 0.7 if images[0].jpeg == original.jpeg else 0.1
            return await super().decide(questions, images=images, **kwargs)

    brain, _, backend, _ = make(
        ["click 10 10\n", 'done "checked"\n'],
        decider=Judge({"risk": 0}),
        max_turns=2,
        dry_run=False,
        early_done_threshold=0.8 if new_pixels else None,
        app_response_timeout_s=0.15,
    )
    original = brain.ring.newest()

    async def run():
        task = asyncio.create_task(brain.run("Keep the box checked"))
        while not clicks(backend) and not task.done():
            await asyncio.sleep(0)
        if new_pixels:
            brain.ring.push(replace(original, t=brain.clock.now() + 0.01, changed=False))
        else:
            original.meta["verified_t"] = brain.clock.now() + 0.01
        await asyncio.sleep(0.21)
        brain.ring.push(replace(original, jpeg=b"unchecked", t=brain.clock.now(), meta={}, changed=new_pixels))
        return await task

    result = asyncio.run(asyncio.wait_for(run(), 2))
    assert len(clicks(backend)) == 1
    assert result.status == "unverified" and checked[-1] == b"unchecked"
    if not new_pixels:
        assert len(checked) == 1
