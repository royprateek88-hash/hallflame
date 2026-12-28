"""End-to-end tests against real Gemini models (needs GEMINI_API_KEY). Run: uv run pytest -m live -s

They only ever drive the throwaway test form.
"""

import asyncio
import sys
from pathlib import Path
import logging
import threading
import time

import pytest

pytestmark = [pytest.mark.live, pytest.mark.desktop]

EXACT = "Hello {world} (a+b)^2 नमस्ते"


@pytest.fixture(scope="module")
def settings():
    from hallflame.config import Settings

    try:
        return Settings.load()
    except SystemExit:
        pytest.skip("GEMINI_API_KEY not set")


def _planner(settings, agent):
    from hallflame.agent.backends import make_backend
    from hallflame.agent.planner import Planner
    from hallflame.agent.workflows import Recorder

    p = Planner(agent, make_backend(settings))
    p.recorder = Recorder(agent)
    return p


def _agent(log: list, approve: bool = True):
    from hallflame.agent.core import Agent

    async def ask(reason):
        log.append(f"APPROVAL: {reason}")
        return approve
    return Agent(ask, lambda s: log.append(s))


# ------------------------------------------------------------------ voice layer

def test_voice_model_hands_off_exact_text(settings):
    """Gemini Live (the voice) must call do_task and keep dictated text word for word."""
    from google import genai
    from google.genai import types

    from hallflame.agent.tools import VOICE_TOOLS, system_prompt

    async def ask(text: str) -> list:
        client = genai.Client(api_key=settings.api_key, http_options={"api_version": "v1alpha"})
        cfg = types.LiveConnectConfig(response_modalities=["AUDIO"], system_instruction=system_prompt("brief"),
                                      tools=VOICE_TOOLS)
        calls = []
        async with client.aio.live.connect(model=settings.live_model, config=cfg) as s:
            await s.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=text)]),
                                        turn_complete=True)
            for _round in range(3):  # answer each command with "ok" and see what it does next
                got = False
                async for m in s.receive():
                    if m.tool_call:
                        got = True
                        fcs = m.tool_call.function_calls
                        calls += [(fc.name, dict(fc.args or {})) for fc in fcs]
                        await s.send_tool_response(function_responses=[types.FunctionResponse(
                            id=fc.id, name=fc.name, response={"result": "ok"}) for fc in fcs])
                        break
                    if m.server_content and m.server_content.turn_complete:
                        break
                if not got or any(n in ("do_task", "type_here", "type_in", "window_state") for n, _ in calls):
                    break
        return calls

    calls = asyncio.run(asyncio.wait_for(ask(f'Type "{EXACT}" into the Name box of the test form.'), 60))
    typed = [a for n, a in calls if n in ("do_task", "type_here", "type_in")]
    assert typed and EXACT in (typed[0].get("task") or typed[0].get("text") or ""), calls

    calls = asyncio.run(asyncio.wait_for(ask("Open Notepad."), 60))
    assert calls and calls[0][0] == "open_app" and "notepad" in calls[0][1]["name"].lower(), \
        f"simple commands should take the instant path: {calls}"

    calls = asyncio.run(asyncio.wait_for(ask(f'type {EXACT}'), 60))
    assert calls and calls[0][0] in ("type_here", "type_in") and calls[0][1]["text"] == EXACT, calls

    calls = asyncio.run(asyncio.wait_for(ask("Minimize this window."), 60))
    assert any(n == "window_state" and a.get("action") == "minimize" for n, a in calls), calls
    assert not any(n == "close_window" for n, _ in calls), f"minimize must never become close: {calls}"

    calls = asyncio.run(asyncio.wait_for(ask("Show me how to save the test form, I want to learn."), 60))
    assert calls and calls[0][0] == "do_task" and calls[0][1].get("mode") == "guide", calls


# ------------------------------------------------------------------ planner: do mode + record + replay

