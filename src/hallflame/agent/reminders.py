"""Reminders: at a time, repeating, or when an app opens. And (off by default) a few suggestions from your habits.

Kept in %APPDATA%\\hallflame\\reminders.json. A reminder only ever shows a card; a task it carries runs when you press
"Do it", like something you typed. Nothing shows during full-screen apps, presentations or Do Not Disturb: it waits.
"""

from __future__ import annotations

import asyncio
import calendar
import json
import logging
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from hallflame import logsafe
from hallflame.agent.memory import PRIVATE_TASK, is_secret

log = logging.getLogger(__name__)

REPEATS = ("daily", "weekdays", "weekly", "monthly")
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
TICK = 1.0
LATE = 90.0          # this long after its time it's called late ("was due at 17:00")
NUDGES_A_DAY = 3
NUDGE_WEEKS = 3      # the same thing on the same weekday in this many weeks is a habit
NUDGE_WINDOW = 45    # minutes around its usual time
MAX_REMINDERS = 200


@dataclass
class Reminder:
    text: str
    at: float = 0.0            # when it fires next (0: only when `app` opens)
    repeat: str = ""
    app: str = ""              # "excel": when this app opens
    task: str = ""             # what "Do it" does
    urgent: bool = False       # said aloud whatever the talk setting is
    warn: list[int] = field(default_factory=list)  # also this many minutes ahead (deadlines)
    warned: float = 0.0        # warnings up to this moment were given
    day: int = 0               # the day of the month a monthly one belongs to (31 → 30 in April, 31 again in May)
    shown: float = 0.0         # fired and not answered yet
    snoozed: float = 0.0       # shows again at this time (the schedule itself stays as it is)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:6])

    def describe(self) -> str:
        when = (f"when {self.app} opens" if self.app else clock(self.at)) + (f", {self.repeat}" if self.repeat else "")
        extra = f", snoozed until {clock(self.snoozed)}" if self.snoozed else ""
        return f"{self.text} ({when}{extra})"


def clock(at: float) -> str:
    t, now = datetime.fromtimestamp(at), datetime.now()
    days = (t.date() - now.date()).days
    day = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(days) or t.strftime("%a %d %b")
    return f"{day} {t:%H:%M}"


def when(day: str, hhmm: str, in_minutes: float, repeat: str, now: datetime | None = None) -> float:
    """The moment that is meant. The model passes what was said; the date is worked out here, not by the model."""
    now = now or datetime.now()
    if in_minutes:
        if not 0 < in_minutes <= 60 * 24 * 366:
            raise ValueError("in_minutes must be between 1 minute and a year")
        return (now + timedelta(minutes=in_minutes)).timestamp()
    m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", (hhmm or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError("what time? Ask the user, then pass time as 24-hour HH:MM")
    day = (day or "").strip().lower()
    base = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    if day in DAYS:
        base += timedelta(days=(DAYS.index(day) - now.weekday()) % 7)
        if base <= now:
            base += timedelta(days=7)
    elif day == "tomorrow":
        base += timedelta(days=1)
    elif day in ("", "today"):
        if base <= now:
            if day == "today" and not repeat:
                raise ValueError(f"{base:%H:%M} today is over (it's {now:%H:%M}). Ask if they mean tomorrow")
            base += timedelta(days=1)
        if repeat == "weekdays":
            while base.weekday() > 4:
                base += timedelta(days=1)
    else:
        try:
            base = base.replace(**dict(zip(("year", "month", "day"), map(int, day.split("-")), strict=True)))
        except (ValueError, TypeError):
            raise ValueError("day must be today, tomorrow, a weekday or YYYY-MM-DD") from None
        if base <= now:
            raise ValueError(f"{base:%d %b %Y %H:%M} is in the past (it's {now:%d %b %Y %H:%M} now)")
    return base.timestamp()


