"""Always-on-top status pill: live step, mic toggle, text box, approve/deny, stop."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget

STYLE = """
QWidget#pill { background: rgba(20,20,24,230); border-radius: 18px; }
QLabel { color: #f4f4f5; font: 13px 'Segoe UI'; padding: 0 6px; }
QLineEdit { background: #2a2a30; color: #f4f4f5; border: none; border-radius: 10px; padding: 4px 8px; }
QPushButton { background: #3f3f46; color: #fff; border: none; border-radius: 10px; padding: 4px 10px; }
QPushButton#stop { background: #dc2626; }
QPushButton#approve { background: #16a34a; }
"""


class Overlay(QWidget):
    status_changed = Signal(str)
    approval_requested = Signal(str)

    def __init__(self, on_text: Callable[[str], None], on_stop: Callable[[], None],
                 on_resume: Callable[[], None], on_mute: Callable[[bool], None]):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("pill")
        self.setStyleSheet(STYLE)
        self._on_decision: Callable[[bool], None] | None = None

        self.label = QLabel("🔥 Listening…")
        self.input = QLineEdit(placeholderText="Or type a command")
        self.input.returnPressed.connect(lambda: (on_text(self.input.text()), self.input.clear()))
        self.mic = QPushButton("Mute", checkable=True)
        self.mic.toggled.connect(lambda m: (on_mute(m), self.mic.setText("Unmute" if m else "Mute")))
        self.resume = QPushButton("Resume")
        self.resume.clicked.connect(on_resume)
        self.approve = QPushButton("Approve", objectName="approve")
        self.deny = QPushButton("Deny")
        self.approve.clicked.connect(lambda: self._decide(True))
        self.deny.clicked.connect(lambda: self._decide(False))
        stop = QPushButton("Stop", objectName="stop")
        stop.clicked.connect(on_stop)

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        for w in (self.label, self.input, self.mic, self.resume, self.approve, self.deny, stop):
            row.addWidget(w)
        for w in (self.resume, self.approve, self.deny):
            w.hide()

        self.status_changed.connect(self._set_status)
        self.approval_requested.connect(self._show_approval)
        self.resize(640, 48)
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center().x() - 320, screen.top() + 16)

    def set_decision_handler(self, fn: Callable[[bool], None]) -> None:
        self._on_decision = fn

    def _set_status(self, text: str) -> None:
        self.label.setText(f"🔥 {text}")
        self.resume.setVisible(text.startswith("Paused"))

    def _show_approval(self, reason: str) -> None:
        self.label.setText(f"⚠ Allow: {reason}?")
        self.approve.show(); self.deny.show()

    def _decide(self, ok: bool) -> None:
        self.approve.hide(); self.deny.hide()
        if self._on_decision:
            self._on_decision(ok)
