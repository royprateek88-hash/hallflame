"""Right-click → Memory…: everything hallflame remembers, with a way to delete it."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

from hallflame.agent.memory import Memory, describe
from hallflame.overlay.setup import STYLE, app_icon

SECTIONS = (("Preferences", "preference"), ("Facts", "fact"), ("What it did for you", "task"))


class MemoryWindow(QDialog):
    def __init__(self, memory: Memory, reminders=None):
        super().__init__(None, Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.memory = memory
        self.reminders = reminders
        self.setWindowTitle("hallflame — Memory")
        self.setWindowIcon(app_icon())
        self.resize(560, 480)
        self.setStyleSheet(STYLE + " QListWidget { background: #ffffff; color: #18181b; border: 1px solid #e4e4e7;"
                           " border-radius: 8px; padding: 6px; font: 13px 'Segoe UI'; outline: none; }"
                           " QListWidget::item { padding: 5px 6px; border-radius: 6px; }"
                           " QListWidget::item:selected { background: #ffedd5; color: #18181b; }"
                           " QListWidget::item:disabled { color: #71717a; font-weight: 600; }")
        self.list = QListWidget(wordWrap=True)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.note = QLabel("", objectName="small", wordWrap=True)
        self.delete = QPushButton("Delete selected", objectName="go")
        self.wipe = QPushButton("")
        close = QPushButton("Close")
        self.delete.clicked.connect(self._delete)
        self.wipe.clicked.connect(self._wipe)
        close.clicked.connect(self.close)
        self.list.itemSelectionChanged.connect(self._selected)
        for b in (self.delete, self.wipe, close):
            b.setAutoDefault(False)
        row = QHBoxLayout()
        row.addWidget(self.wipe)
        row.addStretch(1)
        row.addWidget(close)
        row.addWidget(self.delete)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        root.addWidget(self.list)
        root.addWidget(self.note)
        root.addLayout(row)

    def open(self) -> None:
        self.refresh()
        self.show()
        self.raise_()
        self.activateWindow()

    def refresh(self, note: str = "Kept only on this PC. Passwords and the details of tasks that needed your OK are not saved.") -> None:
        self._sure = False
        self.wipe.setText("Delete everything…")
        self.list.clear()
        if self.reminders is not None and (due := self.reminders.all()):
            QListWidgetItem("Reminders", self.list).setFlags(Qt.NoItemFlags)
            for r in due:
                QListWidgetItem(r.describe(), self.list).setData(Qt.UserRole, r.id)
        try:
            for title, kind in SECTIONS:
                entries = self.memory.entries(kind)[::-1]
                if not entries:
                    continue
                head = QListWidgetItem(title, self.list)
                head.setFlags(Qt.NoItemFlags)
                for e in entries:
                    QListWidgetItem(describe(e), self.list).setData(Qt.UserRole, e["id"])
        except OSError as exc:
            note = f"The memory files can't be read: {exc}"
        if not self.list.count():
            QListWidgetItem("Nothing yet. Say \"remember that…\"", self.list).setFlags(Qt.NoItemFlags)
        self.wipe.setEnabled(self.list.count() > 1)
        self.note.setText(note)
        self._selected()

    def _selected(self) -> None:
        self.delete.setEnabled(bool(self.list.selectedItems()))

    def _delete(self) -> None:
        ids = [i.data(Qt.UserRole) for i in self.list.selectedItems()]
        self._change(lambda: (self.memory.forget(ids), self.reminders and self.reminders.cancel(ids)))

    def _wipe(self) -> None:
        if not self._sure:  # a second click, not a pop-up
            self._sure = True
            self.wipe.setText("Click again to delete everything")
            return
        self._change(lambda: (self.memory.forget_everything(),
                              self.reminders and self.reminders.cancel([r.id for r in self.reminders.all()])))

    def _change(self, action) -> None:
        try:
            action()
        except OSError as exc:
            self.refresh(f"Couldn't delete: {exc}")
        else:
            self.refresh("Deleted. The conversation going on now may still know it until hallflame reconnects.")
