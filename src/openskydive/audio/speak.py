"""Spoken replies for the command line (`run --speak`).

The macOS app speaks for itself. Without it, `say` lines and results were only
printed, so a voice user heard nothing back. This reads the agent's replies and
the Windows voice loop's prompts aloud with the system's own voice, on the
device, no key:

- Windows: System.Speech in one long-lived PowerShell (no extra package).
- macOS: `say`.
- Linux: `spd-say -w` or `espeak-ng`, when installed.

While it speaks (and briefly after), the Windows voice loop mutes the
microphone so the agent does not hear itself as a new command.
"""

from __future__ import annotations

import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing

from ..brain.loop import Printer

# The microphone stays muted this long after speech, so the room's echo is not a command.
MIC_TAIL_S = 0.6

WINDOWS_SPEAK_LOOP = (
    "Add-Type -AssemblyName System.Speech;"
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
    "$s.Rate = 1;"
    "while (($l = [Console]::In.ReadLine()) -ne $null) {"
    "  if ($l.Trim()) { $s.Speak($l) }"
    "  [Console]::Out.WriteLine('spoken'); [Console]::Out.Flush()"
    "}"
)


class Speaker:
    """Speaks one phrase at a time on a worker thread, in order."""

    def __init__(self, speak_one: Callable[[str], None], name: str, close: Callable[[], None] | None = None):
        self.name = name
        self._speak_one = speak_one
        self._close = close
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._active = threading.Event()
        self._quiet_at = 0.0
        self._thread = threading.Thread(target=self._worker, name="speaker", daemon=True)
        self._thread.start()

    def say(self, text: str) -> None:
        text = " ".join(str(text).split())
        if text:
            self._lines.put(text)

    def speaking(self) -> bool:
        """True while a phrase is queued or playing, and for MIC_TAIL_S after."""
        return self._active.is_set() or not self._lines.empty() or time.monotonic() < self._quiet_at

    def close(self, wait_s: float = 15.0) -> None:
        """Let queued phrases finish (up to `wait_s`), then stop."""
        deadline = time.monotonic() + wait_s
        while self.speaking() and time.monotonic() < deadline:
            time.sleep(0.05)
        self._lines.put(None)
        self._thread.join(timeout=1)
        if self._close:
            self._close()

    def _worker(self) -> None:
        while (text := self._lines.get()) is not None:
            self._active.set()
            try:
                self._speak_one(text)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass  # a failed phrase never stops the agent
            finally:
                self._quiet_at = time.monotonic() + MIC_TAIL_S
                self._active.clear()


def _windows_speaker() -> Speaker:
    proc = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_SPEAK_LOOP],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    def speak_one(text: str) -> None:
        proc.stdin.write(text + "\n")
        proc.stdin.flush()
        proc.stdout.readline()  # 'spoken' once the phrase has played

    def close() -> None:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()

    return Speaker(speak_one, "Windows voice", close)


def _command_speaker(argv: list[str], name: str) -> Speaker:
    def speak_one(text: str) -> None:
        # "--" ends options, so text starting with "-" is still spoken, not parsed.
        subprocess.run([*argv, "--", text], check=False, timeout=60, stdout=subprocess.DEVNULL)

    return Speaker(speak_one, name)


def make_speaker(platform: str = sys.platform, which: Callable[[str], str | None] = shutil.which) -> Speaker:
    """The system voice for this platform; RuntimeError when there is none."""
    if platform == "win32":
        return _windows_speaker()
    if platform == "darwin":
        return _command_speaker(["say"], "macOS say")
    if which("spd-say"):
        return _command_speaker(["spd-say", "-w"], "spd-say")
    if which("espeak-ng"):
        return _command_speaker(["espeak-ng"], "espeak-ng")
    raise RuntimeError("no system voice found: install speech-dispatcher (spd-say) or espeak-ng")


# ------------------------------------------------------------ what to say
SAY = re.compile(r'^say: "(.*)"$')
RESULT = re.compile(r"^Result: (\w+) ?(.*)$")
REQUESTED_OPEN = re.compile(r'^Requested open "(.+)"')

# Voice-loop prompts: read as written (None), or replaced with a shorter phrase.
# Progress lines and ignored background speech stay silent.
PROMPTS = [
    (re.compile(r"^Missing details\."), "Please say the whole request."),
    (re.compile(r"^Incomplete command, please repeat the full request\.$"), "Please say the whole request."),
    (re.compile(r"^Heard an unfinished request:"), "Please say the whole request."),
    (re.compile(r"^Confirm .*\? Press Y"), "Press Y to allow, or N to cancel."),
    (re.compile(r"^(Command stopped|Task failed):"), "Sorry, that didn't work."),
    (re.compile(r"^Speech recognition failed:"), "Sorry, I didn't catch that."),
]

# A finished task is read aloud only when its summary is this short; longer ones say "Done."
MAX_SPOKEN_WORDS = 12


def result_phrase(status: str, summary: str | None = None) -> str | None:
    """How a finished task sounds; None when nothing more needs saying."""
    if status == "done":
        first = re.split(r"(?<=[.!?])\s+", (summary or "").strip(), maxsplit=1)[0]
        return first if first and len(first.split()) <= MAX_SPOKEN_WORDS else "Done."
    if status in ("error", "failed"):
        return "Sorry, that didn't work."
    if status in ("timeout", "max_turns", "unverified"):
        return "Sorry, I couldn't finish that."
    return None  # asked: SpeakingPrinter reads the question; stopped: the user stopped it


def spoken_text(line: str) -> str | None:
    """What to read aloud for one printed line, or None for log-only lines.

    A `say` line is read only when it asks the user something: the planner also
    uses `say` to narrate ("Opening Chrome"), which is noise when heard.
    """
    line = line.strip()
    if m := SAY.match(line):
        return m.group(1) if m.group(1).rstrip().endswith("?") else None
    if m := RESULT.match(line):
        return result_phrase(*m.groups())
    for pattern, phrase in PROMPTS:
        if pattern.match(line):
            return phrase or line
    return None


class SpeakingPrinter(Printer):
    """Prints like Printer and reads replies aloud: questions, problems and a short result."""

    def __init__(self, clock, speaker: Speaker, out=None):
        super().__init__(clock, out)
        self.speaker = speaker
        self._last = ""
        self._last_say = ""

    def __call__(self, msg: str) -> None:
        super().__call__(msg)
        line = msg.strip()
        if m := SAY.match(line):
            self._last_say = m.group(1)
        if m := RESULT.match(line):
            self.finish(*m.groups())
        else:
            self.speak(spoken_text(line))

    def finish(self, status: str, summary: str | None = None) -> None:
        """Speak a finished task. When it stopped to ask, read the planner's last `say`."""
        self.speak(self._last_say if status == "asked" else result_phrase(status, summary))
        self._last_say = ""

    def speak(self, text: str | None) -> None:
        if text and text != self._last:  # the same words twice in a row: once
            self._last = text
            self.speaker.say(text)


async def muted_while(
    source: AsyncIterator[tuple[bytes, int]], speaking: Callable[[], bool]
) -> AsyncIterator[tuple[bytes, int]]:
    """Pass microphone chunks through, as silence while `speaking()`."""
    async with aclosing(source):
        async for pcm, rate in source:
            yield (bytes(len(pcm)) if speaking() else pcm), rate
