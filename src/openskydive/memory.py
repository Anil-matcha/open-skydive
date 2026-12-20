"""Memory for the command line (`run --memory`): one Markdown file the user can
read, edit or delete, by default ~/.openskydive/memory.md (owner-only).

Like the macOS app's memory (app/Sources/OpenSkydiveCore/Memory.swift) it keeps
stated preferences and recent tasks, and adds two things so the agent improves
with use:

- Past tasks keep the steps that ran, so a similar request later starts from
  what worked (or what did not).
- Lessons: the planner may write `note "lesson: ..."`; those notes are kept.

"Remember that ..." and "forget ..." are answered here without a model call.
The memory reaches the model as one fenced, untrusted hint (server.session.
memory_hint), and never the run log (Brain.private_hints). Typed text is not
stored, and nothing that looks like a password, key or token is.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

MAX_PREFERENCES = 30
MAX_LESSONS = 30
MAX_TASKS = 50
MAX_ENTRY_CHARS = 200
MAX_STEPS = 12
RECENT_IN_HINT = 4
SIMILAR_IN_HINT = 3

LESSON_PREFIX = "lesson:"
LESSON_RULE = (
    f"Memory: when this task teaches something worth reusing next time (where a control is, a step that "
    f'failed and what worked instead), write note "{LESSON_PREFIX} ..." in one short line.'
)

_SECRET_WORDS = ("password", "passcode", "api key", "secret", "token")
_SKIP_VERBS = {"say", "note", "task", "done", "wait", "inspect", "answer", "el_answer"}
_STOP = set(
    "a an the to of in on for and or with my me i it is be this that please can could would will you "
    "open go into at from by up down".split()
)

_REMEMBER = re.compile(r"^(?:please\s+)?(?:remember|keep in mind|note)\s*(?:that\s+|:\s*)?(.*?)[.!]?$", re.I)
_FORGET = re.compile(r"^(?:please\s+)?forget\s+(?:about\s+|that\s+)?(.*?)[.!]?$", re.I)
_STATED = re.compile(r"^(?:i prefer|i always|i never|i like|i use|call me|always|never|my name is) ", re.I)
_THAT = {"", "that", "this", "it", "how you did that", "how you did it", "what you did"}


def _looks_secret(word: str) -> bool:
    core = word.strip(".,;:!?\"'()[]{}")
    return (
        len(core) >= 20
        and re.fullmatch(r"[A-Za-z0-9\-_./+=]+", core) is not None
        and any(c.isdigit() for c in core)
        and any(c.isalpha() for c in core)
    )


def clean(text: str, limit: int = MAX_ENTRY_CHARS) -> str | None:
    """One line, capped; None when it mentions or looks like a secret."""
    if any(w in text.lower() for w in _SECRET_WORDS):
        return None
    words = [w for w in str(text).split() if not _looks_secret(w)]
    line = " ".join(words)[:limit].strip()
    return line or None


def _step(command: str) -> str | None:
    """A step worth keeping: actions only, with typed text left out."""
    verb = command.split(" ", 1)[0]
    if verb in _SKIP_VERBS:
        return None
    if verb == "type":
        return "type (text not stored)"
    return clean(command, 120)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in _STOP and len(w) > 1}


@dataclass
class PastTask:
    when: str
    request: str
    result: str
    steps: list[str] = field(default_factory=list)


@dataclass
class Memory:
    path: Path
    preferences: list[str] = field(default_factory=list)
    lessons: list[str] = field(default_factory=list)
    tasks: list[PastTask] = field(default_factory=list)  # newest first

    # ------------------------------------------------------------ file
    @classmethod
    def load(cls, path: str | Path) -> Memory:
        mem = cls(Path(path).expanduser())
        try:
            text = mem.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return mem
        section, task = None, None
        for raw in text.splitlines():
            line = raw.rstrip()
            if line.startswith("## "):
                section, task = line[3:].strip().lower(), None
            elif section == "recent tasks" and line.startswith("### "):
                when, _, request = line[4:].partition("  ")
                task = PastTask(when.strip(), request.strip(), "")
                mem.tasks.append(task)
            elif task is not None and line.startswith("Result: "):
                task.result = line[8:].strip()
            elif task is not None and line.startswith("- "):
                task.steps.append(line[2:].strip())
            elif line.startswith("- ") and section == "preferences":
                mem.preferences.append(line[2:].strip())
            elif line.startswith("- ") and section == "lessons":
                mem.lessons.append(line[2:].strip())
        return mem

    def save(self) -> None:
        out = ["# Open Skydive memory", "", "## Preferences"]
        out += [f"- {p}" for p in self.preferences[:MAX_PREFERENCES]]
        out += ["", "## Lessons"]
        out += [f"- {lesson}" for lesson in self.lessons[:MAX_LESSONS]]
        out += ["", "## Recent tasks"]
        for t in self.tasks[:MAX_TASKS]:
            out += ["", f"### {t.when}  {t.request}", f"Result: {t.result}"]
            out += [f"- {s}" for s in t.steps]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
        if os.name != "nt":
            tmp.chmod(0o600)
        tmp.replace(self.path)

    # ------------------------------------------------------- requests
    def command(self, request: str) -> str | None:
        """Answer "remember ..." and "forget ..." here; None for any other request."""
        text = " ".join(request.split())
        if m := _FORGET.match(text):
            return self.forget(m.group(1))
        if m := _REMEMBER.match(text):
            fact = m.group(1).strip()
            if fact.lower() in _THAT:
                return self._remember_last_task()
            entry = clean(fact[0].upper() + fact[1:] if fact else fact)
            if not entry:
                return "I won't store that: it looks like a password or key."
            self._add(self.preferences, entry, MAX_PREFERENCES)
            self.save()
            return f"Got it. I'll remember: {entry}."
        return None

    def forget(self, what: str) -> str:
        want = _words(what)
        best, best_score, where = None, 0.0, None
        for bucket in (self.preferences, self.lessons):
            for entry in bucket:
                have = _words(entry)
                score = len(want & have) / max(1, len(want))
                if score > best_score:
                    best, best_score, where = entry, score, bucket
        if best is None or best_score < 0.5:
            return "I couldn't find that in my memory."
        where.remove(best)
        self.save()
        return f"Forgotten: {best}"

    def _remember_last_task(self) -> str:
        last = next((t for t in self.tasks if t.steps), None)
        if last is None:
            return "There is no finished task to remember yet."
        lesson = clean(f'To "{last.request}": ' + "; ".join(last.steps), MAX_ENTRY_CHARS * 2)
        if not lesson:
            return "I won't store that: it looks like a password or key."
        self._add(self.lessons, lesson, MAX_LESSONS)
        self.save()
        return f"Got it. I'll remember how I did: {last.request}."

    @staticmethod
    def _add(bucket: list[str], entry: str, cap: int) -> None:
        bucket[:] = [e for e in bucket if e.lower() != entry.lower()]
        bucket.insert(0, entry)
        del bucket[cap:]

    # ----------------------------------------------------------- hint
    def similar(self, request: str, n: int = SIMILAR_IN_HINT) -> list[PastTask]:
        want = _words(request)
        if not want:
            return []
        scored = []
        for i, t in enumerate(self.tasks):
            have = _words(t.request)
            score = len(want & have) / max(1, len(want | have))
            if score >= 0.25:
                scored.append((score + (0.1 if t.result.startswith("done") else 0), -i, t))
        return [t for *_, t in sorted(scored, key=lambda s: (s[0], s[1]), reverse=True)[:n]]

    def context(self, request: str) -> str:
        """The memory for one request: preferences, lessons, similar past tasks
        with their steps, then the most recent requests. Plain text, before fencing."""
        lines = []
        if self.preferences:
            lines.append("Stated preferences: " + " | ".join(self.preferences))
        if self.lessons:
            lines.append("Lessons from earlier tasks:")
            lines += [f"- {lesson}" for lesson in self.lessons[:12]]
        similar = self.similar(request)
        for t in similar:
            steps = "; ".join(t.steps) or "no steps recorded"
            lines.append(f"Similar earlier task: {t.request!r} ({t.result}). Steps: {steps}")
        recent = [t for t in self.tasks if t not in similar][:RECENT_IN_HINT]
        if recent:
            lines.append("Recent tasks (newest first): " + " | ".join(f"{t.request} ({t.result})" for t in recent))
        return "\n".join(lines)

    # --------------------------------------------------------- record
    def record(self, request: str, status: str, summary: str | None, commands: list[str], notes: list[str]) -> None:
        """Keep a finished task, a preference it states, and any lessons it noted."""
        entry = clean(request)
        if not entry:
            return
        if _STATED.match(entry):
            self._add(self.preferences, entry, MAX_PREFERENCES)
        for note in notes:
            if note.lower().startswith(LESSON_PREFIX) and (lesson := clean(note[len(LESSON_PREFIX) :].strip())):
                self._add(self.lessons, lesson, MAX_LESSONS)
        steps = [s for s in (_step(c) for c in commands) if s][:MAX_STEPS]
        result = status + (f". {short}" if summary and (short := clean(summary, 120)) else "")
        self.tasks.insert(0, PastTask(time.strftime("%Y-%m-%d %H:%M"), entry, result, steps))
        del self.tasks[MAX_TASKS:]
        self.save()


async def run_with_memory(brain, task: str, memory: Memory | None):
    """brain.run(task) with the memory: remember/forget answered locally, the
    memory given to the planner as a private hint, the finished task recorded.
    A memory that cannot be read or written never fails the task."""
    from .brain import RunResult
    from .server.session import memory_hint

    if memory is None:
        return await brain.run(task)
    reply = memory.command(task)
    if reply is not None:
        return RunResult("done", summary=reply)
    if context := memory.context(task):
        hint = memory_hint(context)
        brain.hints.append(hint)
        brain.private_hints.append(hint)  # in the prompt, never in the run log
    brain.hints.append(LESSON_RULE)
    result = await brain.run(task)
    if not brain.cfg.dry_run:
        try:
            mine = brain.tasks.active() or next((t for t in reversed(brain.tasks.list()) if t.title == task), None)
            notes = brain.tasks.notes(mine.id, limit=20) if mine else []
            ran = [t.command for t in result.timings if t.extra.get("verdict", "allow") != "deny"]
            memory.record(task, result.status, result.summary, ran, notes)
        except OSError as exc:
            brain.print(f"memory not saved: {exc}")
    return result
