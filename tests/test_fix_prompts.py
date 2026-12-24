"""Prompts, tool declarations, intent rules, approval gate and exact text (audit group D2)."""

from __future__ import annotations

import json

import pytest

from hallflame.agent import tools
from hallflame.agent.exact import candidates, exact_in_task, exact_text
from hallflame.safety.gate import needs_approval
from hallflame.safety.intent import blocked, norm_keys


# ---------------------------------------------------------------- system tools (contract 1)

def _system():
    try:
        from hallflame.executor import system
    except ImportError:
        pytest.fail("src/hallflame/executor/system.py (SYSTEM_TOOLS, BY_NAME) is missing — group D1's contract")
    return system


def test_system_tools_are_instant_voice_and_planner_tools():
    system = _system()
    assert system.SYSTEM_TOOLS, "no system tools declared"
    voice = {d["name"]: d for d in tools.VOICE_DECLARATIONS}
    planner = {d["name"]: d for d in tools.PLANNER_DECLARATIONS}
    for spec in system.SYSTEM_TOOLS:
        n = spec["name"]
        assert system.BY_NAME[n] is spec
        assert tools.INSTANT_TOOLS[n] == n
        assert voice[n]["description"].startswith("INSTANT:")
        assert "said" in voice[n]["parameters"]["required"]
        assert set(spec.get("required", [])) <= set(voice[n]["parameters"]["required"])
        assert n in planner and "why" in planner[n]["parameters"]["properties"]
        for p in spec.get("parameters", {}):
            assert p in voice[n]["parameters"]["properties"] and p in planner[n]["parameters"]["properties"]
        assert n in tools.system_prompt(chrome_profiles=""), f"{n} not mentioned in the voice prompt"
    json.dumps(tools.VOICE_DECLARATIONS)  # no callables (fn) leaked into the schemas
    json.dumps(tools.PLANNER_DECLARATIONS)


def test_lock_needs_approval():
    system = _system()
    locks = [t["name"] for t in system.SYSTEM_TOOLS if "lock" in t["name"]]
    for n in locks:
        assert needs_approval(n, {}), f"{n} runs without approval"
    assert needs_approval("sleep_pc", {}) and needs_approval("volume_set", {"percent": 40}) is None


def test_gate_disruptive_system_actions(monkeypatch):
    import types, sys
    fake = types.ModuleType("hallflame.executor.system")
    fake.BY_NAME = {"set_volume": {"name": "set_volume"}, "lock_pc": {"name": "lock_pc"},
                    "power": {"name": "power"}, "screenshot": {"name": "screenshot", "approval": "take a screenshot"}}
    monkeypatch.setitem(sys.modules, "hallflame.executor.system", fake)
    import hallflame.executor
    monkeypatch.setattr(hallflame.executor, "system", fake, raising=False)
    assert needs_approval("set_volume", {"percent": 30}) is None
    assert needs_approval("lock_pc", {})
    assert needs_approval("power", {"action": "shutdown"})
    assert needs_approval("power", {"action": "restart"})
    assert needs_approval("screenshot", {}) == "take a screenshot"
    assert needs_approval("open_app", {"name": "ms-settings:powersleep"}) is None


def test_hotkey_gate_normalizes_keys():
    assert needs_approval("hotkey", {"keys": "delete+shift"})
    assert needs_approval("hotkey", {"keys": "control+enter"})
    assert needs_approval("hotkey", {"keys": "Win + L"}) == "lock the PC"


# ---------------------------------------------------------------- voice prompt / declarations

def test_prompt_conversation_and_typing_rules():
    p = tools.system_prompt(chrome_profiles="")
    for w in ("hey", "hello", "kaise ho"):
        assert f'"{w}"' in p
    assert "Never type, click or call do_task for them" in p
    assert "ONLY when the user asks you to type" in p
    decl = {d["name"]: d for d in tools.VOICE_DECLARATIONS}
    assert decl["type_here"]["description"].startswith("INSTANT: ONLY when the user asks")
    assert decl["type_in"]["description"].startswith("INSTANT: ONLY when the user asks")


def test_prompt_failures_and_multistep():
    p = tools.system_prompt(chrome_profiles="")
    assert "fall back to do_task" not in p, "failed instant command must not escalate on its own"
    assert "don't click around" in p
    assert '"X and then Y"' in p and "ONE do_task" in p


def test_open_url_and_chrome():
    assert tools.INSTANT_TOOLS["open_url"] == "open_url"
    decl = {d["name"]: d for d in tools.VOICE_DECLARATIONS}
    assert "browser the user is using" in decl["open_url"]["description"]
    assert "default browser in" not in decl["open_url"]["description"]
    assert decl["open_chrome"]["parameters"]["required"] == ["said"], "profile is optional"
    p = tools.system_prompt(chrome_profiles="")
    assert "as Work" not in p, "Work is an Edge profile: bad example"
    assert "open_url" in {d["name"] for d in tools.PLANNER_DECLARATIONS}
    assert "https://" not in next(d for d in tools.PLANNER_DECLARATIONS if d["name"] == "open_app")["description"]


