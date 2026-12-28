"""Agent core: observes the screen and runs actions on a COM-initialised worker thread, with safety checks."""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Awaitable, Callable

from hallflame.executor import actions
from hallflame import logsafe
from hallflame.perception import private, screen, uia
from hallflame.safety.gate import needs_approval
from hallflame.safety.intent import blocked as intent_blocked, norm_keys

log = logging.getLogger(__name__)

AskApproval = Callable[[str], Awaitable[bool]]
Draw = Callable[[list], None]
_com_guards: list = []

DRAW_TOOLS = {"highlight", "point_at", "clear_drawings"}
GUIDE_TOOLS = DRAW_TOOLS | {"wait_for_user"}
HIGHLIGHT_SECONDS = 0.9  # how long a click target glows in "do" mode
PAUSE_LIMIT = 30.0       # give up waiting for the user's mouse after this long (the planner then asks them)
REUSE_SECONDS = 1.0      # a reading this fresh (and taken after the last action) is reused, not re-captured
PROBE_BUDGET = 2.0       # seconds to spend looking for a named element in background windows
# refused in apps on the user's private list (keys too, except the ones that only switch or close windows)
LOOK_TOOLS = {"click", "click_at", "type_into", "type_text", "click_named", "type_named", "hotkey"}
WINDOW_KEYS = {norm_keys(k) for k in ("alt+tab", "alt+shift+tab", "alt+esc", "alt+f4", "ctrl+w", "ctrl+f4",
                                      "ctrl+shift+w", "ctrl+t", "ctrl+n", "ctrl+tab", "ctrl+shift+tab")}
FRONT_TOOLS = {"click", "click_at", "type_into", "type_text", "hotkey", "scroll"}  # act on the front window
NAV_TOOLS = {"open_app", "open_chrome", "open_url", "focus_window"}  # these swap the front window/page


def _acts_in_app(name: str, args: dict) -> bool:
    if name != "hotkey":
        return name in LOOK_TOOLS
    from hallflame.executor import win32

    keys = str(args.get("keys", ""))
    try:
        return norm_keys(keys) not in WINDOW_KEYS and not win32.is_global_combo(keys)  # (media keys, Win+…)
    except ValueError:  # no such key: nothing will be pressed
        return False


def _is_password(control) -> bool:
    """Is this field (None = the focused one) a password box? Asked of Windows: names can be empty or in any language."""
    import uiautomation as auto

    from hallflame.executor import win32

    try:
        if control is None:
            win32.ensure_target_focused()  # (after a typed command hallflame's own pill has the focus)
            control = auto.GetFocusedControl()
        return bool(control is not None and control.IsPassword)
    except Exception:  # noqa: BLE001 - gone, or an app that doesn't answer
        return False


def _init_com() -> None:
    import uiautomation as auto

    screen.make_dpi_aware()
    _com_guards.append(auto.UIAutomationInitializerInThread())
    uia.set_timeouts()  # a frozen app can't stall hallflame for ~20 s per call


