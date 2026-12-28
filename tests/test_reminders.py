"""Reminders: right moment, nothing lost over a restart, quiet when it should be, suggestions only if wanted."""

import asyncio
import json
import time
from datetime import datetime, timedelta

import pytest

from hallflame.agent.memory import Memory
from hallflame.agent.reminders import Reminders, Scheduler, _is_app, following, when

WED = datetime(2026, 12, 30, 15, 0)  # a Wednesday


@pytest.mark.parametrize("day, hhmm, repeat, expected", [
    ("", "17:00", "", "2026-12-30 17:00"), ("today", "17:00", "", "2026-12-30 17:00"), ("", "09:00", "", "2026-12-31 09:00"),
    ("tomorrow", "9:05", "", "2026-12-31 09:05"), ("wednesday", "14:00", "", "2027-01-06 14:00"), ("wednesday", "16:00", "", "2026-12-30 16:00"),
    ("monday", "09:00", "weekly", "2027-01-04 09:00"), ("2027-02-28", "10:00", "", "2027-02-28 10:00"), ("today", "09:00", "daily", "2026-12-31 09:00")])
def test_the_date_is_worked_out_here(day, hhmm, repeat, expected):
    assert datetime.fromtimestamp(when(day, hhmm, 0, repeat, WED)).strftime("%Y-%m-%d %H:%M") == expected


@pytest.mark.parametrize("day, hhmm, minutes", [("", "", 0), ("", "25:00", 0), ("today", "09:00", 0), ("someday", "09:00", 0),
                                               ("2020-01-01", "09:00", 0), ("2026-02-31", "09:00", 0), ("", "", -5)])
def test_unclear_times_are_asked_about(day, hhmm, minutes):
    with pytest.raises(ValueError):
        when(day, hhmm, minutes, "", WED)


def test_repeats():
    at = lambda *a: datetime(*a).timestamp()  # noqa: E731
    assert following(at(2027, 1, 1, 9), "weekdays", 1, at(2027, 1, 1, 10)) == at(2027, 1, 4, 9), "Friday → Monday"
    assert following(at(2027, 1, 31, 9), "monthly", 31, at(2027, 1, 31, 10)) == at(2027, 2, 28, 9)
    assert following(at(2027, 2, 28, 9), "monthly", 31, at(2027, 2, 28, 10)) == at(2027, 3, 31, 9), "back to the 31st"
    assert following(at(2026, 12, 1, 9), "daily", 1, at(2026, 12, 30, 15)) == at(2026, 12, 31, 9), "missed ones are skipped"


def test_fires_after_a_restart_and_only_once(tmp_path):
    p = tmp_path / "r.json"
    r = Reminders(p).add("call the bank", in_minutes=1)
    s = Reminders(p)
    assert s.due(r.at - 1, set()) == []
    (hit, note), = s.due(r.at + 1, set())
    assert hit.text == "call the bank" and note == "" and s.due(r.at + 2, set()) == []
    again = Reminders(p)  # closed without an answer
    again.missed(r.at + 600)
    (_hit, note), = again.due(r.at + 600, set())
    assert note.startswith("was due")
    again._items[0].at = time.time() - 1
    again.dismiss(r.id)
    assert Reminders(p).all() == []


def test_snooze_dismiss_and_repeat(tmp_path):
    s = Reminders(tmp_path / "r.json")
    r = s.add("stretch", day="tomorrow", at="09:00", repeat="daily")
    first = r.at
    assert s.snooze("", 10) is None, "nothing is showing"
    s.due(first, set())
    assert r.at == first + 86400 and s.snooze("", 10) is r and r.snoozed > time.time() + 590
    r.snoozed = first + 60
    assert len(s.due(first + 61, set())) == 1 and s.dismiss("") is r and s.all() == [r], "a repeating one stays"
    assert s.cancel([f"[{r.id}]"]) == [r] and s.all() == []


def test_deadline_warnings(tmp_path):
    s = Reminders(tmp_path / "r.json")
    r = s.add("report is due", in_minutes=60 * 48, warn=[60, 1440])
    seen = [(m, n[:4]) for m in (47 * 60, 1440, 1439, 60, 59, 0) for _r, n in s.due(r.at - m * 60, set())]
    assert seen == [(1440, "due "), (60, "due "), (0, "")]


def test_app_reminders(tmp_path):
    s = Reminders(tmp_path / "r.json")
    s.add("update the totals", app="Excel")
    assert _is_app("Microsoft Word", "WINWORD.EXE") and _is_app("VS Code", "Code.exe") and not _is_app("excel", "excelsior.exe")
    windows, shown, busy = {1: "excel.exe"}, [], [False]
    sch = Scheduler(s, lambda r, n: shown.append(r.text), is_quiet=lambda: busy[0], apps=lambda: dict(windows))

    async def go():
        await sch.tick()  # already open when it started watching
        windows[2] = "excel.exe"  # a second window isn't opening the app
        await sch.tick()
        assert shown == []
        windows.clear()
        await sch.tick()
        windows[3], busy[0] = "excel.exe", True
        await sch.tick()
        assert shown == [], "a full-screen app is in front"
        busy[0] = False
        await sch.tick()
        await sch.tick()
    asyncio.run(go())
    assert shown == ["update the totals"]


