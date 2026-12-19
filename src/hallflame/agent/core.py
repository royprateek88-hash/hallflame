"""Agent core: runs tool calls on a COM-initialised worker thread, with safety checks."""

from __future__ import annotations

import asyncio
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Awaitable, Callable

from hallflame.executor import actions
from hallflame.perception import uia
from hallflame.safety.gate import needs_approval

log = logging.getLogger(__name__)

AskApproval = Callable[[str], Awaitable[bool]]
ACTING_TOOLS = {"click", "type_text", "hotkey", "scroll", "open_app", "focus_window", "close_window", "open_chrome"}
_com_guards: list = []


def _init_com() -> None:
    import uiautomation as auto

    _com_guards.append(auto.UIAutomationInitializerInThread())


class Agent:
    def __init__(self, ask_approval: AskApproval, on_status: Callable[[str], None], speed: str = "fast"):
        self._ask = ask_approval
        self._status = on_status
        self._speed = speed
        self._pool = ThreadPoolExecutor(max_workers=1, initializer=_init_com, thread_name_prefix="uia")
        self._snapshot: uia.Snapshot | None = None
        self.paused = threading.Event()
        self.stopped = threading.Event()
        self.acting = threading.Event()  # shared with TakeoverWatcher.agent_acting

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    async def call(self, name: str, args: dict) -> str:
        if self.stopped.is_set():
            return "stopped: the user stopped hallflame. Do not continue."
        if self.paused.is_set():
            return "paused: the user took control. Ask them before continuing."

        if name == "look":
            self._status("Looking at the screen")
            self._snapshot = await self._run(uia.capture)
            return self._snapshot.to_text()

        target_name = target_kind = ""
        if name == "click":
            el = self._snapshot.elements.get(int(args.get("element_id", -1))) if self._snapshot else None
            if el is None:
                return "error: unknown element id; call look() first"
            target_name, target_kind = el.name, el.kind

        reason = needs_approval(name, args, target_name, target_kind)
        if reason:
            self._status(f"Waiting for approval: {reason}")
            if not await self._ask(reason):
                return f"denied: the user did not approve '{reason}'."

        self._status(_describe(name, args, target_name))
        self.acting.set()
        try:
            result = await self._run(_dispatch, name, args, self._snapshot)
        except Exception as exc:  # surface failures to the model, don't crash the session
            log.exception("tool %s failed", name)
            result = f"error: {exc}"
        finally:
            self.acting.clear()

        if self._speed == "careful" and name in ACTING_TOOLS:
            self._snapshot = await self._run(uia.capture)
            result += "\n\nScreen now:\n" + self._snapshot.to_text()
        return result


def _dispatch(name: str, args: dict, snapshot: uia.Snapshot | None) -> str:
    match name:
        case "click":
            return actions.click(snapshot, int(args["element_id"]))
        case "type_text":
            return actions.type_text(args["text"])
        case "hotkey":
            return actions.hotkey(args["keys"])
        case "scroll":
            return actions.scroll(args.get("direction", "down"), int(args.get("amount", 3)))
        case "open_app":
            return actions.open_app(args["name"])
        case "wait":
            return actions.wait(float(args.get("seconds", 1)))
        case "list_windows":
            return actions.list_windows()
        case "focus_window":
            return actions.focus_window(args["title"])
        case "close_window":
            return actions.close_window(args.get("title", ""))
        case "chrome_profiles":
            return actions.chrome_profiles()
        case "open_chrome":
            return actions.open_chrome(args["profile"], args.get("url", ""))
    return f"error: unknown tool {name}"


def _describe(name: str, args: dict, target: str) -> str:
    return {
        "click": f'Clicking "{target}"',
        "type_text": "Typing",
        "hotkey": f"Pressing {args.get('keys', '')}",
        "scroll": "Scrolling",
        "open_app": f"Opening {args.get('name', '')}",
        "wait": "Waiting",
        "list_windows": "Checking open windows",
        "focus_window": f"Switching to {args.get('title', '')}",
        "close_window": f"Closing {args.get('title') or 'window'}",
        "chrome_profiles": "Checking Chrome profiles",
        "open_chrome": f"Opening Chrome ({args.get('profile', '')})",
    }.get(name, name)
