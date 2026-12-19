"""First-run window: ask for the Gemini API key (the only thing hallflame can't work without)."""

from __future__ import annotations

import sys
import webbrowser
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout)

KEY_URL = "https://aistudio.google.com/apikey"


def asset(name: str) -> Path:
    """Path to a bundled asset, in development and inside the built .exe."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
    return base / "assets" / name


def app_icon() -> QIcon:
    path = asset("hallflame.ico")
    return QIcon(str(path)) if path.exists() else QIcon()


class KeyDialog(QDialog):
    def __init__(self, problem: str = ""):
        super().__init__(None, Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.setWindowTitle("hallflame — setup")
        self.setWindowIcon(app_icon())
        self.setFixedWidth(440)
        self.setStyleSheet("QDialog { background: #fafafa; } QLabel { color: #27272a; font: 13px 'Segoe UI'; }"
                           " QLineEdit { background: #ffffff; color: #18181b; border: 1px solid #d4d4d8;"
                           " border-radius: 8px; padding: 8px; font: 13px 'Segoe UI'; }"
                           " QLineEdit:focus { border-color: #ff7a1a; }"
                           " QPushButton { border: none; border-radius: 8px; padding: 8px 14px;"
                           " font: 600 12px 'Segoe UI'; color: #18181b; background: #e4e4e7; }"
                           " QPushButton#go { background: #ea580c; color: white; } QPushButton:disabled { background: #f4f4f5;"
                           " color: #a1a1aa; }")
        title = QLabel("<b style='font-size:16px'>Welcome to hallflame</b>")
        info = QLabel("hallflame needs a free Google Gemini API key to listen and act.<br>"
                      "It's stored only on this PC, in %APPDATA%\\hallflame.")
        info.setWordWrap(True)
        if problem:
            title.setText(f"<b style='font-size:16px'>{problem}</b>")
            info.setText("Paste a working Gemini API key. It replaces the old one, then hallflame restarts.")
        self.key = QLineEdit(placeholderText="Paste your Gemini API key (AIza…)")
        self.key.setEchoMode(QLineEdit.Password)
        get = QPushButton("Get a free key")
        get.clicked.connect(lambda: webbrowser.open(KEY_URL))
        self.go = QPushButton("Start hallflame", objectName="go")
        self.go.setEnabled(False)
        self.go.clicked.connect(self.accept)
        self.key.textChanged.connect(lambda t: self.go.setEnabled(len(t.strip()) > 20))
        self.key.returnPressed.connect(lambda: self.go.isEnabled() and self.accept())

        buttons = QHBoxLayout()
        buttons.addWidget(get)
        buttons.addStretch(1)
        buttons.addWidget(self.go)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)
        for w in (title, info, self.key):
            root.addWidget(w)
        root.addLayout(buttons)

    def value(self) -> str:
        return self.key.text().strip()


def ask_for_key(problem: str = "") -> str | None:
    dlg = KeyDialog(problem)
    return dlg.value() if dlg.exec() == QDialog.Accepted else None
