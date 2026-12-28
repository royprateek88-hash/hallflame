"""v2: memory (facts, preferences, task history) and what must never get into it."""

import asyncio
import json
import time
from types import SimpleNamespace as NS

import pytest

from hallflame.agent import core
from hallflame.agent.assistant import Assistant
from hallflame.agent.backends import ToolCall, Turn
from hallflame.agent.core import Agent, Observation
from hallflame.agent.memory import PRIVATE_TASK, Memory, is_secret
from hallflame.agent.planner import Planner
from hallflame.agent.workflows import Store


def everything_in(folder) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in folder.rglob("*") if p.is_file())


def test_survives_a_restart_is_corrected_and_forgotten(tmp_path):
    a = Memory(tmp_path).remember("The user's manager is Asha")
    m = Memory(tmp_path)
    assert "Asha" in m.recall("who is my manager") and "Asha" in m.voice_text() and "Asha" in m.planner_text("x")
    assert m.remember("the user's manager is asha")["id"] == a["id"], "not twice"
    assert a["id"] not in m.voice_text() and a["id"] in m.recall("manager")
    b = m.remember("The user's manager is Ravi", replaces=a["id"])
    assert [e["text"] for e in m.entries("fact")] == ["The user's manager is Ravi"]
    assert m.forget([f"[{b['id']}]"]) and "Ravi" not in everything_in(tmp_path) and m.voice_text() == ""
    assert m.forget(["nope"]) == []


@pytest.mark.parametrize("text, secret", [
    ("my password is hunter2", True), ("mera password hunter2 hai", True), ("wifi password: x", True), ("PIN 4321", True),
    ("the pin is 4321", True), ("card 4111 1111 1111 1111", True), ("mera पासवर्ड abc", True), ("otp 123456", True),
    ("my password manager is Bitwarden", False), ("pin the Chrome tab", False), ("call me on 98765 43210", False),
    ("open the password settings", False), ("spinning is fun", False)])
def test_secrets(tmp_path, text, secret):
    assert is_secret(text) is secret
    m = Memory(tmp_path)
    m.add_task(text, "done")
    if secret:
        with pytest.raises(ValueError):
            m.remember(text)
        assert m.entries("task")[0]["text"] == PRIVATE_TASK


def test_damaged_lines_cost_only_themselves(tmp_path):
    m = Memory(tmp_path)
    m.remember("one")
    with (tmp_path / "facts.jsonl").open("a", encoding="utf-8") as f:
        f.write('{broken\n[]\n{"id": 3}\n{"id":"a","text":"b","at":"x"}\n')
    m.remember("two")
    assert [e["text"] for e in m.entries("fact")] == ["one", "two"]


def test_yesterday_comes_from_the_history(tmp_path):
    m = Memory(tmp_path)
    for text, ago in (("make the sales report", 86400), ("open spotify", 0)):
        m._add("task", {"text": text, "outcome": "done", "at": time.time() - ago})
    out = m.recall("", "yesterday")
    assert "sales report" in out and "spotify" not in out
    assert "nothing in memory" in m.recall("", "2020-01-01")
    assert "nothing matches" in m.recall("kuch aur"), "the model gets to read what there is"


def test_last_time_reaches_the_planner(tmp_path):
    m = Memory(tmp_path)
    m.add_task("export the sales report as pdf", "failed", why="the Export button is greyed out")
    assert "greyed out" in m.planner_text("export the sales report as pdf")
    assert m.planner_text("export the holiday photos") == ""
    m.add_task("export the sales report as pdf", "done", steps='- click "Print"')
    text = m.planner_text("export the sales report as pdf")
    assert 'click "Print"' in text and "greyed out" not in text


def test_the_same_profile_three_times_is_asked_about_once(tmp_path):
    m = Memory(tmp_path)
    for name, ask in (("Home", False), ("Work", False), ("Work", False), ("Work", True), ("Work", False)):
        m.add_task("open chrome", "done", profile=name)
        assert ("Work" in m.habit()) is ask


def test_forget_everything_needs_a_second_yes(tmp_path, monkeypatch):
    a = assistant(tmp_path)
    call(a, "remember", text="x y", kind="fact")
    assert call(a, "forget_memory", everything=True).startswith("nothing deleted yet")
    assert call(a, "forget_memory", everything=True).startswith("nothing deleted yet"), "the model called twice"
    now = time.monotonic()
    monkeypatch.setattr("hallflame.agent.memory.time", NS(monotonic=lambda: now + 10, time=time.time))
    assert call(a, "forget_memory", everything=True).startswith("deleted all")
    assert "x y" not in everything_in(tmp_path)


# ---------------------------------------------------------------- through the assistant


class Brain:
    name = "fake"

    def __init__(self, *calls):
        self.calls, self.seen = list(calls), []

    async def next_actions(self, history):
        self.seen.append(history[-1].text)
        return Turn(role="model", tool_calls=[ToolCall("1", *self.calls.pop(0))])


def assistant(folder, *calls, ok=True):
    async def allow(_r):
        return ok

    agent = Agent(allow, lambda _s: None)

    async def observe(**_k):
        return Observation("Window: x", None)

    agent.observe = observe
    return Assistant(agent, Planner(agent, Brain(*calls)), Store(folder / "wf"), None, Memory(folder / "memory"))