NO_PICTURE = "(no screenshot this step"  # start of the last line of a reading without one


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
        # Something didn't work, in the words the pointer's chip shows + the reason (the voice explains it), and
        # the next action that did work.
        self.on_trouble: Callable[[str, str], None] = lambda _label, _why: None
        self.on_recovered: Callable[[], None] = lambda: None
        self.trouble = ""  # that label for the last action ("" = it worked)
        self._draw = draw or (lambda _shapes: None)
        self.speed = speed
        self.mode = "do"  # "do" = act; "guide" = show the user where to click, they act
        self._pool = ThreadPoolExecutor(max_workers=1, initializer=_init_com, thread_name_prefix="uia")
        self._snapshot: uia.Snapshot | None = None
        self._shot: screen.Shot | None = None
        self._shapes: list = []
        self.paused = threading.Event()
        self._user_moved = False           # the user had the mouse since the last look: they may have switched windows
        self._work_window: int | None = None  # the front window at our last look or action
        self.stopped = threading.Event()   # whole app stopping
        self.cancel = threading.Event()    # current task cancelled
        self.user_stops = 0                # times the user pressed Stop / double Esc (see user_stop)
        self.asking = False                # an Allow/Deny card is open
        self.acting = threading.Event()    # set while hallflame moves the mouse
        self.last_action_end = 0.0
        self.snapshot_time = 0.0  # when the screen was last read
        self._snapshot_started = 0.0  # when that reading began (it's only valid for actions before this)
        self._read_title = ""  # the front window's title when that reading began
        self._obs: Observation | None = None  # the last reading, for reuse while it's fresh
        self._inflight: asyncio.Future | None = None  # a reading still running on the worker
        self.paused_seconds = 0.0  # total time spent waiting for the user's mouse (kept out of act timings)
        self.extra_instructions: list[str] = []  # follow-ups the user adds while a task runs
        self.private_step = False  # this task typed a password or needed an OK: its details stay out of memory
        self.typed_password = False  # ...and a routine recorded from it can't be saved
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

    def forget_screen(self) -> None:
        """Drop the last reading (the list of private apps changed): the next look reads again."""
        self._snapshot = self._shot = self._obs = None
        self.snapshot_time = 0.0

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    def user_stop(self) -> None:
        """Stop button / double Esc. Counted, because a request that is just starting clears `cancel`."""
        self.user_stops += 1
        self.cancel.set()

    def user_paused(self) -> None:
        """The user grabbed the mouse."""
        self._user_moved = True
        self.paused.set()

    # ------------------------------------------------------------------ observe

    async def observe(self, with_screenshot: bool | None = None, step: int = 1, hint: str = "") -> Observation:
        """Read the current app. `with_screenshot=None` lets the speed mode decide.

        A first look (task start, instant command, screen feed) reuses a reading that is still fresh instead of
        queueing a second full capture behind it on the single worker; later planner steps always follow an
        action, so they always read again."""
        if step == 1:
            if self._inflight is not None and not self._inflight.done():
                await asyncio.wait([self._inflight])  # don't capture twice in a row: wait for that one
            if (cached := self._reusable(with_screenshot, hint)) is not None:
                return cached
        self._inflight = asyncio.ensure_future(self._capture(with_screenshot, step, hint))
        return await asyncio.shield(self._inflight)  # a cancelled caller mustn't cancel others' reading

    async def _capture(self, with_screenshot: bool | None, step: int, hint: str) -> Observation:
        def work():
            snap = uia.capture()
            want = with_screenshot
            if want is None:
                want = self._wants_screenshot(snap, step, hint)
            shot = screen.capture(snap.hwnd) if (want and snap.hwnd) else None
            return snap, shot

        started, front = time.monotonic(), _front_title()
        self._user_moved = False
        self._snapshot, self._shot = await self._run(work)
        self._work_window = self._snapshot.hwnd
        self._read_title = front
        self.snapshot_time, self._snapshot_started = time.monotonic(), started
        windows = await self._run(actions.list_windows)
        windows = private.scrub(windows, private.titles())
        text = f"Open windows (front first):\n{windows}\n\nCurrent app:\n{self._snapshot.to_text()}"
        if self._shot is None:
            text += f"\n{NO_PICTURE} — ask for one by calling wait(0) if you need to see the screen)"
        self._obs = Observation(text, self._shot.jpeg if self._shot else None)
        return self._obs

    def _reusable(self, with_screenshot: bool | None, hint: str) -> Observation | None:
        snap, obs = self._snapshot, self._obs
        if obs is None or snap is None or self.acting.is_set():
            return None
        if self._snapshot_started <= self.last_action_end or time.monotonic() - self.snapshot_time > REUSE_SECONDS:
            return None  # something happened since, or it's simply old
        want = with_screenshot if with_screenshot is not None else self._wants_screenshot(snap, 1, hint)
        if want and obs.jpeg is None:
            return None
        from hallflame.executor import win32

        if snap.hwnd != win32.target_window():
            return None  # the user switched windows since
        if self._read_title != _front_title():
            return None  # same window, other page or tab
        return obs

    def _wants_screenshot(self, snap: uia.Snapshot, step: int, hint: str) -> bool:
        if self.speed == "careful" or self.mode == "guide":
            return True
        poor_tree = len(snap.elements) < 8
        unsure = any(w in hint for w in ("error", "warning", "unknown", "no movement", "still open", "wait"))
        return step == 1 or poor_tree or snap.is_browser or unsure or step % 3 == 0 or _navigated(hint)

    def blocked(self) -> str | None:
        if self.stopped.is_set():
            return "stopped: the user stopped hallflame. Do not continue."
        if self.cancel.is_set():
            return "cancelled: the user cancelled this task. Stop now."
        return None

    async def wait_while_paused(self, limit: float | None = None) -> float:
        """The user grabbed the mouse: hold the next action until they let go (or cancel).
        Returns how long it waited; the caller must not act if `paused` is still set afterwards."""
        limit = PAUSE_LIMIT if limit is None else limit
        start = time.monotonic()
        if self.paused.is_set():
            self._user_moved = True
        while self.paused.is_set() and not self.blocked() and time.monotonic() - start < limit:
            await asyncio.sleep(0.1)
        waited = time.monotonic() - start
        self.paused_seconds += waited
        return waited

    # ------------------------------------------------------------------ act

    async def call(self, name: str, args: dict) -> str:
        """Do one action; what went wrong, if anything, is shown and explained."""
        result = await self._call(name, args)
        self.trouble = _trouble(name, args, result)
        if self.trouble:
            self.on_trouble(self.trouble, result.split(":", 1)[-1].strip())
        elif name not in GUIDE_TOOLS and name != "wait" and not result.startswith(
                ("error", "warning", "denied", "blocked", "cancelled", "stopped", "paused")):
            self.on_recovered()
        return result

    async def _call(self, name: str, args: dict) -> str:
        if (paused := await self.wait_while_paused()) >= 0.5:
            log.info("held %s for %.1fs while the user had the mouse", name, paused)
        if (b := self.blocked()):
            log.info("%s %s -> %s", name, logsafe.args(args), logsafe.result(b))
            return b
        if self.paused.is_set():  # never act under the user's hand, however long they keep it
            return "paused: the user is using the mouse, so nothing was done. Stop and ask_user, or done."
        if self._user_moved and self._work_window and _needs_front(name, args) and _front_window() != self._work_window:
            log.info("%s %s not done: the user switched windows during the pause", name, logsafe.args(args))
            return "error: the user switched to another window meanwhile. Nothing was done; look again."
        if _acts_in_app(name, args) and private.is_private(_front_window()):
            log.info("%s not done: a private app is in front", name)
            self.private_step = True
            return private.REFUSED
        if self.mode == "guide" and name not in GUIDE_TOOLS:
            return ("error: guide mode — don't act yourself. Highlight or point at what the user should do, "
                    "tell them in the label, then wait_for_user.")
        try:  # a null or non-numeric argument from the model becomes an error it can fix, not a dead task
            if name in DRAW_TOOLS:
                return self._drawing_tool(name, args)
            if name == "wait_for_user":
                self.status("Your turn — follow the highlight")
                return await self._wait_for_user(float(args.get("seconds", 30)))

            if name in ("click_named", "type_named"):  # instant "click Save" / "type X in the search box"
                name, args = await self._resolve_named(name, args)
                if (b := self.blocked()):  # "stop" said while the screen was being read
                    return b
                if name.startswith("error"):
                    return name
            # Bind the reading now: the screen feed may replace (and renumber) it while approval is pending.
            snap, shot = self._snapshot, self._shot
            el, target_name, target_rect = _target(name, args, snap, shot)
            seconds = float(args.get("seconds", 1)) if name == "wait" else 0.0
        except (TypeError, ValueError) as exc:
            return f"error: bad arguments for {name}: {exc}"
        if isinstance(el, str):
            return el

        if (why_not := intent_blocked(self.task_text, name, args, target_name)):
            log.info("%s %s -> %s", name, logsafe.args(args), logsafe.result(why_not))
            return why_not

        window = snap.window_title if snap else ""
        if name == "type_text" and snap is not None and _front_window() != snap.hwnd:
            window = _front_title() or window  # keys go to the window in front: judge (and name) that one
        one_key = name == "hotkey" and len(str(args.get("keys", "")).strip()) == 1  # a password can be keyed in
        if (name in ("type_text", "type_into") or one_key) and await self._run(_is_password, getattr(el, "control", None)):
            target_name = "Password" if "password" not in target_name.lower() else target_name
            self.private_step = self.typed_password = True
            logsafe.hide(str(args.get("text", "")))
        reason = needs_approval(name, args, target_name, window)
        if reason:
            self.private_step = True
            if name in ("type_text", "type_into"):  # into a terminal: may be a sudo or ssh password
                self.typed_password = True
            if target_rect:
                self._flash(target_rect, f"Allow: {reason}?", ttl=0)
            self._status(f"Waiting for approval: {reason}")
            front = _front_window()
            self.asking = True
            try:
                approved = await self._ask(reason)
            finally:
                self.asking = False
            self.clear_drawings()
            if (b := self.blocked()):  # "stop" said while the card was up: an Allow click can't revive it
                log.info("%s %s -> %s", name, logsafe.args(args), logsafe.result(b))
                return b
            if not approved:
                return f"denied: the user did not approve '{reason}'. Don't try another way to do it."
            if (changed := await self._changed_since(name, snap, el, front)):
                return changed

        self._status(_describe(name, args, target_name))
        if name == "wait":  # no mouse, no worker: a cancel ends it at once and other reads aren't queued behind
            result = await self._wait(seconds)
        elif (b := self.blocked()):
            return b
        else:
            self.acting.set()
            hidden = private.titles()  # (before and after: the action may open or close a private window)
            try:
                result = await self._run(_dispatch, name, args, snap, shot, self.cancel)
            except Exception as exc:  # surface failures to the model, don't crash the session
                log.exception("tool %s failed", name)
                result = f"error: {type(exc).__name__}: {exc}"
            finally:
                self.acting.clear()
                self.last_action_end = time.monotonic()
            hidden += private.titles()
            shown = result
            result = private.scrub(result, hidden)
            about = str(args.get("title") or args.get("name") or "").strip().lower()
            if (result != shown or private.is_private(_front_window())
                    or len(about) > 2 and any(re.search(rf"(?<!\w){re.escape(about)}(?!\w)", t.lower()) for t in hidden)):
                self.private_step = True  # it opened, closed or used an app you keep private
        log.info("%s %s -> %s", name, logsafe.args(args), logsafe.result(result))
        if target_rect and name in ("click", "click_at") and not result.startswith("error"):
            self._ripple(target_rect)  # a ripple where hallflame clicked
        self._log_step(name, args, target_name, result)
        if name in NAV_TOOLS and self.task_running and not result.startswith("error"):
            await self._settle()
        self._work_window = _front_window()
        return result

    async def confirm(self, what: str) -> bool:
        """Ask with the Allow / Deny card for something that isn't an action on the screen."""
        self.cancel.clear()
        self.asking = True
        try:
            return bool(await self._ask(what)) and self.blocked() is None
        finally:
            self.asking = False

    async def _changed_since(self, name: str, snap, el, front: int | None) -> str | None:
        """After an approval wait, make sure what was approved is still what we'd act on."""
        # Keys go to whatever is in front (their last screen reading may be of another window: they don't need
        # one); clicks go to the window that was read.
        expected = front if name in ("hotkey", "type_text") else (snap.hwnd if snap is not None else None)
        if name in FRONT_TOOLS and expected and _front_window() != expected:
            return ("error: a different window came to the front while waiting for approval. "
                    "Nothing was done; look again.")
        if el is not None and el.control is not None and not await self._run(_still_there, el):
            return (f"error: {el.describe()} changed or disappeared while waiting for approval. "
                    "Nothing was done; look again.")
        return None

    async def _wait(self, seconds: float) -> str:
        end = time.monotonic() + min(max(seconds, 0), 10)
        while time.monotonic() < end:
            if (b := self.blocked()):
                return b
            await asyncio.sleep(0.1)
        return f"waited {seconds}s"  # "waited 0…" is how the planner asks for a screenshot: keep the wording

    async def _wait_for_user(self, seconds: float) -> str:
        """Guide mode: wait until the user changes something on screen. Polls in async code so a cancel is seen
        within ~0.1 s and other worker jobs can run between the readings."""
        seconds = min(max(seconds, 1), 120)
        before = await self._run(actions._screen_fingerprint)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for _ in range(7):
                if (b := self.blocked()):
                    return b
                await asyncio.sleep(0.1)
            if await self._run(actions._screen_fingerprint) != before:
                await asyncio.sleep(0.5)  # let it settle
                return "the screen changed — check whether the user did the step"
        return f"no change after {seconds:.0f}s — the user may be stuck; re-explain or ask_user"

    async def _settle(self, limit: float = 1.5) -> None:
        """After switching windows/pages, wait until the front window and its title stop changing, so the next
        look shows the new screen instead of costing the model a round asking to wait."""
        from hallflame.executor import win32

        def reading():
            hwnd = win32.target_window()
            return hwnd, win32._title(hwnd) if hwnd else ""

        end, last = time.monotonic() + limit, reading()
        while time.monotonic() < end and not self.blocked():
            await asyncio.sleep(0.15)
            if (now := reading()) == last:
                return
            last = now

    async def _resolve_named(self, name: str, args: dict) -> tuple[str, dict]:
        """Find an element by its visible name on the current screen (no AI needed)."""
        wanted = str(args.get("name") or args.get("field") or "")
        asked = time.monotonic()
        text_field = name == "type_named"
        fresh = (asked - self.snapshot_time < 1.2 and self.snapshot_time > self.last_action_end
                 and self._snapshot is not None and self._snapshot.hwnd == _front_window()  # (not the window
                 and self._read_title == _front_title())                                    # they just left)
        el = find_named(self._snapshot, wanted, text_field=text_field) if fresh else None
        if el is None:  # not on the screen-feed's latest reading (or it's stale): read the screen now
            if fresh:
                self.snapshot_time = 0.0  # that reading lacks it (page still loading?): don't reuse it
            await self.observe(with_screenshot=False)
            el = find_named(self._snapshot, wanted, text_field=text_field)
        if el is None and self._snapshot_started < asked:
            # That was a reading already under way when you asked: what you mean may have appeared since.
            self.snapshot_time = 0.0
            await self.observe(with_screenshot=False)
            el = find_named(self._snapshot, wanted, text_field=text_field)
        if el is None and wanted.strip():  # maybe it's in another open window: look behind the front one
            el = await self._find_in_other_windows(wanted, text_field=text_field)
        if el is None:
            return (f"error: couldn't find \"{wanted}\" on screen; nothing was done. "
                    "Tell the user, or ask what they meant."), {}
        if name == "click_named":
            return "click", {"element_id": el.id, "double": bool(args.get("double", False))}
        return "type_into", {"element_id": el.id, "text": str(args.get("text", ""))}

    async def _find_in_other_windows(self, wanted: str, text_field: bool, limit: int = 4):
        from hallflame.executor import win32

        front = self._snapshot.hwnd if self._snapshot else None
        deadline = time.monotonic() + PROBE_BUDGET  # each probe is a full walk: don't keep the user waiting
        for hwnd, _title in win32.list_windows()[:limit + 1]:
            if hwnd == front or _hidden(hwnd):
                continue
            if time.monotonic() > deadline or self.blocked():
                break
            snap = await self._run(uia.capture, 40, hwnd)
            el = find_named(snap, wanted, text_field=text_field)
            if el is not None:
                if self.blocked():
                    return None
                await self._run(win32.focus, hwnd)
                self._snapshot = await self._run(uia.capture, 40, hwnd)  # fresh ids, now in front
                self.snapshot_time = time.monotonic()
                self._read_title, self._work_window = _front_title(), hwnd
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


