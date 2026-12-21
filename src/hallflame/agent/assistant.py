"""The voice layer's tool handlers, independent of audio so they can be tested and reused.

do_task runs the planner in the background (so the voice session keeps listening for "stop"
or follow-ups); the rest answer immediately.
"""

from __future__ import annotations

import re

import asyncio
import logging
from typing import Awaitable, Callable

from hallflame.agent.core import Agent
from hallflame.agent.exact import exact_in_task, exact_text
from hallflame.agent.planner import Planner
from hallflame.agent.tools import INSTANT_TOOLS
from hallflame.agent.workflows import Recorder, Store, replay

log = logging.getLogger(__name__)

Reply = Callable[[str], Awaitable[None]]


_CHAT_ONLY = re.compile(
    r"^\s*(just\s+)?(chat|talk|converse|respond|reply|greet|small talk|say (hi|hello))"
    r"(\s+(with|to)\s+(the\s+)?(user|me|them|him|her))?\s*[.!]?\s*$", re.IGNORECASE)


def is_chat_only(task: str) -> bool:
    """A "task" that's really just conversation (no app, no screen work)."""
    return bool(_CHAT_ONLY.match(task or ""))


class Assistant:
    def __init__(self, agent: Agent, planner: Planner, store: Store):
        self.agent = agent
        self.planner = planner
        self.store = store
        self.recorder = planner.recorder or Recorder(agent)
        planner.recorder = self.recorder
        self._task: asyncio.Task | None = None
        self.on_action = lambda: None  # called after each instant command (the screen feed takes a fresh look)
        self.shown = lambda: None      # the snapshot whose numbered list the voice model last saw
        self.user_words = ""           # what the user actually typed/said (keeps dictated text exact)

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    async def handle(self, name: str, args: dict, reply: Reply) -> None:
        """Run a voice tool call; `reply(result)` is awaited exactly once with the result text."""
        try:
            if name == "do_task":
                task = exact_in_task(str(args.get("task", "")), self.user_words)
                await self._start(self._do_task(task, str(args.get("mode", "do"))), reply)
            elif name == "run_workflow":
                await self._start(self._run_workflow(str(args.get("name", ""))), reply)
            elif name == "add_to_task":
                if self.busy:
                    self.agent.add_instruction(str(args.get("text", "")))
                    await reply("added to the running task")
                else:
                    await reply("no task is running; use do_task instead")
            elif name == "stop_task":
                self.agent.cancel.set()
                await reply("cancelling" if self.busy else "nothing was running")
            elif name == "save_workflow":
                await reply(self._save(str(args.get("name", ""))))
            elif name == "list_workflows":
                names = self.store.names()
                await reply("saved routines: " + ", ".join(names) if names else "no saved routines yet")
            elif name in INSTANT_TOOLS:
                await reply(await self._instant(name, args))
            else:
                await reply(f"error: unknown tool {name}")
        except Exception as exc:  # never leave the voice model waiting
            log.exception("tool %s failed", name)
            await reply(f"error: {type(exc).__name__}: {exc}")

    async def _instant(self, name: str, args: dict) -> str:
        """One-step commands straight from the voice model: no planner, no screenshots."""
        await self._replace_running("a new command")
        tool = INSTANT_TOOLS[name]
        args = dict(args)
        said = str(args.pop("said", "") or "")
        if "text" in args:  # the model may miscopy dictated text: use the user's exact words when it does
            args["text"] = exact_text(str(args["text"]), self.user_words or said)
        if name == "click_mark":  # a number from the screen update the model was shown
            resolved = await self._resolve_mark(int(args.get("mark", -1)))
            if isinstance(resolved, str):
                return resolved
            args = {"element_id": resolved, "double": bool(args.get("double", False))}
        if name == "open_url":
            url = str(args.pop("url", "")).strip()
            if url and "://" not in url:
                url = "https://" + url
            args = {"name": url}
        self.agent.cancel.clear()
        self.agent.task_text = said or f"{name} {args}"
        if tool in ("type_text", "hotkey"):  # these act on the window the user is in; give the screen a look
            await self.agent.observe(with_screenshot=False)
        result = await self.agent.call(tool, args)
        self.on_action()
        if self.recorder:
            self.recorder.start(f"{name} {args}")
            self.recorder.record(tool, args, result)
            self.recorder.finish(not result.startswith(("error", "denied", "warning")))
        return result

    async def _resolve_mark(self, mark: int) -> int | str:
        """Map a number from the list the model SAW to the same element on the screen NOW.

        Never clicks by a stale number: the element must still be in the same window, which must still be
        in front, with the same kind and name. Otherwise the model is told to look again.
        """
        shown = self.shown()
        el = shown.elements.get(mark) if shown is not None else None
        if el is None:
            return f"error: there's no [{mark}] in the latest screen update — look at the screen again"
        await self.agent.observe(with_screenshot=False)
        now = self.agent.last_snapshot
        if now is None or now.hwnd != shown.hwnd:
            title = now.window_title if now is not None else "another window"
            return (f"error: [{mark}] was in \"{shown.window_title}\", but \"{title}\" is in front now. "
                    "Nothing was clicked — switch to the right window or look again.")
        same = [e for e in now.elements.values() if e.kind == el.kind and e.name == el.name]
        if not same:
            return f"error: {el.describe()} isn't on the screen anymore — nothing was clicked; look again"
        cx, cy = (el.rect[0] + el.rect[2]) / 2, (el.rect[1] + el.rect[3]) / 2
        best = min(same, key=lambda e: abs((e.rect[0] + e.rect[2]) / 2 - cx) + abs((e.rect[1] + e.rect[3]) / 2 - cy))
        return best.id

    async def _replace_running(self, why: str) -> None:
        """A new request replaces the running task instead of queueing behind it."""
        if not self.busy:
            return
        log.info("cancelling the running task for %s", why)
        self.agent.cancel.set()
        try:
            await asyncio.wait_for(asyncio.shield(self._task), timeout=5)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            pass

    async def _start(self, coro, reply: Reply) -> None:
        await self._replace_running("a new request")

        async def run():
            try:
                result = await coro
            except Exception as exc:
                log.exception("task failed")
                result = f"error: {type(exc).__name__}: {exc}"
            log.info("task result: %s", result)
            self.agent.status(result[:90])
            await reply(result)

        self._task = asyncio.create_task(run())

    async def _do_task(self, task: str, mode: str) -> str:
        log.info("do_task (%s): %s", mode, task)
        if is_chat_only(task):
            # The voice model sometimes hands plain conversation to the task brain ("chat with user"); that
            # started a screen task that grabbed windows for nothing. Talk instead.
            return "not started: that's conversation, not PC work. Just answer the user by voice."
        return await self.planner.run(task, mode=mode)

    async def _run_workflow(self, name: str) -> str:
        wf = self.store.load(name)
        if wf is None:
            names = ", ".join(self.store.names()) or "none"
            return f"no routine called '{name}'. Saved routines: {names}"
        ok, report = await replay(self.agent, wf)
        if ok:
            return "done: " + report
        if self.agent.blocked():
            return report
        # The screen changed since it was recorded: let the planner finish the job.
        log.info("replay failed (%s); falling back to the planner", report)
        self.agent.status("Routine didn't match the screen — figuring it out")
        return await self.planner.run(f"{wf.task}\n(Replaying the saved routine failed at: {report}. "
                                      "Check what is already done on screen and finish the rest.)")

    def _save(self, name: str) -> str:
        wf = self.recorder.last_success
        if wf is None:
            return "nothing to save yet: finish a task successfully first"
        wf.name = name or wf.name
        path = self.store.save(wf)
        return f"saved routine '{wf.name}' ({len(wf.steps)} steps) to {path}"
