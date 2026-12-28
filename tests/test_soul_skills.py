"""v2: who hallflame is (soul.md) and what you teach it (skills)."""

import asyncio
from types import SimpleNamespace as NS

import pytest

from hallflame.agent import soul as souls
from hallflame.agent.assistant import Assistant
from hallflame.agent.backends import ToolCall, Turn
from hallflame.agent.core import Observation
from hallflame.agent.planner import Planner
from hallflame.agent.skills import Skill, SkillStore, hints_from
from hallflame.agent.workflows import Step, Store, Workflow
from hallflame.safety import intent

# ---------------------------------------------------------------- soul


def test_default_soul():
    s = souls.parse(souls.DEFAULT_TEXT)
    assert s.name == "hallflame" and s.humor == "light" and s.talk == ""
    assert s.emotions["success"] == 'quiet, no "done!"' and len(s.boundaries) == 2
    assert "Hinglish" in s.voice_text() and "never save or close" in s.planner_text()


def test_editing_the_file_changes_how_it_talks(monkeypatch, tmp_path):
    from hallflame import config
    from hallflame.agent.tools import system_prompt

    monkeypatch.setattr(config, "load_env_files", lambda: None)
    monkeypatch.setattr(config, "app_dir", lambda: tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("HALLFLAME_TALK", "brief")
    assert config.Settings.load().talk == "brief"
    path = souls.ensure_file(config.soul_file())
    assert config.Settings.load().talk == "brief", "the untouched file leaves the setting alone"
    path.write_text("---\nname: Agni\ntalk: chatty\nhumor: none\n---\nI like tea.\n", encoding="utf-8")
    s = config.Settings.load()
    prompt = system_prompt(s.talk, chrome_profiles="", extra=s.soul.voice_text())
    assert "then confirm when finished" in prompt and "Your name is Agni" in prompt and "I like tea." in prompt
    assert souls.ensure_file(path) and "Agni" in path.read_text(encoding="utf-8"), "never overwritten"


@pytest.mark.parametrize("text", ["---\nname: x\nno end", b"\xff\xfe\x00bad\xff"])
def test_a_broken_soul_file_falls_back_to_the_default(tmp_path, text):
    p = tmp_path / "soul.md"
    p.write_bytes(text if isinstance(text, bytes) else text.encode())
    assert souls.load(p) == souls.parse(souls.DEFAULT_TEXT) == souls.load(tmp_path / "none.md")


def test_one_bad_line_costs_only_that_line():
    s = souls.parse("---\nname: [a, b]\n???\ntalk: shouting\nboundaries: be careful\nemotions: happy\n---\n" + "x" * 9000)
    assert s.talk == "" and s.boundaries == ("be careful",) and s.emotions == {} and len(s.body) == souls.MAX_BODY


# ---------------------------------------------------------------- skills on disk


def test_skill_survives_a_restart_and_a_correction_changes_it(tmp_path):
    s, changed = SkillStore(tmp_path).save("Invoice", ["invoice", "Bill banao"], "Open Chrome profile Work\nOpen Invoices")
    assert not changed
    store = SkillStore(tmp_path)  # a new start
    assert store.match("yaar bill banao na").name == "Invoice" and store.match("invoices are boring") is None
    for name, when in (("the invoice skill", []), ("Billing", ["bill banao"])):
        s, changed = store.save(name, when, "Open Chrome profile Home")
        assert changed and s.name == "Invoice"
    assert len(list(tmp_path.glob("*"))) == 1 and store.get("invoice").steps == "Open Chrome profile Home"
    assert store.match("invoice please"), "its triggers are kept"
    assert store.forget("invoice").name == "Invoice" and not store.all() and store.forget("invoice") is None


def test_names_in_any_script_and_awkward_ones(tmp_path):
    store = SkillStore(tmp_path)
    for name in ("बिल बनाओ", "रिपोर्ट भेजो", "con", "../../evil", "???", "a: b #1"):
        store.save(name, [], f"steps of {name}")
    assert len(store.all()) == 6 and store.get("बिल बनाओ").steps == "steps of बिल बनाओ"
    assert all(p.parent == tmp_path for p in tmp_path.rglob("*")) and not (tmp_path / "con.md").exists()
    assert store.match("अभी बिल बनाओ जल्दी").name == "बिल बनाओ"


def test_a_file_written_by_hand_and_a_broken_one(tmp_path):
    (tmp_path / "standup.md").write_text("Open Teams, then join Standup", encoding="utf-8")
    (tmp_path / "bad.md").write_text("---\nname: x", encoding="utf-8")
    (skill,) = SkillStore(tmp_path).all()
    assert skill.name == "standup" and skill.steps == "Open Teams, then join Standup"


def test_the_longest_trigger_wins(tmp_path):
    store = SkillStore(tmp_path)
    store.save("report", [], "a")
    store.save("weekly report", [], "b")
    assert store.match("send the weekly report").steps == "b"


def test_hints_never_hold_typed_text():
    wf = Workflow("x", "x", [Step("open_app", {"name": "Excel"}),
                             Step("type_into", {"text": "hunter2"}, {"kind": "EditControl", "name": "Password"})])
    assert hints_from(wf) == '- open_app name=Excel\n- type_into "Password"'
    s = Skill("x", ("y",), "do it", hints_from(wf))
    assert Skill.from_text(s.to_text(), "") == s


# ---------------------------------------------------------------- taught and used by voice


class FakePlanner:
    recorder = None

    def __init__(self):
        self.runs = []

    async def run(self, task, mode="do", heard="", rules="", skill=None):
        self.runs.append((task, skill and skill.name))
        return "done: ok"


def _assistant(tmp_path):
    agent = NS(cancel=NS(set=lambda: None, clear=lambda: None), status=lambda _t: None, last_snapshot=None)
    return Assistant(agent, FakePlanner(), Store(tmp_path / "wf"), SkillStore(tmp_path / "skills"))


def _call(a, tool, heard="", **args):
    out = []

    async def go():
        async def reply(r):
            out.append(r)
        await a.handle(tool, args, reply, heard=heard)
        if a._task:
            await a._task
    asyncio.run(go())
    return out[0]


def test_teach_use_correct_and_forget(tmp_path):
    a = _assistant(tmp_path)
    assert _call(a, "list_skills").startswith("no skills yet")
    assert _call(a, "learn_skill", name="invoice", when=["invoice"], steps="Use profile Work").startswith("learned")
    _call(a, "do_task", task="make the invoice")
    _call(a, "do_task", task="bill", skill="invoice")
    _call(a, "do_task", task="open the settings page and look", skill="no such")
    assert [s for _t, s in a.planner.runs] == ["invoice", "invoice", None]
    assert "Use profile Work" in _call(a, "get_skill", name="invoice")
    assert _call(a, "learn_skill", name="invoice", steps="Use profile Home").startswith("changed")
    assert _call(a, "learn_skill", name="x", steps="").startswith("error")
    assert _call(a, "learn_skill", name="x", steps="y", from_last_task=True).startswith("error: no finished task")
    a.recorder.last_success = Workflow("t", "t", [Step("open_app", {"name": "Excel"})])
    _call(a, "learn_skill", name="sheet", steps="Open Excel", from_last_task=True)
    assert a.skills.get("sheet").hints == "- open_app name=Excel"
    assert _call(a, "forget_skill", name="invoice").startswith("forgot")
    assert _call(a, "forget_skill", name="invoice").startswith("no skill called")


def _plan(skill, heard, about=""):
    seen = []

    class Agent:
        status = blocked = clear_drawings = lambda *_a: None  # noqa: E731
        take_instructions = lambda *_a: []  # noqa: E731
        cancel = paused = NS(clear=lambda: None)

        async def observe(self, **_k):
            return Observation("screen", None)

    class Backend:
        name = "fake"

        async def next_actions(self, history):
            seen.append(history[-1].text)
            return Turn(role="model", tool_calls=[ToolCall("1", "done", {"summary": "x"})])

    agent = Agent()
    p = Planner(agent, Backend())
    p.about = about
    asyncio.run(p.run("do the notes", heard=heard, skill=skill))
    return seen[0], agent.task_text


def test_the_task_brain_gets_the_steps_and_your_wishes():
    text, _ = _plan(Skill("notes", (), "Type the date, then save it"), "", "The user's standing wishes:\n- be careful")
    assert text.index("TASK: do the notes") < text.index("Type the date") < text.index("be careful") < text.index("Current state")
    assert _plan(None, "")[0].startswith("TASK: do the notes\n\nProgress so far")


def test_a_taught_save_is_allowed_but_todays_words_win():
    skill, save = Skill("notes", (), "Type the date, then save it"), ("hotkey", {"keys": "ctrl+s"})
    assert intent.blocked(_plan(None, "do the notes")[1], *save, "")
    assert not intent.blocked(_plan(skill, "do the notes")[1], *save, "")
    assert intent.blocked(_plan(skill, "do the notes but don't save it")[1], *save, "")


def test_voice_prompt_names_soul_and_skills(tmp_path):
    from hallflame.voice.live import LiveVoice

    lv = LiveVoice.__new__(LiveVoice)
    lv.settings, lv.assistant = NS(soul=souls.Soul(name="Agni")), _assistant(tmp_path)
    assert lv._who_and_skills().count("Agni") == 1 and "Skills" not in lv._who_and_skills()
    _call(lv.assistant, "learn_skill", name="invoice", when=["bill banao"], steps="x")
    assert "- invoice (says: bill banao)" in lv._who_and_skills()