def test_planner_fills_form_then_replays_it(settings, tmp_path, com):
    from conftest import TestForm
    from hallflame.agent.workflows import Store, replay

    log: list = []
    agent = _agent(log)
    planner = _planner(settings, agent)

    form = TestForm(tmp_path / "a")
    task = (f'In the "{form.title}" window: type "{EXACT}" into the Name box, select "Item 150" '
            "in the list (scroll to find it), then click Save.")
    t0 = time.time()
    result = asyncio.run(planner.run(task))
    took = time.time() - t0
    state = form.close()
    print(f"\nPLANNER ({took:.0f}s): {result}\nSTATE: {state}\nLOG: {log}")
    assert result.startswith("done"), result
    assert state == {"name": EXACT, "selected": "Item 150", "status": "saved"}, state

    # Teach once → replay on a fresh window, no planner.
    wf = planner.recorder.last_success
    assert wf is not None and wf.steps
    store = Store(tmp_path / "wf")
    wf.name = "fill test form"
    store.save(wf)
    loaded = store.load("fill test form")

    form2 = TestForm(tmp_path / "b")
    # the recorded steps mention the first form's title; point them at the new one
    for step in loaded.steps:
        for k, v in list(step.args.items()):
            if isinstance(v, str):
                step.args[k] = v.replace(form.title, form2.title)
    ok, report = asyncio.run(replay(agent, loaded))
    state2 = form2.close()
    print(f"REPLAY: ok={ok} {report}\nSTATE: {state2}")
    assert ok, report
    assert state2 == state


# ------------------------------------------------------------------ planner: guide mode

def test_guide_mode_user_does_the_clicking(settings, tmp_path, com):
    """In guide mode hallflame only highlights; a simulated user follows the highlight."""
    from conftest import TestForm
    from hallflame.overlay.shapes import Shape

    log: list = []
    agent = _agent(log)
    form = TestForm(tmp_path)
    acted: list[str] = []
    real_call = agent.call

    async def spy(name, args):
        acted.append(name)
        return await real_call(name, args)
    agent.call = spy

    def simulated_user(shapes: list) -> None:
        # The "user" clicks whatever button hallflame highlighted, like a person would.
        for s in shapes:
            if isinstance(s, Shape) and s.kind == "box" and "save" in s.text.lower():
                threading.Timer(0.8, _click_save, args=(form.title,)).start()

    agent._draw = simulated_user
    result = asyncio.run(_planner(settings, agent).run(
        f'In the "{form.title}" window, show me how to save the form.', mode="guide"))
    time.sleep(0.5)
    state = form.close()
    print(f"\nGUIDE: {result}\nTOOLS: {acted}\nSTATE: {state}")
    assert set(acted) <= {"highlight", "point_at", "clear_drawings", "wait_for_user"}, acted
    assert "highlight" in acted or "point_at" in acted
    assert state["status"] == "saved", "the simulated user followed the highlight"
    assert result.startswith("done"), result


def _click_save(title: str) -> None:
    import uiautomation as auto

    from hallflame.executor import win32

    with auto.UIAutomationInitializerInThread():
        found = win32.find_window(title)
        if found:
            win = auto.ControlFromHandle(found[0])
            save = win.ButtonControl(Name="Save")
            save.SetFocus()  # as a mouse click does: that's what wait_for_user notices
            save.GetInvokePattern().Invoke()


@pytest.fixture(autouse=True)
def _quiet_logs():
    for n in ("httpx", "google_genai", "google_genai.models", "comtypes"):
        logging.getLogger(n).setLevel(logging.WARNING)


def test_voice_model_sees_screen_and_acts_directly():
    """Skydive-style path: Gemini Live watches the window (screen feed) and acts with instant commands —
    no task brain. Runs scripts/try_direct.py, which drives a throwaway test form."""
    import subprocess

    root = Path(__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, "-u", str(root / "scripts" / "try_direct.py"),
                          f'Type "{EXACT}" in the Name box, then click Save.'],
                         capture_output=True, text=True, encoding="utf-8", timeout=180, cwd=root)
    print(out.stdout[-1500:])
    assert f"'name': '{EXACT}'" in out.stdout and "'status': 'saved'" in out.stdout, out.stdout[-1500:]
    assert "tool do_task" not in out.stdout, "should be done directly, without the task brain"
