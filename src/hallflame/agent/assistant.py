"""The voice layer's tool handlers, independent of audio so they can be tested and reused.

do_task runs the planner in the background (so the voice session keeps listening for "stop"
or follow-ups); the rest answer immediately.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

from hallflame.agent.core import Agent
from hallflame.agent.planner import Planner
from hallflame.agent.tools import INSTANT_TOOLS
from hallflame.agent.workflows import Recorder, Store, replay

log = logging.getLogger(__name__)

Reply = Callable[[str], Awaitable[None]]


class Assistant:
    def __init__(self, agent: Agent, planner: Planner, store: Store):
        self.agent = agent
        self.planner = planner
        self.store = store
        self.recorder = planner.recorder or Recorder(agent)
        planner.recorder = self.recorder
        self._task: asyncio.Task | None = None

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    async def handle(self, name: str, args: dict, reply: Reply) -> None:
        """Run a voice tool call; `reply(result)` is awaited exactly once with the result text."""
        try:
            if name == "do_task":
                await self._start(self._do_task(str(args.get("task", "")), str(args.get("mode", "do"))), reply)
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
        if self.busy:
            return "busy: a task is running — stop it first or use add_to_task"
        tool = INSTANT_TOOLS[name]
        args = dict(args)
        if name == "open_url":
            url = str(args.pop("url", "")).strip()
            if url and "://" not in url:
                url = "https://" + url
            args = {"name": url}
        self.agent.cancel.clear()
        if tool in ("type_text", "hotkey"):  # these act on the window the user is in; give the screen a look
            await self.agent.observe(with_screenshot=False)
        result = await self.agent.call(tool, args)
        if self.recorder:
            self.recorder.start(f"{name} {args}")
            self.recorder.record(tool, args, result)
            self.recorder.finish(not result.startswith(("error", "denied", "warning")))
        return result

    async def _start(self, coro, reply: Reply) -> None:
        if self.busy:
            coro.close()
            await reply("busy: another task is still running — stop it first or add_to_task")
            return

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