def _needs_front(name: str, args: dict) -> bool:
    """Does this action land in whatever window is in front? (Win+D, volume keys and the like don't.)"""
    if name == "hotkey":
        keys = norm_keys(args.get("keys", ""))
        return "win" not in keys.split("+") and not keys.startswith(("volume", "media"))
    return name in FRONT_TOOLS or name in ("close_window", "window_state") and not args.get("title")


def _front_window() -> int | None:
    from hallflame.executor import win32

    return win32.target_window()


def _front_title() -> str:
    from hallflame.executor import win32

    hwnd = win32.target_window()
    return win32._title(hwnd) if hwnd else ""


def _target(name: str, args: dict, snap, shot):
    """(element, its name, its rect) for an action; element is an error string when the id isn't on screen."""
    el, target_name, target_rect = None, "", None
    if name in ("click", "type_into") or (name == "scroll" and args.get("element_id") is not None):
        el = snap.elements.get(int(args.get("element_id", -1))) if snap else None
        if el is None:
            return f"error: no element [{args.get('element_id')}] on screen now", "", None
        target_name, target_rect = el.name, el.rect
    elif name == "click_at":
        target_name = str(args.get("label", ""))
        if shot:
            x, y = shot.to_screen(float(args.get("x", 0)), float(args.get("y", 0)))
            target_rect = (x - 14, y - 14, x + 14, y + 14)
    return el, target_name, target_rect


