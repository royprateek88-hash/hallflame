"""The task brain: observe → decide one action → act → verify, until done.

Model-agnostic: talks to a `backends.Backend` (Gemini, Claude, OpenAI-compatible / Ollama),
separate from the Live voice model, which is good at talking but weak at multi-step work.
"""

from __future__ import annotations

import hashlib
import logging
import time

from hallflame.agent.backends import Backend, ToolCall, Turn
from hallflame.agent.core import GUIDE_TOOLS, NO_PICTURE, Agent
from hallflame.agent.tools import GUIDE_PROMPT
from hallflame.safety import intent

log = logging.getLogger(__name__)

MAX_STEPS = 30
KEEP_SCREENSHOTS = 1  # only the latest image stays in history (cost + focus)
KEEP_STATES = 2       # full screen-state text kept for the last N turns


class Planner:
    def __init__(self, agent: Agent, backend: Backend, recorder=None):
        self.agent = agent
        self.backend = backend
        self.about = ""  # the user's standing wishes (soul.md)
        self.memory = None  # optional memory.Memory: facts, preferences, how it went last time
        self.recorder = recorder  # optional workflows.Recorder (teach-once / replay)
        self.timings: list[tuple[float, float, float]] = []  # (look, think, act) seconds per step

    async def run(self, task: str, mode: str = "do", heard: str = "", rules: str = "",
                  skill=None) -> str:
        self.agent.cancel.clear()
        # hard rules see the user's own words too: the voice model may drop a "but don't save it"
        # (as the older line: when both talk about saving or closing, the task decides). `rules` replaces both.
        self.agent.task_text = rules or (f"{heard}\n{task}" if heard else task)
        if skill is not None and not rules and skill.grants:  # a taught "then save it" counts as asked for;
            words = intent.clean(self.agent.task_text)         # today's words come later and win ("...but don't save")
            less = [no for p, no in ((intent.LEAVE_OPEN, "don't close"), (intent.LEAVE_UNSAVED, "don't save")) if p.search(words)]
            self.agent.task_text = "\n".join([skill.steps, *less, self.agent.task_text])
        self.agent.paused.clear()
        self.agent.take_instructions()  # drop stale follow-ups
        self.agent.mode = "guide" if mode == "guide" else "do"
        self.agent.typed_password = False
        self.agent.task_running = True
        try:
            known = self.memory.planner_text(task) if self.memory else ""
            return await self._run(task, "\n\n".join(
                t for t in (skill.for_planner() if skill else "", self.about, known) if t))
        finally:
            self.agent.task_running = False
            self.agent.mode = "do"
            self.agent.clear_drawings()

    async def _run(self, task: str, how: str = "") -> str:
        agent = self.agent
        history: list[Turn] = []
        recent: list[set[str]] = []  # per step: what was done, on which screen
        progress: list[str] = []
        pending: list[tuple[ToolCall, str]] = []
        nudge = ""
        last_result = ""
        mode_text = GUIDE_PROMPT if agent.mode == "guide" else ""
        how = f"{how}\n\n" if how else ""
        if self.recorder:
            self.recorder.start(task)

        for step in range(1, MAX_STEPS + 1):
            if (b := agent.blocked()):
                return self._finish(b, False)

            agent.status("Looking" if step == 1 else f"Checking (step {step})")
            want_shot = True if last_result.startswith("waited 0") else None
            t0 = time.perf_counter()
            obs = await agent.observe(with_screenshot=want_shot, step=step, hint=last_result)
            t_obs = time.perf_counter() - t0
            for extra in agent.take_instructions():
                progress.append(f"User added: {extra}")

            note = ""
            # the same action in three steps in a row, and the screen is still the one it was done on
            stuck = set.intersection(*recent[-3:]) if len(recent) >= 3 else set()
            if (stuck := {f for f in stuck if f.endswith(_screen_hash(obs.text))}):
                note = ("\n\nWARNING: your last 3 actions were identical and the screen did not change. "
                        "That approach is not working — do something different or ask_user.")
                if any(f.split(":")[0] not in GUIDE_TOOLS | {"wait"} for f in stuck):  # (waiting isn't a failure)
                    getattr(agent, "on_trouble", lambda *_a: None)(
                        "Not working", "the same step was tried three times and nothing changed on the screen")
            done_so_far = "\n".join(progress[-12:]) or "(nothing yet)"
            text = (f"{mode_text}TASK: {task}\n\n{how}Progress so far:\n{done_so_far}\n\n"
                    f"Current state (step {step}):\n{obs.text}{note}{nudge}")
            nudge = ""
            history.append(Turn(role="user", text=text, image=obs.jpeg, tool_results=pending))
            _shrink(history)

            t0 = time.perf_counter()
            reply = await self.backend.next_actions(history)
            t_model = time.perf_counter() - t0
            history.append(reply)
            pending = []
            recent.append(set())
            if not reply.tool_calls:
                nudge = "\n\nRespond with a tool call."
                continue

            t0 = time.perf_counter()
            paused0 = getattr(agent, "paused_seconds", 0.0)
            for n, call in enumerate(reply.tool_calls):
                if n and pending and _failed(pending[-1][1]):
                    # an earlier action in this batch failed: don't run the rest blind
                    pending.append((call, "skipped: an earlier action in this batch failed"))
                    continue
                args = dict(call.args)
                if call.name == "done":
                    ok = bool(args.get("success", True))
                    agent.status("Done" if ok else "Couldn't finish")
                    return self._finish(("done: " if ok else "failed: ") + str(args.get("summary", "")), ok)
                if call.name == "ask_user":
                    agent.status("Question for you")
                    return self._finish("question for the user: " + str(args.get("question", "")), False)

                why = str(args.pop("why", ""))
                try:
                    result = await agent.call(call.name, args)
                except Exception as exc:  # one tool bug becomes a result the model can react to, not a dead task
                    log.exception("tool %s crashed", call.name)
                    result = f"error: {type(exc).__name__}: {exc}"
                if self.recorder:
                    self.recorder.record(call.name, args, result)
                recent[-1].add(_fingerprint(call.name, args, obs.text))
                progress.append(f"{len(progress) + 1}. {call.name} {_short(args)} — {why} → "
                                f"{result.splitlines()[0][:140] if result else ''}")
                pending.append((call, result))
                last_result = result
                if agent.blocked():
                    break
            # Time spent waiting for the user's mouse is not the action's: log it apart so a "slow" action
            # isn't blamed for the user holding the mouse.
            t_paused = getattr(agent, "paused_seconds", 0.0) - paused0
            t_act = time.perf_counter() - t0 - t_paused
            self.timings.append((t_obs, t_model, t_act))
            log.info("step %d: look %.1fs, think %.1fs, act %.1fs%s (%s) [%s]", step, t_obs, t_model, t_act,
                     f", paused {t_paused:.1f}s" if t_paused >= 0.1 else "",
                     ", ".join(c.name for c in reply.tool_calls), self.backend.name)
        return self._finish(f"failed: gave up after {MAX_STEPS} steps without finishing", False)

    def _finish(self, result: str, success: bool) -> str:
        if self.recorder:
            self.recorder.finish(success)
        return result


def _failed(result: str) -> bool:
    return result.startswith(("error", "warning", "denied", "cancelled", "stopped", "paused", "skipped", "blocked"))


def _short(args: dict) -> str:
    return "{" + ", ".join(f"{k}={str(v)[:60]!r}" for k, v in args.items()) + "}"


def _fingerprint(name: str, args: dict, screen_text: str) -> str:
    return f"{name}:{sorted((k, str(v)) for k, v in args.items())}:{_screen_hash(screen_text)}"


def _screen_hash(text: str) -> str:
    text = text.split("\n" + NO_PICTURE)[0]  # (whether a picture was taken says nothing about the screen)
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:12]


def _shrink(history: list[Turn]) -> None:
    """Keep only the latest screenshot and the last few full screen states."""
    seen_img = seen_state = 0
    for turn in reversed(history):
        if turn.role != "user":
            continue
        if turn.image is not None:
            seen_img += 1
            if seen_img > KEEP_SCREENSHOTS:
                turn.image = None
        if turn.text and "Current state (step" in turn.text:
            seen_state += 1
            if seen_state > KEEP_STATES:
                window = next((ln for ln in turn.text.splitlines() if ln.startswith("Window:")), "")
                turn.text = f"[older state: {window}]"
