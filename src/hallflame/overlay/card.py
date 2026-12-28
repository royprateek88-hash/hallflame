"""Small cards under the pill: a reminder (Do it / Snooze / Dismiss), a suggestion, or an answer with its sources.

Like the pill, a card never takes the keyboard from your app and is left out of screenshots and recordings.
"""

from __future__ import annotations

import webbrowser
from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

WIDTH = 340
GAP = 8
ANSWER_SECONDS = 45

Buttons = list[tuple[str, Callable[[], None], bool]]  # (label, action, is it the main one)


class Card(QWidget):
    closed = Signal(str)

    def __init__(self, key: str, title: str, text: str, buttons: Buttons, links: list[tuple[str, str]] = (), seconds: int = 0):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.key = key
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(WIDTH)
        self.setStyleSheet("QLabel { color: #18181b; font: 13px 'Segoe UI Variable Text', 'Segoe UI'; background: transparent; }"
                           " QLabel#title { color: #c2410c; font-weight: 600; font-size: 12px; }"
                           " QPushButton { border: none; border-radius: 13px; padding: 0 12px; min-height: 26px; color: #18181b;"
                           " background: #e4e4e7; font: 600 12px 'Segoe UI'; } QPushButton:hover { background: #d4d4d8; }"
                           " QPushButton#main { background: #ea580c; color: white; } QPushButton#main:hover { background: #c2410c; }"
                           " QPushButton#link { background: transparent; color: #c2410c; padding: 0; min-height: 20px; text-align: left; }")
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(6)
        for t, name in ((title, "title"), (text, "text")):
            label = QLabel(t, objectName=name, wordWrap=True)
            label.setTextFormat(Qt.PlainText)  # what a page or a model wrote is never treated as HTML
            root.addWidget(label)
        for name, url in links[:4]:
            b = QPushButton(f"{name} ↗", objectName="link", cursor=Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, u=url: webbrowser.open(u))
            root.addWidget(b)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addStretch(1)
        for label, action, main in buttons:
            b = QPushButton(label, objectName="main" if main else "", cursor=Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, a=action: self._press(a))
            row.addWidget(b)
        root.addSpacing(4)
        root.addLayout(row)
        self._seconds = seconds
        self._timer = QTimer(self, singleShot=True, timeout=self.finish)
        if seconds:
            self._timer.start(seconds * 1000)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self, duration=220, easingCurve=QEasingCurve.OutCubic,
                                        startValue=0.0, endValue=1.0)

    def _press(self, action) -> None:
        self.finish()
        action()

    def finish(self) -> None:
        self.close()
        self.closed.emit(self.key)

    def enterEvent(self, _e) -> None:  # noqa: N802 - being read: don't take it away
        self._timer.stop()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        if self._seconds:
            self._timer.start(self._seconds * 1000)

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if QGuiApplication.platformName() == "windows":
            from hallflame.overlay.glass import exclude_from_capture, set_no_activate

            set_no_activate(int(self.winId()), True)
            exclude_from_capture(int(self.winId()))
        self._fade.start()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(255, 252, 248, 246))
        p.setPen(QPen(QColor(234, 88, 12, 70), 1))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)


class Cards(QWidget):
    """Keeps them stacked under the pill, newest at the bottom. Signals make it safe to call from any thread."""

    reminder = Signal(object, str)
    suggestion = Signal(str)
    answer = Signal(object)
    drop = Signal(str)

    def __init__(self, pill: QWidget, on_do: Callable[[str], None], reminders=None):
        super().__init__(None)
        self.pill, self.on_do, self.reminders = pill, on_do, reminders
        self.cards: list[Card] = []
        self.reminder.connect(self._reminder)
        self.suggestion.connect(self._suggestion)
        self.answer.connect(self._answer)
        self.drop.connect(self._drop)
        self._follow = QTimer(self, interval=250, timeout=self._place)

    def _store(self, action, *args) -> None:
        try:
            action(*args)
        except OSError:
            pass  # (disk trouble: the card is gone, the reminder comes back at the next start)

    def _reminder(self, r, note: str) -> None:
        heads_up = note.startswith("due ")
        done = lambda: self._store(self.reminders.dismiss, r.id)  # noqa: E731 - (of a heads-up: only the card goes)

        def do_it() -> None:
            done()
            self.on_do(r.task)

        buttons: Buttons = [] if heads_up else [("Snooze 10 min", lambda: self._store(self.reminders.snooze, r.id, 10), False)]
        buttons += [("Dismiss", done, False), ("Do it", do_it, True)] if r.task else [("OK", done, True)]
        self._add(Card(r.id, "Reminder" + (f" · {note}" if note else ""), r.text, buttons))

    def _suggestion(self, text: str) -> None:
        self._add(Card("suggestion", "You usually do this around now", text, [
            ("Stop suggesting this", lambda: self._store(self.reminders.never_suggest, text), False),
            ("Not now", lambda: None, False), ("Do it", lambda: self.on_do(text), True)], seconds=120))

    def _answer(self, a) -> None:
        names = dict((url, name) for name, url in a.sources)
        when = f"{datetime.fromtimestamp(a.at):%d %b %Y, %H:%M}"
        text = a.text + (f"\n{a.note}" if a.note else "")
        copied = f"{text}\n(As of {when}. {', '.join(url for _n, url in a.sources)})"
        self._add(Card("answer", f"Found on the web · {when}", text, [
            ("Copy", lambda: QApplication.clipboard().setText(copied), False), ("Close", lambda: None, True)],
            [(n, u) for u, n in names.items()], ANSWER_SECONDS))

    def _add(self, card: Card) -> None:
        self._drop(card.key)
        self.cards.append(card)
        card.closed.connect(self._drop)
        card.adjustSize()
        card.setFixedHeight(card.layout().totalHeightForWidth(WIDTH))  # (adjustSize alone cuts wrapped text)
        self._place()
        card.show()
        self._follow.start()

    def _drop(self, key: str) -> None:
        for c in [c for c in self.cards if c.key == key]:
            self.cards.remove(c)
            c.close()
            c.deleteLater()
        self._place()
        if not self.cards:
            self._follow.stop()

    def _place(self) -> None:
        g = self.pill.frameGeometry()
        screen = (self.pill.screen() or QApplication.primaryScreen()).availableGeometry()
        x = min(max(g.center().x() - WIDTH // 2, screen.left() + GAP), screen.right() - WIDTH - GAP)
        total = sum(c.height() + GAP for c in self.cards)
        below = g.bottom() + GAP + total <= screen.bottom()
        y = g.bottom() + GAP if below else max(screen.top() + GAP, g.top() - total)
        for c in self.cards:
            c.move(x, y)
            y += c.height() + GAP