def _still_there(el) -> bool:
    """The approved element is still alive and still the same thing (runs on the UIA worker)."""
    try:
        ctrl = el.control
        return ctrl.ControlTypeName == el.kind and (ctrl.Name or "")[:80] == el.name and not ctrl.IsOffscreen
    except Exception:  # COMError: the element is gone
        return False


def _hidden(hwnd: int) -> bool:
    """Minimized or cloaked (suspended UWP app, other virtual desktop): nothing on it can be clicked."""
    import ctypes
    from ctypes import wintypes

    try:
        if ctypes.windll.user32.IsIconic(hwnd):
            return True
        cloaked = wintypes.DWORD()
        ok = ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked),
                                                        ctypes.sizeof(cloaked))  # DWMWA_CLOAKED
        return ok == 0 and cloaked.value != 0
    except (AttributeError, OSError):
        return False


def _navigated(hint: str) -> bool:
    """The last action switched windows or pages: the tree alone won't show whether it worked."""
    h = hint.lower()
    if h.startswith(("opened", "launched", "focused")) or "switched to it" in h:
        return True
    if h.startswith("clicked") and any(f" {k} " in hint for k in ("Hyperlink", "TabItem")):
        return True
    return h.startswith("pressed") and any(k in h for k in ("enter", "f5", "alt+left", "alt+right"))


