import asyncio
import types

from openskydive.brain import RunResult
from openskydive.clock import ActionTiming
from openskydive.cli import build_parser
from openskydive.memory import LESSON_RULE, Memory, clean, run_with_memory
from openskydive.server.session import MEMORY_START
from openskydive.tasks import TaskStore


def test_remember_and_forget_are_answered_without_a_model(tmp_path):
    path = tmp_path / "memory.md"
    mem = Memory.load(path)
    assert mem.command("Remember that I like my coffee black.") == "Got it. I'll remember: I like my coffee black."
    assert "- I like my coffee black" in path.read_text(encoding="utf-8")
    assert Memory.load(path).preferences == ["I like my coffee black"]
    assert mem.command("Forget about my coffee.") == "Forgotten: I like my coffee black"
    assert Memory.load(path).preferences == []
    assert mem.command("forget my cat") == "I couldn't find that in my memory."
    assert mem.command("open notepad") is None


def test_secrets_are_never_stored(tmp_path):
    mem = Memory.load(tmp_path / "memory.md")
    assert "won't store" in mem.command("remember my password is hunter2")
    assert clean("key sk-ant-api03-abcdefghijklmnop1234 works") == "key works"
    mem.record("log in with token abc", "done", None, [], [])
    assert mem.tasks == []


def test_a_task_is_kept_with_its_steps_but_not_typed_text(tmp_path):
    path = tmp_path / "memory.md"
    mem = Memory.load(path)
    mem.record(
        "Open Notepad and write a greeting",
        "done",
        "Typed the greeting.",
        ['open "Notepad"', "wait 500", 'type "Dear Sam, my PIN is 4321"', "click 40 50"],
        ["lesson: Notepad opens on the main monitor", "the user seems busy"],
    )
    text = path.read_text(encoding="utf-8")
    assert "4321" not in text and "Dear Sam" not in text
    again = Memory.load(path)
    (task,) = again.tasks
    assert task.request == "Open Notepad and write a greeting" and task.result == "done. Typed the greeting."
    assert task.steps == ['open "Notepad"', "type (text not stored)", "click 40 50"]
    assert again.lessons == ["Notepad opens on the main monitor"]


def test_remember_that_turns_the_last_task_into_a_lesson(tmp_path):
    mem = Memory.load(tmp_path / "memory.md")
    assert mem.command("remember that") == "There is no finished task to remember yet."
    mem.record("minimize the sidebar", "done", None, ["click 12 300"], [])
    assert mem.command("Remember that.") == "Got it. I'll remember how I did: minimize the sidebar."
    assert mem.lessons == ['To "minimize the sidebar": click 12 300']


def test_stated_preferences_in_a_task_are_kept(tmp_path):
    mem = Memory.load(tmp_path / "memory.md")
    mem.record("I use Chrome for GitHub", "done", None, [], [])
    assert mem.preferences == ["I use Chrome for GitHub"]


def test_context_puts_similar_tasks_first_with_their_steps(tmp_path):
    mem = Memory.load(tmp_path / "memory.md")
    mem.record("merge the pull request on GitHub", "done", None, ['open "Chrome"', "click 900 600"], [])
    mem.record("check the weather", "done", None, [], [])
    ctx = mem.context("merge my GitHub pull request")
    assert (
        "Similar earlier task: 'merge the pull request on GitHub' (done). Steps: open \"Chrome\"; click 900 600" in ctx
    )
    assert "Recent tasks (newest first): check the weather (done)" in ctx
    assert mem.context("").count("Similar") == 0


def test_memory_caps_keep_the_file_small(tmp_path):
    mem = Memory.load(tmp_path / "memory.md")
    for i in range(80):
        mem.record(f"task number {i}", "done", None, [f"click {i} {i}"] * 30, [])
    again = Memory.load(tmp_path / "memory.md")
    assert len(again.tasks) == 50 and again.tasks[0].request == "task number 79"
    assert len(again.tasks[0].steps) == 12


class _FakeBrain:
    def __init__(self, dry_run=False, notes=()):
        self.hints, self.private_hints, self.printed = [], [], []
        self.cfg = types.SimpleNamespace(dry_run=dry_run)
        self.tasks = TaskStore(":memory:")
        self._notes = notes
        self.ran = []
        self.print = self.printed.append

    async def run(self, task):
        self.ran.append(task)
        t = self.tasks.add(task, activate=True)
        for n in self._notes:
            self.tasks.note(n, t.id)
        return RunResult("done", summary="ok", timings=[ActionTiming(1, 1, 'open "Chrome"')])


def test_run_with_memory_hints_privately_and_learns(tmp_path):
    mem = Memory.load(tmp_path / "memory.md")
    mem.command("remember I use Chrome")
    brain = _FakeBrain(notes=["lesson: the merge button is green"])
    result = asyncio.run(run_with_memory(brain, "open GitHub", mem))
    assert result.status == "done" and brain.ran == ["open GitHub"]
    (private,) = brain.private_hints
    assert MEMORY_START in private and "I use Chrome" in private and private in brain.hints
    assert LESSON_RULE in brain.hints and LESSON_RULE not in brain.private_hints
    again = Memory.load(tmp_path / "memory.md")
    assert again.tasks[0].steps == ['open "Chrome"'] and again.lessons == ["the merge button is green"]


def test_run_with_memory_answers_remember_without_running(tmp_path):
    brain = _FakeBrain()
    result = asyncio.run(run_with_memory(brain, "remember that I like tea", Memory.load(tmp_path / "m.md")))
    assert result.status == "done" and "I like tea" in result.summary and brain.ran == []


def test_dry_run_reads_but_never_writes(tmp_path):
    path = tmp_path / "memory.md"
    asyncio.run(run_with_memory(_FakeBrain(dry_run=True), "open GitHub", Memory.load(path)))
    assert not path.exists()
    assert asyncio.run(run_with_memory(_FakeBrain(), "x", None)).status == "done"


def test_run_has_memory_options():
    args = build_parser().parse_args(["run", "--text", "x", "--memory"])
    assert args.memory is True and args.memory_file is None
    assert build_parser().parse_args(["run", "--text", "x", "--memory-file", "m.md"]).memory_file == "m.md"