def test_chrome_profiles_in_prompt():
    assert 'Chrome profiles: "Roy"' in tools.system_prompt(chrome_profiles='\nThe user\'s Chrome profiles: "Roy".\n')
    assert "Chrome profiles" not in tools.SYSTEM_PROMPT  # no file read at import
    assert tools.system_prompt("brief", chrome_profiles="").count("@SYSTEM@") == 0


def test_close_tab_guidance():
    p = tools.system_prompt(chrome_profiles="")
    assert '"close this tab" = press_keys ctrl+w' in p


# ---------------------------------------------------------------- intent rules

@pytest.mark.parametrize("task", [
    "Chrome band karo", "chrome band kar do", "notepad bandh kr do", "isko band karke save karo",
    "close kar do", "close notepad", "quit chrome", "shut it down", "exit the app", "बंद करो",
])
def test_close_allowed(task):
    assert blocked(task, "close_window", {}) is None


@pytest.mark.parametrize("task", [
    "shut up and minimize this", "exit full screen", "exit fullscreen", "minimize this", "rubber band",
    "band mat karo", "close mat karo", "don't close it", "band karna nahi", "मत बंद करो",
])
def test_close_blocked(task):
    assert blocked(task, "close_window", {})


def test_close_keys_aliases():
    assert blocked("type hi", "hotkey", {"keys": "control+w"})
    assert blocked("type hi", "hotkey", {"keys": "F4 + Alt"})
    assert blocked("type hi", "hotkey", {"keys": "control+s"})
    assert blocked("type hi", "hotkey", {"keys": "shift+ctrl+s"})
    assert blocked("close this tab", "hotkey", {"keys": "control+w"}) is None
    assert norm_keys("Shift + Control+S") == "ctrl+shift+s"


def test_close_tab_not_window():
    assert "ctrl+w" in blocked("close this tab", "close_window", {})
    assert blocked("tab band karo", "close_window", {})
    assert blocked("close all tabs and the window", "close_window", {}) is None


def test_close_button_after_minimize():
    assert blocked("minimize this", "click", {}, "Close")
    assert blocked("minimize this", "click_at", {}, "X")
    assert blocked("open settings", "click", {}, "Close") is None, "dialog Close buttons stay allowed"
    assert blocked("minimize this", "click", {}, "Minimize") is None


@pytest.mark.parametrize("task", [
    "make sure the file is saved", "it saves automatically, save it", "save karke band karo", "save kar do",
])
def test_save_allowed(task):
    assert blocked(task, "hotkey", {"keys": "ctrl+s"}) is None


@pytest.mark.parametrize("task", [
    "type hello", "save mat karo", "mat save karna", "without saving close it", "don't save", "save nahi karna",
])
def test_save_blocked(task):
    assert blocked(task, "hotkey", {"keys": "ctrl+s"})


def test_said_plus_transcript():
    assert blocked("close Chrome\nchrome band mat karo", "close_window", {}), "any 'don't' wins"
    assert blocked("minimize\nchrome band kar do", "close_window", {}) is None


# ---------------------------------------------------------------- exact text

def test_apostrophe_before_quote():
    said = 'I\'m going to dictate: type "(a+b)^2" in notepad'
    assert candidates(said) == ["(a+b)^2"]
    assert exact_in_task('type "(H+b)^2" in notepad', said) == 'type "(a+b)^2" in notepad'
    assert exact_in_task('open the user\'s notes and type "(H+b)^2"', said) == \
        'open the user\'s notes and type "(a+b)^2"'
    assert candidates("type 'don't go' here") == ["don't go"]


def test_exact_in_task_replaces_only_the_quoted_span():
    assert exact_in_task('type "aB" now', 'type "ab" now') == 'type "aB" now'  # case only: model wins
    assert exact_in_task('x "a+b2"', 'type "a+b^2"') == 'x "a+b^2"'


def test_model_casing_and_spacing_win_over_asr():
    assert exact_text("Hello John", "type hello john in the search box") == "Hello John"
    assert exact_text("hallflame", "type hall flame") == "hallflame"
    assert exact_text("Hello, John.", "type hello john") == "Hello, John."
    assert exact_text("(a+b)2", 'type "(a+b)^2"') == "(a+b)^2", "a symbol the model dropped is restored"
    assert exact_text("(H+b)^2", 'type "(a+b)^2"') == "(a+b)^2"
    assert exact_text("hello wrld", "type hello world in the search box") == "hello world"