def _dispatch(name: str, args: dict, snapshot, shot, cancel=None) -> str:
    a = args
    match name:
        case "click":
            return actions.click(snapshot, a["element_id"], bool(a.get("double", False)))
        case "click_at":
            return actions.click_at(shot, float(a["x"]), float(a["y"]), bool(a.get("double", False)))
        case "type_into":
            clear = a.get("clear")  # None: the action decides (single-line fields yes, documents never)
            return actions.type_into(snapshot, a["element_id"], a["text"], None if clear is None else bool(clear),
                                     cancel=cancel)
        case "type_text":
            return actions.type_text(a["text"], bool(a.get("force", False)), cancel=cancel)
        case "hotkey":
            return actions.hotkey(a["keys"], int(a.get("times") or 1))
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
            return actions.open_chrome(str(a.get("profile") or ""), a.get("url", ""))
        case "open_url":
            return actions.open_url(a["url"])
    from hallflame.executor import system  # direct system tools (volume, settings…) declared in one table

    if (spec := system.BY_NAME.get(name)) is not None:
        return spec["fn"](**{k: a[k] for k in spec["parameters"] if k in a})
    return f"error: unknown tool {name}"


# errors only the planner cares about: it asked for something odd and simply asks again
_INTERNAL = ("error: guide mode", "error: bad arguments", "error: unknown", "error: no element [", "error: no screenshot")