def following(at: float, repeat: str, day: int, now: float) -> float:
    """The next time after `now` (missed ones are skipped, not shown one by one)."""
    t = datetime.fromtimestamp(at)
    while t.timestamp() <= now:
        if repeat == "monthly":
            y, m = (t.year + t.month // 12, t.month % 12 + 1)
            t = t.replace(year=y, month=m, day=min(day or t.day, calendar.monthrange(y, m)[1]))
        else:
            t += timedelta(days=7 if repeat == "weekly" else 1)
            while repeat == "weekdays" and t.weekday() > 4:
                t += timedelta(days=1)
    return t.timestamp()


class Reminders:
    def __init__(self, path: Path, memory=None):
        self.path = Path(path)
        self.memory = memory
        self.nudges = False                      # suggestions from habits (right-click menu)
        self._lock = threading.RLock()           # asyncio thread and the GUI (card buttons, Memory… window)
        self._items: list[Reminder] = []
        self._quiet_nudges: dict[str, float] = {}  # habit → not before this moment (inf: never again)
        self._nudged: list[float] = []
        self._load()

    # ------------------------------------------------------------------ file

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            log.warning("reminders can't be read (%s); starting with none, the old file is kept", type(exc).__name__)
            try:
                self.path.replace(self.path.with_suffix(".damaged"))
            except OSError:
                pass
            return
        for d in data.get("reminders", []) if isinstance(data, dict) else []:
            try:
                r = Reminder(**{k: v for k, v in d.items() if k in Reminder.__dataclass_fields__})
                r.at, r.snoozed, r.text = float(r.at), float(r.snoozed), str(r.text)
                self._items.append(r)
            except (TypeError, ValueError, AttributeError):
                continue
        if isinstance(data, dict):
            self._quiet_nudges = {str(k): float("inf") for k in data.get("no_suggestions", [])}
            self._nudged = [float(t) for t in data.get("suggested", []) if isinstance(t, (int, float))]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        never = [k for k, v in self._quiet_nudges.items() if v == float("inf")]
        tmp.write_text(json.dumps({"reminders": [asdict(r) for r in self._items], "no_suggestions": never,
                                   "suggested": self._nudged[-NUDGES_A_DAY:]}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    # ------------------------------------------------------------------ manage

    def all(self) -> list[Reminder]:
        with self._lock:
            return sorted(self._items, key=lambda r: r.snoozed or r.at or float("inf"))

    def get(self, rid: str) -> Reminder | None:
        return next((r for r in self._items if r.id == rid.strip().strip("[]")), None)

    def add(self, text: str, *, day: str = "", at: str = "", in_minutes: float = 0, repeat: str = "", app: str = "",
            task: str = "", urgent: bool = False, warn: list[int] | None = None) -> Reminder:
        """Raises ValueError with what to ask or tell the user."""
        text, task, app = (" ".join(str(x or "").split()) for x in (text, task, app))
        if not text:
            raise ValueError("remind them of what? Ask the user")
        if is_secret(text) or is_secret(task):
            raise ValueError("not saved: passwords, PINs and codes are never kept in a reminder. Tell the user")
        if repeat and repeat not in REPEATS:
            raise ValueError(f"repeat can be {', '.join(REPEATS)}")
        if app and not (at or in_minutes):
            r = Reminder(text[:300], app=app[:60], task=task[:400], repeat="every time" if repeat else "", urgent=urgent)
        else:
            moment = when(day, at, in_minutes, repeat)
            r = Reminder(text[:300], moment, repeat, "", task[:400], urgent,
                         sorted({int(m) for m in warn or [] if 0 < int(m) <= 60 * 24 * 31}, reverse=True),
                         warned=time.time(), day=datetime.fromtimestamp(moment).day)
        with self._lock:
            if len(self._items) >= MAX_REMINDERS:
                raise ValueError("there are too many reminders already; ask which ones can go")
            self._items.append(r)
            try:
                self._save()
            except OSError:
                self._items.remove(r)
                raise
        return r

    def cancel(self, ids: list[str]) -> list[Reminder]:
        ids = {str(i).strip().strip("[]") for i in ids}
        with self._lock:
            gone = [r for r in self._items if r.id in ids]
            if gone:
                self._items = [r for r in self._items if r.id not in ids]
                self._save()
        return gone

    def last_shown(self) -> Reminder | None:
        with self._lock:
            return max((r for r in self._items if r.shown), key=lambda r: r.shown, default=None)

    def snooze(self, rid: str, minutes: float) -> Reminder | None:
        with self._lock:
            r = self.get(rid) if rid else self.last_shown()
            if r is None:
                return None
            r.snoozed, r.shown = time.time() + min(max(minutes, 1), 60 * 24 * 31) * 60, 0.0
            self._save()
            return r

    def dismiss(self, rid: str) -> Reminder | None:
        """Answered: a one-time reminder is gone, a repeating one waits for its next time."""
        with self._lock:
            r = self.get(rid) if rid else self.last_shown()
            if r is None:
                return None
            r.shown = 0.0
            if not r.repeat and (r.app or r.at <= time.time()) and not r.snoozed:
                self._items.remove(r)
            self._save()
            return r

    # ------------------------------------------------------------------ firing

    def due(self, now: float, opened: set[str]) -> list[tuple[Reminder, str]]:
        """What to show now, with a remark ("was due 17:00", "in 1 hour"). Marks it as shown."""
        out = []
        with self._lock:
            for r in self._items:
                note = None
                if r.snoozed:
                    if r.snoozed <= now:
                        note, r.snoozed = "", 0.0
                elif r.app:
                    if any(_is_app(r.app, name) for name in opened):
                        note = ""
                elif r.at <= now and not (r.shown and not r.repeat):
                    note = f"was due {clock(r.at)}" if now - r.at > LATE else ""
                if r.at and not r.app and note is None and r.at > now:
                    ahead = [m for m in r.warn if r.warned < r.at - m * 60 <= now]
                    if ahead:
                        r.warned = now
                        note = f"due {clock(r.at)}"
                        out.append((r, note))  # only a heads-up: it isn't answered by being seen
                        continue
                if note is None:
                    continue
                r.shown = now
                if r.repeat and r.at and r.at <= now:
                    r.at, r.warned = following(r.at, r.repeat, r.day, now), now
                out.append((r, note))
            if out:
                try:
                    self._save()
                except OSError as exc:
                    log.warning("reminders not saved: %s", type(exc).__name__)
        return out

    def missed(self, now: float) -> None:
        """At start: one that was on screen and never answered shows again."""
        with self._lock:
            for r in self._items:
                if r.shown and not r.snoozed:
                    r.shown = 0.0
                    if r.app or r.repeat:
                        r.snoozed = now

    # ------------------------------------------------------------------ suggestions

    def suggestion(self, now: datetime) -> str:
        """Something you usually do around now and haven't done today, or ""."""
        if not self.nudges or self.memory is None:
            return ""
        with self._lock:
            self._nudged = [t for t in self._nudged if datetime.fromtimestamp(t).date() == now.date()]
            if len(self._nudged) >= NUDGES_A_DAY:
                return ""
            done: dict[str, list[datetime]] = {}
            try:
                history = self.memory.entries("task")
            except OSError:
                return ""
            for e in history:
                if e.get("outcome") == "done" and e["text"] != PRIVATE_TASK:
                    done.setdefault(e["text"].lower(), []).append(datetime.fromtimestamp(e["at"]))
            minute = now.hour * 60 + now.minute
            for text, times in done.items():
                if self._quiet_nudges.get(text, 0) > now.timestamp() or any(t.date() == now.date() for t in times):
                    continue
                same = {t.date() for t in times if t.weekday() == now.weekday() and t.date() > (now - timedelta(days=60)).date()
                        and abs(t.hour * 60 + t.minute - minute) <= NUDGE_WINDOW}
                if len(same) >= NUDGE_WEEKS:
                    self._nudged.append(now.timestamp())
                    self._quiet_nudges[text] = now.timestamp() + 20 * 3600
                    try:
                        self._save()
                    except OSError:
                        pass
                    return next(e["text"] for e in history if e["text"].lower() == text)
        return ""

    def never_suggest(self, text: str) -> None:
        with self._lock:
            self._quiet_nudges[text.lower()] = float("inf")
            self._save()


def _is_app(wanted: str, process: str) -> bool:
    wanted, process = wanted.lower().removesuffix(".exe"), process.lower().removesuffix(".exe")
    words = {"word": "winword", "powerpoint": "powerpnt", "edge": "msedge", "vs code": "code", "file explorer": "explorer",
             "outlook": "outlook|olk", "calculator": "calculatorapp"}
    short = re.sub(r"^(microsoft|google|ms)\s+", "", wanted)
    names = {wanted, short, *words.get(short, "").split("|")} - {""}
    return process in names or any(process == n.replace(" ", "") for n in names)


# ---------------------------------------------------------------- is this a good moment?


def quiet() -> bool:
    """A full-screen app, a game, a presentation, Do Not Disturb, or a locked screen: hold everything back."""
    import ctypes

    try:
        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value in (1, 2, 3, 4, 6):
            return True  # not present, busy (full screen), Direct3D full screen, presentation, quiet time
    except (OSError, AttributeError):
        pass
    return _do_not_disturb()


def _do_not_disturb() -> bool:
    """Windows has no public call for this; the state below is what the notification centre itself publishes."""
    import ctypes

    try:
        name = (ctypes.c_ulong * 2)(0xA3BF1C75, 0x0D83063E)  # WNF_SHEL_QUIETHOURS_ACTIVE_PROFILE_CHANGED
        stamp, value, size = ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(4)
        status = ctypes.windll.ntdll.NtQueryWnfStateData(ctypes.byref(name), None, None, ctypes.byref(stamp),
                                                        ctypes.byref(value), ctypes.byref(size))
        return status == 0 and size.value == 4 and value.value in (1, 2)  # priority only, alarms only
    except (OSError, AttributeError):
        return False


def running_apps() -> dict[int, str]:
    """Open windows → their program (only names, compared here and never stored)."""
    from hallflame.executor import win32

    return {h: win32.process_name(h) for h, _t in win32.list_windows()}


class Scheduler:
    """Looks once a second on the asyncio loop. `show(reminder, note)`, `suggest(text)` and `say(text)` do the rest."""

    def __init__(self, store: Reminders, show, suggest=lambda _t: None, say=None, is_quiet=quiet, apps=running_apps):
        self.store, self.show, self.suggest, self.say = store, show, suggest, say
        self.is_quiet, self.apps = is_quiet, apps
        self._seen: dict[int, str] | None = None
        self._opened: set[str] = set()  # opened while it was quiet: still counts afterwards
        self._next_suggestion = 0.0

    async def run(self) -> None:
        self.store.missed(time.time())
        await asyncio.sleep(3)  # (let the pill appear first)
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - one bad reminder must not end all of them
                log.exception("reminders: a check failed")
            await asyncio.sleep(TICK)

    async def tick(self) -> None:
        now = time.time()
        if any(r.app for r in self.store.all()):
            apps = await asyncio.to_thread(self.apps)
            if self._seen is not None:
                before = {_n for _n in self._seen.values()}
                self._opened |= {n for h, n in apps.items() if h not in self._seen and n and n not in before}
            self._seen = apps
        else:
            self._seen, self._opened = None, set()
        waiting = self._opened or any((r.snoozed or r.at or now + 1) <= now or r.warn for r in self.store.all())
        nudge_time = self.store.nudges and now >= self._next_suggestion
        if not waiting and not nudge_time or self.is_quiet():
            return
        opened, self._opened = self._opened, set()
        for r, note in self.store.due(now, opened):
            log.info("reminder shown: %s", logsafe.text(r.text))
            self.show(r, note)
            if self.say is not None:
                await self.say(r, note)
        if nudge_time:
            self._next_suggestion = now + 60
            if (text := self.store.suggestion(datetime.now())):
                self.suggest(text)
