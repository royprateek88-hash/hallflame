"""Setup window: API keys. A Gemini key runs the voice (Gemini Live); the task brain can be Gemini or any
other provider (Groq, NVIDIA, OpenRouter, OpenAI, Claude, Ollama or any OpenAI-compatible API)."""

from __future__ import annotations

import os
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout)

KEY_URL = "https://aistudio.google.com/apikey"


@dataclass(frozen=True)
class Provider:
    id: str            # value of HALLFLAME_PLANNER
    label: str
    key_env: str = ""  # "" = needs no key of its own
    model_env: str = ""
    default_model: str = ""
    key_url: str = ""
    key_hint: str = ""
    base_url: bool = False  # ask for an API address (any OpenAI-compatible server)


PROVIDERS: tuple[Provider, ...] = (
    Provider("auto", "Gemini (same key as the voice)"),
    Provider("groq", "Groq", "GROQ_API_KEY", "HALLFLAME_GROQ_MODEL", "qwen/qwen3.8-27b",
             "https://console.groq.com/keys", "gsk_…"),
    Provider("nvidia", "NVIDIA (build.nvidia.com)", "NVIDIA_API_KEY", "HALLFLAME_NVIDIA_MODEL",
             "nvidia/nemotron-3-ultra-550b-a55b", "https://build.nvidia.com/settings/api-keys", "nvapi-…"),
    Provider("openrouter", "OpenRouter", "OPENROUTER_API_KEY", "HALLFLAME_OPENROUTER_MODEL",
             "google/gemma-4-31b-it:free", "https://openrouter.ai/settings/keys", "sk-or-…"),
    Provider("openai", "OpenAI", "OPENAI_API_KEY", "HALLFLAME_OPENAI_MODEL", "gpt-5.5",
             "https://platform.openai.com/api-keys", "sk-…"),
    Provider("claude", "Anthropic Claude", "ANTHROPIC_API_KEY", "HALLFLAME_CLAUDE_MODEL", "claude-opus-5-5",
             "https://console.anthropic.com/settings/keys", "sk-ant-…"),
    Provider("ollama", "Ollama (local, no key)", "", "HALLFLAME_OPENAI_MODEL", "qwen3-vl"),
    Provider("custom", "Other OpenAI-compatible API", "OPENAI_API_KEY", "HALLFLAME_OPENAI_MODEL", "",
             "", "API key", base_url=True),
)


def provider(pid: str) -> Provider:
    return next((p for p in PROVIDERS if p.id == pid), PROVIDERS[0])


def current_provider() -> str:
    """The task brain chosen in settings (an OpenAI planner with its own address shows as 'custom')."""
    pid = os.getenv("HALLFLAME_PLANNER", "auto").strip().lower() or "auto"
    if pid == "openai" and os.getenv("HALLFLAME_OPENAI_BASE_URL", "").strip():
        return "custom"
    return pid if any(p.id == pid for p in PROVIDERS) else "auto"


def settings_for(pid: str, key: str = "", model: str = "", base_url: str = "") -> dict[str, str]:
    """The .env lines to write for a task-brain choice. A blank key / model keeps what's saved."""
    p = provider(pid)
    out = {"HALLFLAME_PLANNER": "openai" if pid == "custom" else pid}
    if p.key_env and key.strip():
        out[p.key_env] = key.strip()
    if p.model_env and model.strip():
        out[p.model_env] = model.strip()
    elif pid == "ollama" and current_provider() != "ollama":
        out[p.model_env] = p.default_model  # don't send an OpenAI model name to Ollama
    if pid == "custom":
        out["HALLFLAME_OPENAI_BASE_URL"] = base_url.strip()
    elif pid == "openai":
        out["HALLFLAME_OPENAI_BASE_URL"] = ""  # the real OpenAI API
    elif pid == "ollama":
        out["HALLFLAME_OPENAI_BASE_URL"] = base_url.strip() or "http://localhost:11434/v1"
    return out