def test_waits_for_a_quiet_time_to_end(tmp_path):
    s, shown, busy = Reminders(tmp_path / "r.json"), [], [True]
    r = s.add("x", in_minutes=1)
    r.at = time.time() - 200
    sch = Scheduler(s, lambda r, n: shown.append(n), is_quiet=lambda: busy[0])
    asyncio.run(sch.tick())
    assert not shown
    busy[0] = False
    asyncio.run(sch.tick())
    assert len(shown) == 1 and shown[0].startswith("was due")


def test_secrets_and_damage(tmp_path):
    p = tmp_path / "r.json"
    with pytest.raises(ValueError):
        Reminders(p).add("the pin is 4821", in_minutes=5)
    assert not p.exists()
    p.write_text("{broken", encoding="utf-8")
    s = Reminders(p)
    s.add("ok", in_minutes=5)
    assert (tmp_path / "r.damaged").exists() and len(Reminders(p).all()) == 1
    d = json.loads(p.read_text(encoding="utf-8"))
    d["reminders"] += [{"text": "no", "at": "x"}, 5, {"text": "new field", "at": 5, "future": 1}]
    p.write_text(json.dumps(d), encoding="utf-8")
    assert [r.text for r in Reminders(p).all()] == ["new field", "ok"]


def test_suggestions_are_off_rare_and_can_be_silenced(tmp_path):
    m = Memory(tmp_path)
    now = datetime.now().replace(hour=15, minute=0)
    for text in ("open the timesheet", "a", "b", "c", "d"):
        for week in (1, 2, 3):
            m._add("task", {"text": text, "outcome": "done", "at": (now - timedelta(days=7 * week, minutes=10)).timestamp()})
    s = Reminders(tmp_path / "r.json", m)
    assert s.suggestion(now) == "", "off unless you turn it on"
    s.nudges = True
    s.never_suggest("a")
    got = [s.suggestion(now) for _ in range(5)]
    assert got == ["open the timesheet", "b", "c", "", ""], "three a day"
    assert Reminders(tmp_path / "r.json", m)._quiet_nudges == {"a": float("inf")}
    s._nudged, s._quiet_nudges = [], {}
    assert s.suggestion(now + timedelta(hours=3)) == "" and s.suggestion(now + timedelta(days=1)) == ""


def test_by_voice(tmp_path):
    from hallflame.agent.workflows import Store  # noqa: F401
    from test_memory import assistant, call

    a = assistant(tmp_path)
    assert call(a, "list_reminders").startswith("error")
    a.reminders, gone = Reminders(tmp_path / "r.json"), []
    a.on_reminder_answered = gone.append
    assert "what time" in call(a, "set_reminder", text="call mum")
    out = call(a, "set_reminder", text="call mum", in_minutes=30)
    assert out.startswith("set [") and "call mum" in call(a, "list_reminders")
    assert call(a, "answer_reminder", action="snooze").startswith("no reminder is showing")
    r = a.reminders.all()[0]
    a.reminders.due(r.at, set())
    assert "snoozed until" in call(a, "answer_reminder", action="snooze", minutes=60) and gone == [r.id]
    assert call(a, "cancel_reminder", ids=[r.id]).startswith("deleted: call mum") and not a.reminders.all()


def test_cards(tmp_path):
    from PySide6.QtWidgets import QApplication, QPushButton, QWidget

    from hallflame.agent.research import Answer
    from hallflame.overlay.card import Cards

    app = QApplication.instance() or QApplication([])
    pill, did, s = QWidget(), [], Reminders(tmp_path / "r.json")
    pill.setGeometry(300, 10, 80, 30)
    cards = Cards(pill, did.append, s)

    def press(card, label):
        next(b for b in card.findChildren(QPushButton) if b.text() == label).click()

    r = s.add("order", in_minutes=1, task="open the order page")
    s.due(r.at, set())
    cards.reminder.emit(r, "")
    card, = cards.cards
    assert card.y() > pill.geometry().bottom() and card.isVisible()
    press(card, "Snooze 10 min")
    assert r.snoozed and not cards.cards and not did
    r.snoozed, r.at = 0.0, time.time() - 5
    cards.reminder.emit(r, "")
    press(cards.cards[0], "Do it")
    assert did == ["open the order page"] and s.all() == []
    cards.answer.emit(Answer("q", "<b>93.52</b>", [("kitco.com", "https://kitco.com")], time.time(), "Only one source was checked."))
    cards.suggestion.emit("open the timesheet")
    assert len(cards.cards) == 2 and cards.cards[1].y() > cards.cards[0].y()
    press(cards.cards[1], "Stop suggesting this")
    assert "open the timesheet" in s._quiet_nudges
    cards.drop.emit("answer")
    assert not cards.cards and app is not None
