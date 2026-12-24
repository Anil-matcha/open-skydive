# Adapted from OpenSkydive audio/windows_voice.py (MIT, see repository LICENSE).
import asyncio, time, re
from contextlib import aclosing
from openskydive.audio import windows_voice as v
from openskydive.audio.windows_voice import run_local,launch_first,quote,describe_command,packaged_apps
from continuous import Continuous

def local_plan(text: str) -> list[str] | None:
    shortcuts = {"Scroll down":"pagedown","Scroll up":"pageup","Switch to next tab":"ctrl+tab","Open new tab":"ctrl+t"}
    if text in shortcuts:
        return ["press " + shortcuts[text]]
    return v.local_plan(text)

async def listen(args, cfg, brain, new_brain, voice_plan, out, route, log):
    """Only final, addressed speech starts work. A stop request cancels pending action."""
    if args.voice_model:
        from openskydive.audio.fast_english import FastEnglish

        stt = FastEnglish(args.voice_model, args.voice_review_model)
    else:
        stt = v.make_stt(cfg.stt, cfg)
    continuous = args.voice_loop
    current = None
    complete = asyncio.Event()
    status = 1
    active_text = ""

    async def confirm(cmd, verdict):
        # A blocking input() in a worker thread keeps reading after cancellation
        # and can consume the next task's answer. Poll the console instead.
        import msvcrt

        while msvcrt.kbhit():
            msvcrt.getwch()
        out(f"Task: {active_text}")
        out(f"Confirm {describe_command(cmd)}? Press Y to allow or N to cancel (15 seconds).")
        deadline = time.monotonic() + 15
        try:
            while time.monotonic() < deadline and not brain.killswitch.stopped:
                if msvcrt.kbhit():
                    key = msvcrt.getwch().casefold()
                    if key == "y":
                        return True
                    if key in {"n", "\r", "\x1b"}:
                        break
                await asyncio.sleep(0.05)
        except OSError:
            pass
        out("No approval. Cancelling this task.")
        if current:
            current.cancel()
        return False

    if continuous and not args.voice_file:
        brain.gate.confirm = confirm
        brain.gate.confirmations = True

    async def run(text):
        nonlocal status
        started = time.monotonic()
        brain.interrupted.clear()
        try:
            plan = local_plan(text)
            if plan is None:
                launch = launch_first(text)
                if launch:
                    name, rest = launch
                    # Gate the launch as its own operation. The subsequent
                    # actions still receive the entire request for risk checks.
                    if not await run_local(["open " + quote(name)], brain, f"Open {name}", out):
                        status = 1
                        return
                    out(f"Launch requested after {time.monotonic() - started:.2f}s")
                    if re.fullmatch(r"(?:search|search for|send (?:a )?message(?: to)?)[.?! ]*", rest, re.I):
                        out("Missing details. Please say the complete search or message request.")
                        return
                    brain.hints.append(
                        f"Already requested launch of {name}. Check the new screen and allow it to load. "
                        "Do not repeat the launch. Complete the remaining steps only. "
                        "Ask if the target or message is unclear."
                    )
                out(f"Planning: {text}")
                result = await voice_plan(text)
                out(f"Result: {result.status} {result.error or result.summary or ''}")
                status = 0 if result.status in {"done", "asked"} else 1
            else:
                status = 0 if await run_local(plan, brain, text, out) else 1
            out(f"Action time: {time.monotonic() - started:.2f}s")
        except Exception as exc:
            status = 1
            out(f"Task failed: {type(exc).__name__}")
        finally:
            brain.executor.release_all()
            if not continuous:
                complete.set()

    def interrupt(stop):
        if stop:
            brain.killswitch.trigger("voice stop")
            complete.set()
        if current and not current.done():
            brain.interrupt("explicit voice cancellation")
            current.cancel()

    async def execute(text):
        nonlocal brain, current, active_text
        if complete.is_set() or brain.killswitch.stopped:
            return
        if current:
            brain = new_brain()
        if continuous and not args.voice_file:
            brain.gate.confirm = confirm
            brain.gate.confirmations = True
        active_text = text
        out("Heard (voice): " + text)
        current = asyncio.create_task(run(text))
        await current
        if status == 0 and local_plan(text) is not None:
            owner=getattr(route,"__self__",None)
            if owner is not None and hasattr(owner,"history"):
                owner.history.append((time.monotonic(),text[:300],"Local action requested"))
                owner.history=owner.history[-4:]
        out("Listening...")

    def on_error(reason):
        nonlocal status
        status = 3
        out(f"Speech recognition failed: {reason}")
        if not continuous:
            complete.set()

    def reset(stop):
        interrupt(stop)
        owner=getattr(route,"__self__",None)
        if owner is not None and hasattr(owner,"history"):
            owner.history.clear()

    pipe = Continuous(stt,brain.decider,route,execute,reset,on_error,log)
    source = v.wav_chunks(args.voice_file) if args.voice_file else v.mic_chunks()

    async def hear():
        async with aclosing(source):
            await pipe.run(source)
        complete.set()

    async def prepare_planner():
        warmup = getattr(brain.provider, "warmup", None)
        if warmup is not None:
            try:
                await warmup()
            except Exception as exc:
                out(f"Planner startup failed, will retry on demand: {type(exc).__name__}")

    async def prepare_apps():
        try:
            await asyncio.to_thread(packaged_apps)
        except Exception as exc:
            out(f"Store app lookup unavailable, will retry on demand: {type(exc).__name__}")

    out(f"Listening with {stt.name}. Say stop or press Esc twice to exit.")
    listener = asyncio.create_task(hear())
    planner = asyncio.create_task(prepare_planner()) if continuous else None
    apps = asyncio.create_task(prepare_apps()) if continuous else None
    try:
        while not complete.is_set() and not brain.killswitch.stopped:
            done, _ = await asyncio.wait([listener], timeout=0.1)
            if done:
                await listener
                break
        return 0 if brain.killswitch.stopped else status
    finally:
        workers = [worker for worker in (listener, current, planner, apps) if worker is not None]
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
