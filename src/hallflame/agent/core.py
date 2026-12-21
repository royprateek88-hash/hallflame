"""Agent core: observes the screen and runs actions on a COM-initialised worker thread, with safety checks."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Awaitable, Callable

from hallflame.executor import actions
from hallflame.perception import screen, uia
from hallflame.safety.gate import needs_approval
from hallflame.safety.intent import blocked as intent_blocked

log = logging.getLogger(__name__)

AskApproval = Callable[[str], Awaitable[bool]]
Draw = Callable[[list], None]
_com_guards: list = []

DRAW_TOOLS = {"highlight", "point_at", "clear_drawings"}
GUIDE_TOOLS = DRAW_TOOLS | {"wait_for_user"}
HIGHLIGHT_SECONDS = 0.9  # how long a click target glows in "do" mode


def _init_com() -> None:
    import uiautomation as auto

    screen.make_dpi_aware()
    _com_guards.append(auto.UIAutomationInitializerInThread())
    uia.set_timeouts()  # a frozen app can't stall hallflame for ~20 s per call


class Observation:
    def __init__(self, text: str, jpeg: bytes | None):
        self.text = text
        self.jpeg = jpeg


class Agent:
    def __init__(self, ask_approval: AskApproval, on_status: Callable[[str], None], speed: str = "fast",
                 draw: Draw | None = None, on_state: Callable[[str], None] | None = None,
                 on_steps: Callable[[list], None] | None = None):
        self._ask = ask_approval
        self._status = on_status
        self._on_state = on_state or (lambda _s: None)
        self._on_steps = on_steps or (lambda _s: None)
        self._task_running = False
        self.steps: list[str] = []  # human-readable log of this task's actions (shown in the bar)
        self._draw = draw or (lambda _shapes: None)
        self.speed = speed
        self.mode = "do"  # "do" = act; "guide" = show the user where to click, they act
        self._pool = ThreadPoolExecutor(max_workers=1, initializer=_init_com, thread_name_prefix="uia")
        self._snapshot: uia.Snapshot | None = None
        self._shot: screen.Shot | None = None
        self._shapes: list = []
        self.paused = threading.Event()
        self.stopped = threading.Event()   # whole app stopping
        self.cancel = threading.Event()    # current task cancelled
        self.acting = threading.Event()    # set while hallflame moves the mouse
        self.last_action_end = 0.0
        self.snapshot_time = 0.0  # when the screen was last read
        self.extra_instructions: list[str] = []  # follow-ups the user adds while a task runs
        self.task_text = ""  # what the user asked for (hard rules like 'don't save' are checked against it)

    # ------------------------------------------------------------------ helpers

    @property
    def task_running(self) -> bool:
        return self._task_running

    @task_running.setter
    def task_running(self, running: bool) -> None:
        if running and not self._task_running:
            self.steps = []
            self._on_steps([])
        self._task_running = running
        self._on_state("working" if running else "idle")

    def _log_step(self, name: str, args: dict, target: str, result: str) -> None:
        text = _describe(name, args, target)
        if result.startswith(("error", "warning", "denied")):
            text += f" — {result.split(':', 1)[-1].strip()[:60]}"
        self.steps.append(text)
        self._on_steps(list(self.steps))

    @property
    def last_snapshot(self) -> uia.Snapshot | None:
        return self._snapshot

    def status(self, text: str) -> None:
        self._status(text)

    def agent_busy(self) -> bool:
        """True while hallflame itself is moving the mouse (plus a short grace period)."""
        return self.acting.is_set() or time.monotonic() - self.last_action_end < 0.6

    def add_instruction(self, text: str) -> None:
        self.extra_instructions.append(text)
        self.task_text += "\n" + text

    def take_instructions(self) -> list[str]:
        out, self.extra_instructions = self.extra_instructions, []
        return out

    def draw(self, shapes: list, replace: bool = True) -> None:
        self._shapes = list(shapes) if replace else self._shapes + list(shapes)
        self._draw(list(self._shapes))

    def clear_drawings(self) -> None:
        self.draw([])

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    # ------------------------------------------------------------------ observe

    async def observe(self, with_screenshot: bool | None = None, step: int = 1, hint: str = "") -> Observation:
        """Read the current app. `with_screenshot=None` lets the speed mode decide."""

        def work():
            snap = uia.capture()
            want = with_screenshot
            if want is None:
                want = self._wants_screenshot(snap, step, hint)
            shot = screen.capture(snap.hwnd) if (want and snap.hwnd) else None
            return snap, shot

        self._snapshot, self._shot = await self._run(work)
        self.snapshot_time = time.monotonic()
        windows = await self._run(actions.list_windows)
        text = f"Open windows (front first):\n{windows}\n\nCurrent app:\n{self._snapshot.to_text()}"
        if self._shot is None:
            text += "\n(no screenshot this step — ask for one by calling wait(0) if you need to see the screen)"
        return Observation(text, self._shot.jpeg if self._shot else None)

    def _wants_screenshot(self, snap: uia.Snapshot, step: int, hint: str) -> bool:
        if self.speed == "careful" or self.mode == "guide":
            return True
        poor_tree = len(snap.elements) < 8
        unsure = any(w in hint for w in ("error", "warning", "unknown", "no movement", "still open", "wait"))
        return step == 1 or poor_tree or snap.is_browser or unsure or step % 3 == 0

    def blocked(self) -> str | None:
        if self.stopped.is_set():
            return "stopped: the user stopped hallflame. Do not continue."
        if self.cancel.is_set():
            return "cancelled: the user cancelled this task. Stop now."
        return None

    async def wait_while_paused(self, limit: float = 120.0) -> None:
        """The user grabbed the mouse: hold the next action until they let go (or cancel)."""
        waited = 0.0
        while self.paused.is_set() and not self.cancel.is_set() and not self.stopped.is_set() and waited < limit:
            await asyncio.sleep(0.1)
            waited += 0.1

    # ------------------------------------------------------------------ act

    async def call(self, name: str, args: dict) -> str:
        await self.wait_while_paused()
        if (b := self.blocked()):
            return b
        if self.mode == "guide" and name not in GUIDE_TOOLS:
            return ("error: guide mode — don't act yourself. Highlight or point at what the user should do, "
                    "tell them in the label, then wait_for_user.")

        if name in DRAW_TOOLS:
            return self._drawing_tool(name, args)
        if name == "wait_for_user":
            self.status("Your turn — follow the highlight")
            return await self._run(actions.wait_for_change, float(args.get("seconds", 30)), self.cancel)

        if name in ("click_named", "type_named"):  # instant "click Save" / "type X in the search box"
            name, args = await self._resolve_named(name, args)
            if name.startswith("error"):
                return name

        target_name, target_rect = "", None
        if name in ("click", "type_into") or (name == "scroll" and args.get("element_id") is not None):
            el = self._snapshot.elements.get(int(args.get("element_id", -1))) if self._snapshot else None
            if el is None:
                return f"error: no element [{args.get('element_id')}] on screen now"
            target_name, target_rect = el.name, el.rect
        elif name == "click_at":
            target_name = str(args.get("label", ""))
            if self._shot:
                x, y = self._shot.to_screen(float(args.get("x", 0)), float(args.get("y", 0)))
                target_rect = (x - 14, y - 14, x + 14, y + 14)

        if (why_not := intent_blocked(self.task_text, name, args, target_name)):
            log.info("%s %s -> %s", name, args, why_not)
            return why_not

        window = self._snapshot.window_title if self._snapshot else ""
        reason = needs_approval(name, args, target_name, window)
        if reason:
            if target_rect:
                self._flash(target_rect, f"Allow: {reason}?", ttl=0)
            self._status(f"Waiting for approval: {reason}")
            approved = await self._ask(reason)
            self.clear_drawings()
            if not approved:
                return f"denied: the user did not approve '{reason}'. Don't try another way to do it."

        self._status(_describe(name, args, target_name))
        self.acting.set()
        try:
            result = await self._run(_dispatch, name, args, self._snapshot, self._shot)
        except Exception as exc:  # surface failures to the model, don't crash the session
            log.exception("tool %s failed", name)
            result = f"error: {type(exc).__name__}: {exc}"
        finally:
            self.acting.clear()
            self.last_action_end = time.monotonic()
        log.info("%s %s -> %s", name, args, result)
        if target_rect and name in ("click", "click_at") and not result.startswith("error"):
            self._ripple(target_rect)  # a ripple where hallflame clicked
        self._log_step(name, args, target_name, result)
        return result

    async def _resolve_named(self, name: str, args: dict) -> tuple[str, dict]:
        """Find an element by its visible name on the current screen (no AI needed)."""
        wanted = str(args.get("name") or args.get("field") or "")
        fresh = time.monotonic() - self.snapshot_time < 1.2 and self.snapshot_time > self.last_action_end
        el = find_named(self._snapshot, wanted, text_field=name == "type_named") if fresh else None
        if el is None:  # not on the screen-feed's latest reading (or it's stale): read the screen now
            await self.observe(with_screenshot=False)
            el = find_named(self._snapshot, wanted, text_field=name == "type_named")
        if el is None and wanted.strip():  # maybe it's in another open window: look behind the front one
            el = await self._find_in_other_windows(wanted, text_field=name == "type_named")
        if el is None:
            return f"error: couldn't find \"{wanted}\" on screen — use do_task instead", {}
        if name == "click_named":
            return "click", {"element_id": el.id, "double": bool(args.get("double", False))}
        return "type_into", {"element_id": el.id, "text": str(args.get("text", ""))}

    async def _find_in_other_windows(self, wanted: str, text_field: bool, limit: int = 4):
        from hallflame.executor import win32

        front = self._snapshot.hwnd if self._snapshot else None
        for hwnd, _title in win32.list_windows()[:limit + 1]:
            if hwnd == front:
                continue
            snap = await self._run(uia.capture, 40, hwnd)
            el = find_named(snap, wanted, text_field=text_field)
            if el is not None:
                await self._run(win32.focus, hwnd)
                self._snapshot = await self._run(uia.capture, 40, hwnd)  # fresh ids, now in front
                self.snapshot_time = time.monotonic()
                return find_named(self._snapshot, wanted, text_field=text_field)
        return None

    def _ripple(self, rect) -> None:
        from hallflame.overlay.drawings import RIPPLE_SECONDS
        from hallflame.overlay.shapes import Shape

        left, top, right, bottom = rect
        self.draw([Shape("ripple", (left + right) / 2, (top + bottom) / 2,
                         expires=time.monotonic() + RIPPLE_SECONDS)], replace=False)

    def _flash(self, rect, text: str, ttl: float = HIGHLIGHT_SECONDS) -> None:
        from hallflame.overlay.shapes import Shape

        left, top, right, bottom = rect
        self.draw([Shape("box", left, top, right - left, bottom - top, text,
                         time.monotonic() + ttl if ttl else 0)])

    def _drawing_tool(self, name: str, args: dict) -> str:
        from hallflame.overlay.shapes import Shape

        if name == "clear_drawings":
            self.clear_drawings()
            return "cleared"
        label = str(args.get("label", ""))
        if name == "highlight":
            el = self._snapshot.elements.get(int(args.get("element_id", -1))) if self._snapshot else None
            if el is None:
                return f"error: no element [{args.get('element_id')}] on screen now"
            left, top, right, bottom = el.rect
            self.draw([Shape("box", left, top, right - left, bottom - top, label)],
                      replace=not args.get("keep", False))
            return f"highlighted {el.describe()}"
        if name == "point_at":
            if self._shot is None:
                return "error: no screenshot to point on"
            x, y = self._shot.to_screen(float(args.get("x", 0)), float(args.get("y", 0)))
            self.draw([Shape("pointer", x, y, text=label)], replace=not args.get("keep", False))
            return f"pointing at ({args.get('x')},{args.get('y')})"
        return f"error: unknown drawing tool {name}"


def _dispatch(name: str, args: dict, snapshot, shot) -> str:
    a = args
    match name:
        case "click":
            return actions.click(snapshot, a["element_id"], bool(a.get("double", False)))
        case "click_at":
            return actions.click_at(shot, float(a["x"]), float(a["y"]), bool(a.get("double", False)))
        case "type_into":
            return actions.type_into(snapshot, a["element_id"], a["text"], bool(a.get("clear", True)))
        case "type_text":
            return actions.type_text(a["text"], bool(a.get("force", False)))
        case "hotkey":
            return actions.hotkey(a["keys"])
        case "scroll":
            eid = a.get("element_id")
            return actions.scroll(snapshot, a.get("direction", "down"), int(a.get("pages", 1)),
                                  int(eid) if eid is not None else None)
        case "open_app":
            return actions.open_app(a["name"], bool(a.get("new_window", False)))
        case "wait":
            return actions.wait(float(a.get("seconds", 1)))
        case "focus_window":
            return actions.focus_window(a["title"])
        case "close_window":
            return actions.close_window(a.get("title", ""))
        case "window_state":
            return actions.window_state(str(a.get("action", "")), a.get("title", ""))
        case "chrome_profiles":
            return actions.chrome_profiles()
        case "open_chrome":
            return actions.open_chrome(a["profile"], a.get("url", ""))
    return f"error: unknown tool {name}"


def _describe(name: str, args: dict, target: str) -> str:
    return {
        "click": f'Clicking "{target}"',
        "click_at": f"Clicking {args.get('label') or 'on screen'}",
        "type_into": f'Typing into "{target}"',
        "type_text": "Typing",
        "hotkey": f"Pressing {args.get('keys', '')}",
        "scroll": f"Scrolling {args.get('direction', 'down')}",
        "open_app": f"Opening {args.get('name', '')}",
        "wait": "Waiting",
        "focus_window": f"Switching to {args.get('title', '')}",
        "close_window": f"Closing {args.get('title') or 'window'}",
        "window_state": f"{str(args.get('action', '')).capitalize()} {args.get('title') or 'window'}",
        "chrome_profiles": "Checking Chrome profiles",
        "open_chrome": f"Opening Chrome ({args.get('profile', '')})",
    }.get(name, name)


TEXT_KINDS = {"EditControl", "DocumentControl", "ComboBoxControl"}
CLICK_KINDS = {"ButtonControl", "HyperlinkControl", "MenuItemControl", "ListItemControl", "TabItemControl",
               "CheckBoxControl", "RadioButtonControl", "TreeItemControl", "SplitButtonControl", "DataItemControl"}


def find_named(snapshot, wanted: str, text_field: bool = False):
    """Best element whose name matches what the user said ("save", "search box", "Item 150")."""
    if snapshot is None:
        return None
    if not wanted.strip():  # "type X here" with no field named: use the only text box, if there's one
        fields = [e for e in snapshot.elements.values() if e.kind in TEXT_KINDS]
        return fields[0] if text_field and len(fields) == 1 else None
    w = wanted.lower().strip()
    for filler in (" button", " box", " field", " link", " tab", "the "):
        w = w.replace(filler, " ")
    w = " ".join(w.split())
    kinds = TEXT_KINDS if text_field else CLICK_KINDS
    best, best_score = None, 0
    for el in snapshot.elements.values():
        name = (el.name or "").lower().strip()
        if not name:
            continue
        if name == w:
            score = 100
        elif name.startswith(w) or w.startswith(name):
            score = 70
        elif w in name:
            score = 50
        elif all(part in name for part in w.split()):
            score = 40
        else:
            continue
        if el.kind in kinds:
            score += 20
        elif text_field:
            continue  # typing needs a text field
        if "disabled" in el.states:
            score -= 30
        if score > best_score:
            best, best_score = el, score
    if best is None and text_field:  # "type X in the search box" with an unnamed box: use the only field
        fields = [e for e in snapshot.elements.values() if e.kind in TEXT_KINDS]
        if len(fields) == 1:
            return fields[0]
    return best