def _trouble(name: str, args: dict, result: str) -> str:
    """The few words that say what didn't work ("" = it did, or it isn't worth telling)."""
    if not result.startswith("error") or result.startswith(_INTERNAL):
        return ""
    if name in ("click", "click_at", "click_named"):
        return "Click didn't work"
    if name in ("type_into", "type_text", "type_named"):
        return "Couldn't type"
    if name == "scroll":
        return "Couldn't scroll"
    if name.startswith("open_"):
        return "Couldn't open it"
    if name == "focus_window":
        return "Couldn't switch"
    if name == "close_window":
        return "Couldn't close it"
    return "Didn't work"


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
        "open_url": f"Opening {args.get('url', '')}",
    }.get(name, name)


TEXT_KINDS = {"EditControl", "DocumentControl", "ComboBoxControl"}


def _is_text_field(el) -> bool:
    """A field you can type into. A web page's / WebView's root Document (its value is the URL) or a read-only
    document is not one, even though it has the Document kind."""
    if el.kind not in TEXT_KINDS:
        return False
    if el.kind == "DocumentControl":
        value = (el.value or "").lower()
        if value.startswith(("http://", "https://", "file://")) or {"read-only", "readonly"} & set(el.states):
            return False
    return True
CLICK_KINDS = {"ButtonControl", "HyperlinkControl", "MenuItemControl", "ListItemControl", "TabItemControl",
               "CheckBoxControl", "RadioButtonControl", "TreeItemControl", "SplitButtonControl", "DataItemControl"}


def find_named(snapshot, wanted: str, text_field: bool = False):
    """Best element whose name matches what the user said ("save", "search box", "Item 150")."""
    if snapshot is None:
        return None
    if not wanted.strip():  # "type X here" with no field named: use the only text box, if there's one
        fields = [e for e in snapshot.elements.values() if _is_text_field(e)]
        return fields[0] if text_field and len(fields) == 1 else None
    w = wanted.lower().strip()
    for filler in (" button", " box", " field", " link", " tab", "the "):
        w = w.replace(filler, " ")
    w = " ".join(w.split())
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
        if (_is_text_field(el) if text_field else el.kind in CLICK_KINDS):
            score += 20
        elif text_field:
            continue  # typing needs a text field
        if "disabled" in el.states:
            score -= 30
        if score > best_score:
            best, best_score = el, score
    if best is None and text_field:  # "type X in the search box" with an unnamed box: use the only field
        fields = [e for e in snapshot.elements.values() if _is_text_field(e)]
        if len(fields) == 1:
            return fields[0]
    return best