def asset(name: str) -> Path:
    """Path to a bundled asset, in development and inside the built .exe."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
    return base / "assets" / name


def app_icon() -> QIcon:
    path = asset("hallflame.ico")
    return QIcon(str(path)) if path.exists() else QIcon()


STYLE = ("QDialog { background: #fafafa; } QLabel { color: #27272a; font: 13px 'Segoe UI'; }"
         " QLabel#small { color: #71717a; font: 12px 'Segoe UI'; }"
         " QLineEdit, QComboBox { background: #ffffff; color: #18181b; border: 1px solid #d4d4d8;"
         " border-radius: 8px; padding: 7px 8px; font: 13px 'Segoe UI'; }"
         " QLineEdit:focus, QComboBox:focus { border-color: #ff7a1a; }"
         " QComboBox::drop-down { border: none; width: 22px; }"
         " QComboBox QAbstractItemView { background: #ffffff; color: #18181b; selection-background-color: #ffedd5;"
         " selection-color: #18181b; border: 1px solid #e4e4e7; }"
         " QPushButton { border: none; border-radius: 8px; padding: 8px 14px;"
         " font: 600 12px 'Segoe UI'; color: #18181b; background: #e4e4e7; }"
         " QPushButton#link { background: transparent; color: #ea580c; padding: 4px 0; text-align: left; }"
         " QPushButton#go { background: #ea580c; color: white; } QPushButton:disabled { background: #f4f4f5;"
         " color: #a1a1aa; }")


class KeyDialog(QDialog):
    """Gemini key (voice) + the task brain: a provider, its key, and optionally a model / address."""

    def __init__(self, problem: str = "", first_run: bool = False):
        super().__init__(None, Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.setWindowTitle("hallflame — API keys")
        self.setWindowIcon(app_icon())
        self.setFixedWidth(460)
        self.setStyleSheet(STYLE)
        self.has_gemini = bool(os.getenv("GEMINI_API_KEY", "").strip()) and not problem
        if first_run:
            head, text = "Welcome to hallflame", ("hallflame listens with a free Google Gemini key. Keys are "
                                                  "stored only on this PC, in %APPDATA%\\hallflame.")
        else:
            head = problem or "API keys"
            text = ("Paste a working Gemini key. " if problem else "") + \
                "Leave a field empty to keep the saved key. hallflame restarts after saving."
        title = QLabel(f"<b style='font-size:16px'>{head}</b>")
        info = QLabel(text, wordWrap=True)

        voice_label = QLabel("<b>Voice</b> — Google Gemini key")
        self.key = QLineEdit(placeholderText="Saved — paste to replace" if self.has_gemini
                             else "Paste your Gemini API key (AIza…)")
        self.key.setEchoMode(QLineEdit.Password)
        get = QPushButton("Get a free Gemini key ↗", objectName="link")
        get.setCursor(Qt.PointingHandCursor)
        get.clicked.connect(lambda: webbrowser.open(KEY_URL))

        brain_label = QLabel("<b>Task brain</b> — the model that plans clicks and typing")
        self.combo = QComboBox()
        for p in PROVIDERS:
            self.combo.addItem(p.label, p.id)
        self.combo.setCurrentIndex(max(0, self.combo.findData(current_provider())))
        self.brain_key = QLineEdit()
        self.brain_key.setEchoMode(QLineEdit.Password)
        self.model = QLineEdit()
        self.base = QLineEdit(placeholderText="API address, e.g. https://api.example.com/v1")
        self.brain_get = QPushButton("", objectName="link")
        self.brain_get.setCursor(Qt.PointingHandCursor)
        self.brain_get.clicked.connect(lambda: webbrowser.open(self.provider.key_url))
        self.note = QLabel("", objectName="small", wordWrap=True)

        self.go = QPushButton("Start hallflame" if first_run else "Save and restart", objectName="go")
        self.go.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        # Enter means "go" and nothing else: QDialog clicks the default button only while it's enabled.
        # Without this, the first auto-default button (the "Get a key" link) caught Enter and opened a browser.
        self.go.setDefault(True)
        for b in (get, self.brain_get, cancel):
            b.setAutoDefault(False)
        for edit in (self.key, self.brain_key, self.model, self.base):
            edit.textChanged.connect(self._refresh)
        self.combo.currentIndexChanged.connect(self._refresh)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(self.go)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(8)
        root.addWidget(title)
        root.addWidget(info)
        root.addSpacing(6)
        for w in (voice_label, self.key, get):
            root.addWidget(w)
        root.addSpacing(6)
        for w in (brain_label, self.combo, self.brain_key, self.model, self.base, self.brain_get, self.note):
            root.addWidget(w)
        root.addSpacing(6)
        root.addLayout(buttons)
        self._refresh()

    @property
    def provider(self) -> Provider:
        return provider(self.combo.currentData())

    def _saved(self, env: str) -> bool:
        return bool(env and os.getenv(env, "").strip())

    def _refresh(self, *_: object) -> None:
        p = self.provider
        needs_key = bool(p.key_env)
        self.brain_key.setVisible(needs_key)
        self.brain_key.setPlaceholderText("Saved — paste to replace" if self._saved(p.key_env)
                                          else "API key" if p.base_url else f"Paste your {p.label} key ({p.key_hint})")
        self.model.setVisible(bool(p.model_env))
        current = os.getenv(p.model_env, "").strip() if p.model_env else ""
        self.model.setPlaceholderText(f"Model (optional) — {current or p.default_model}" if p.default_model or current
                                      else "Model name (required)")
        self.base.setVisible(p.base_url)
        if p.base_url and not self.base.text() and os.getenv("HALLFLAME_OPENAI_BASE_URL"):
            self.base.setText(os.getenv("HALLFLAME_OPENAI_BASE_URL", ""))
        self.brain_get.setVisible(bool(p.key_url))
        self.brain_get.setText(f"Get a {p.label} key ↗")
        self.note.setText({
            "auto": "Other keys you've saved (Groq, NVIDIA, OpenRouter) still step in when Gemini is busy.",
            "ollama": "Runs on your PC. Start Ollama and pull a vision model first (ollama pull qwen3-vl).",
            "nvidia": "Text-only models can't see screenshots; hallflame uses the window's element list instead.",
        }.get(p.id, "Gemini steps in if this provider fails or runs out of quota."))
        gemini_ok = self.has_gemini or len(self.key.text().strip()) > 20
        brain_ok = (not needs_key or self._saved(p.key_env) or len(self.brain_key.text().strip()) > 8)
        if p.base_url:
            brain_ok = brain_ok and self.base.text().strip().startswith("http") and \
                bool(self.model.text().strip() or os.getenv(p.model_env, "").strip())
        self.go.setEnabled(gemini_ok and brain_ok)
        self.adjustSize()

    def values(self) -> dict[str, str]:
        """Settings to save (only what changed or was typed)."""
        out = settings_for(self.provider.id, self.brain_key.text(), self.model.text(), self.base.text())
        if self.key.text().strip():
            out["GEMINI_API_KEY"] = self.key.text().strip()
        return out


def ask_for_keys(problem: str = "", first_run: bool = False) -> dict[str, str] | None:
    dlg = KeyDialog(problem, first_run)
    return dlg.values() if dlg.exec() == QDialog.Accepted else None
