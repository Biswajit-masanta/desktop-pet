"""Let the person say what each imported animation shows.

An image can't tell us whether a row of frames is "idle" or "walk", or which
way it faces, so Character Studio asks. The dialog only needs preview
frames, so it works for a fresh import and for fixing an existing character:

    previews = preview_frames(result)                      # fresh import
    previews = preview_frames_from_pack(pack_dir)          # existing pack

    answer = AnimationMappingDialog.ask(
        previews,
        mapping=result.suggested_mapping,      # or read_character_mapping()
        parent=self,
    )
    if answer is not None:
        mapping, facing = answer
        apply_mapping(result, mapping, facing)   # or update_character_mapping

Each animation gets one role; a role can be used once. Memory use is tiny:
a few small thumbnails and one shared timer that only runs while the dialog
is visible.
"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from characters.pack import DEFAULT_FPS
from characters.sprite_import import ROLE_LABELS, ROLES

_UNUSED = "— not used —"
_FACING_ITEMS = (
    ("Unknown", None),
    ("Faces left", "left"),
    ("Faces right", "right"),
)
THUMB = 80


class _Row:
    """Widgets and playback state for one animation."""

    def __init__(self, name, frames):
        self.name = name
        self.pixmaps = [QPixmap.fromImage(f) for f in frames]
        self.index = 0

        self.preview = QLabel()
        self.preview.setFixedSize(THUMB, THUMB)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.title = QLabel(f"{name}\n{len(frames)} frames")
        self.role = QComboBox()
        self.role.addItem(_UNUSED, None)
        for role in ROLES:
            self.role.addItem(ROLE_LABELS[role], role)

        self.facing = QComboBox()
        for label, value in _FACING_ITEMS:
            self.facing.addItem(label, value)

        self.still = QCheckBox("Still pose")
        self.still.setToolTip("Show only the first frame, not animated.")

        self.show_frame()

    def show_frame(self):
        if not self.pixmaps:
            return
        pm = self.pixmaps[self.index % len(self.pixmaps)]
        self.preview.setPixmap(pm.scaled(
            THUMB, THUMB,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))

    def advance(self):
        if len(self.pixmaps) > 1:
            self.index = (self.index + 1) % len(self.pixmaps)
            self.show_frame()


class AnimationMappingDialog(QDialog):
    def __init__(self, previews, mapping=None, facing=None, parent=None,
                 title="What does each animation show?"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 520)

        self._rows = [_Row(n, f) for n, f in previews.items()]

        intro = QLabel(
            "An image can't tell us what an animation shows or which way it "
            "faces. Watch each preview and choose. Pick at least an Idle "
            "animation; leave the rest as “not used” if the sheet doesn't "
            "have them. Each choice can be used once."
        )
        intro.setWordWrap(True)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        for col, text in enumerate(("Preview", "Animation", "Shows",
                                    "Looks toward", "")):
            header = QLabel(f"<b>{text}</b>")
            grid.addWidget(header, 0, col)
        for r, row in enumerate(self._rows, start=1):
            grid.addWidget(row.preview, r, 0)
            grid.addWidget(row.title, r, 1)
            grid.addWidget(row.role, r, 2)
            grid.addWidget(row.facing, r, 3)
            grid.addWidget(row.still, r, 4)
            row.role.currentIndexChanged.connect(self._validate)
            row.still.toggled.connect(self._validate)
        grid.setRowStretch(len(self._rows) + 1, 1)

        body = QWidget()
        body.setLayout(grid)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)

        self._error = QLabel()
        self._error.setWordWrap(True)
        self._error.setStyleSheet("color: #b00020;")

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(scroll, 1)
        layout.addWidget(self._error)
        layout.addWidget(self._buttons)

        self._timer = QTimer(self)
        self._timer.setInterval(int(1000 / DEFAULT_FPS))
        self._timer.timeout.connect(self._tick)

        self._prefill(mapping or {}, facing or {})
        self._validate()

    # ---------- public ----------

    def mapping(self):
        """role -> animation name (or "name:still")."""
        out = {}
        for row in self._rows:
            role = row.role.currentData()
            if role:
                out[role] = f"{row.name}:still" if row.still.isChecked() else row.name
        return out

    def facing(self):
        """animation name -> "left" | "right" for the ones that were set."""
        return {
            row.name: row.facing.currentData()
            for row in self._rows
            if row.facing.currentData()
        }

    @classmethod
    def ask(cls, previews, mapping=None, facing=None, parent=None):
        """Show the dialog. Returns (mapping, facing) or None if cancelled."""
        dialog = cls(previews, mapping, facing, parent)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.mapping(), dialog.facing()

    # ---------- internals ----------

    def _prefill(self, mapping, facing):
        by_name = {row.name: row for row in self._rows}
        for role, ref in mapping.items():
            name, _, flag = str(ref).partition(":")
            row = by_name.get(name)
            index = self.role_index(role)
            if row is not None and index >= 0 and row.role.currentIndex() == 0:
                row.role.setCurrentIndex(index)
                row.still.setChecked(flag == "still")
        for name, value in facing.items():
            row = by_name.get(name)
            if row is not None:
                i = row.facing.findData(value)
                if i >= 0:
                    row.facing.setCurrentIndex(i)

    def role_index(self, role):
        return self._rows[0].role.findData(role) if self._rows else -1

    def _problem(self):
        roles = [row.role.currentData() for row in self._rows]
        chosen = [r for r in roles if r]
        if "idle" not in chosen:
            return "Choose which animation is the Idle (standing) pose."
        for role in set(chosen):
            if chosen.count(role) > 1:
                return f"“{ROLE_LABELS[role]}” is chosen more than once."
        return ""

    def _validate(self, *_):
        problem = self._problem()
        self._error.setText(problem)
        self._buttons.button(
            QDialogButtonBox.StandardButton.Ok
        ).setEnabled(not problem)

    def _tick(self):
        for row in self._rows:
            row.advance()

    def showEvent(self, event):
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)