def call(a, tool, /, heard="", **args):
    out, a._task = [], None

    async def go():
        async def reply(r):
            out.append(r)
        await a.handle(tool, args, reply, heard=heard)
        if a._task:
            await asyncio.wait({a._task})
    asyncio.run(go())
    return out[0]


@pytest.fixture
def desk(monkeypatch):
    """No real windows: typing goes nowhere, and `desk.password` says whether the field is a password box."""
    d = NS(password=False)
    monkeypatch.setattr(core, "_dispatch", lambda name, *_a: "ok")
    monkeypatch.setattr(core, "_is_password", lambda _c: d.password)
    monkeypatch.setattr(core, "_front_window", lambda: None)
    monkeypatch.setattr(core, "_front_title", lambda: "")
    return d


@pytest.mark.parametrize("ok", [True, False])
def test_nothing_from_a_password_field_reaches_the_files(tmp_path, desk, ok):
    desk.password = True
    a = assistant(tmp_path, ("type_text", {"text": "hunter2"}), ("done", {"summary": "typed hunter2"}), ok=ok)
    call(a, "do_task", heard="log in with hunter2", task="log in with hunter2")
    entry, = a.memory.entries("task")
    assert entry["text"] == PRIVATE_TASK and "hunter2" not in everything_in(tmp_path)
    call(a, "type_here", heard="type hunter2", text="hunter2", said="type hunter2")
    assert "hunter2" not in everything_in(tmp_path)


def test_a_task_that_needed_an_ok_keeps_no_details(tmp_path, desk):
    a = assistant(tmp_path, ("hotkey", {"keys": "ctrl+enter"}), ("done", {"summary": "sent"}))
    call(a, "do_task", task="send the secret plan to Asha")
    assert a.memory.entries("task")[0]["text"] == PRIVATE_TASK and "secret plan" not in everything_in(tmp_path)


def test_typed_text_stays_out_but_the_task_is_kept(tmp_path, desk):
    a = assistant(tmp_path, ("type_text", {"text": "dear diary"}), ("done", {"summary": "ok"}))
    call(a, "do_task", task='write "dear diary" in the note')
    text = everything_in(tmp_path)
    entry, = a.memory.entries("task")
    assert "dear diary" not in text and entry["text"] == "write (text) in the note"
    assert entry["outcome"] == "done" and "type_text" in entry["steps"]


def test_private_apps_stay_out(tmp_path, desk, monkeypatch):
    from hallflame.perception import private

    monkeypatch.setattr(private, "_names", ("HDFC Bank",))
    a = assistant(tmp_path, ("done", {"summary": "ok"}))
    call(a, "do_task", task="check my balance in hdfc bank")
    assert "balance" not in everything_in(tmp_path)


def test_preference_reaches_the_task_brain_and_grants_nothing(tmp_path, desk):
    a = assistant(tmp_path, ("done", {"summary": "ok"}))
    call(a, "remember", text="Always use the Work Chrome profile", kind="preference")
    call(a, "do_task", task="open the invoices sheet")
    assert "Always use the Work Chrome profile" in a.planner.backend.seen[0]
    assert "Work" not in a.agent.task_text


def test_failed_and_replaced_tasks_are_kept_too(tmp_path, desk):
    a = assistant(tmp_path, ("done", {"success": False, "summary": "no such menu"}))
    call(a, "do_task", task="find the hidden menu")

    async def forever(*_a, **_k):
        await asyncio.sleep(60)

    async def go():
        a.planner.run = forever

        async def reply(_r):
            pass
        await a.handle("do_task", {"task": "a long search"}, reply)
        await asyncio.sleep(0.05)
        a._task.cancel()
        await asyncio.wait({a._task})
    asyncio.run(go())
    first, second = a.memory.entries("task")
    assert (first["outcome"], first["why"]) == ("failed", "no such menu") and second["outcome"] == "cancelled"


def test_a_full_disk_doesnt_break_the_task(tmp_path, desk, monkeypatch):
    a = assistant(tmp_path, ("done", {"summary": "ok"}))
    monkeypatch.setattr(a.memory, "_write", lambda *_a: (_ for _ in ()).throw(OSError("full")))
    assert call(a, "do_task", task="open the sheet").startswith("done")
    assert call(a, "remember", text="x", kind="fact").startswith("error: the memory files")


def test_memory_window(tmp_path):
    from PySide6.QtWidgets import QApplication

    from hallflame.overlay.memory import MemoryWindow

    app = QApplication.instance() or QApplication([])
    m = Memory(tmp_path)
    w = MemoryWindow(m)
    w.refresh()
    assert not w.wipe.isEnabled() and not w.delete.isEnabled()
    m.remember("one")
    m.remember("two", "preference")
    w.refresh()
    assert [w.list.item(i).text() for i in range(4)] == ["Preferences", "two", "Facts", "one"]
    w.list.item(1).setSelected(True)
    w.delete.click()
    assert not m.entries("preference") and m.entries("fact")
    w.wipe.click()
    assert m.entries("fact"), "one click is not enough"
    w.wipe.click()
    assert not m.entries("fact") and app is not None
