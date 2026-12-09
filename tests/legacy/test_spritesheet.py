
import json
import os
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QPainter, QColor

from characters.pack import CharacterPack


app = QApplication.instance() or QApplication([])


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}")


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)

    # One sheet contains two idle frames and two run frames.
    sheet = QImage(80, 20, QImage.Format.Format_ARGB32)
    sheet.fill(QColor(0, 0, 0, 0))

    painter = QPainter(sheet)
    colors = ["red", "green", "blue", "yellow"]

    for index, color in enumerate(colors):
        x = index * 20
        painter.fillRect(x + 2, 2, 12, 14, QColor(color))

    painter.end()

    sheet_path = root / "combined.png"
    check(sheet.save(str(sheet_path)), "Synthetic spritesheet created")

    manifest = {
        "name": "Spritesheet Test",
        "animations": {
            "idle": {
                "sheet": "combined.png",
                "frames": [
                    [0, 0, 20, 20],
                    [20, 0, 20, 20]
                ],
                "fps": 8,
                "loop": True
            },
            "run": {
                "sheet": "combined.png",
                "frames": [
                    [40, 0, 20, 20],
                    [60, 0, 20, 20]
                ],
                "fps": 12,
                "loop": True
            }
        }
    }

    manifest_path = root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    pack = CharacterPack(root)

    check(
        pack.animation_info() == {"idle": 2, "run": 2},
        "Both animations detect two frames from the same sheet"
    )

    check(
        pack.loaded_animation_names() == [],
        "Frames are not loaded before an animation is requested"
    )

    idle = pack.get_clip("idle")

    check(len(idle.frames) == 2, "Idle animation loads two frames")
    check(
        pack.loaded_animation_names() == ["idle"],
        "Loading idle does not load run"
    )

    run = pack.get_clip("run")

    check(len(run.frames) == 2, "Run animation loads two frames")
    check(
        set(pack.loaded_animation_names()) == {"idle", "run"},
        "Both animations load independently"
    )

    all_frames = list(idle.frames) + list(run.frames)

    check(
        all(frame.width() == pack.width for frame in all_frames)
        and all(frame.height() == pack.height for frame in all_frames),
        "Every frame uses the shared canvas dimensions"
    )


    # Test a regular 2-column x 2-row spritesheet grid.
    grid_root = root / "grid_test"
    grid_root.mkdir()

    grid_sheet = QImage(40, 40, QImage.Format.Format_ARGB32)
    grid_sheet.fill(QColor(0, 0, 0, 0))

    painter = QPainter(grid_sheet)
    for index, color in enumerate(["red", "green", "blue", "yellow"]):
        x = (index % 2) * 20
        y = (index // 2) * 20
        painter.fillRect(x + 2, y + 2, 12, 14, QColor(color))
    painter.end()

    grid_sheet.save(str(grid_root / "grid.png"))

    grid_manifest = {
        "name": "Grid Test",
        "animations": {
            "idle": {
                "sheet": "grid.png",
                "frame_width": 20,
                "frame_height": 20,
                "columns": 2,
                "rows": 2,
                "fps": 8,
                "loop": True
            }
        }
    }

    (grid_root / "manifest.json").write_text(
        json.dumps(grid_manifest), encoding="utf-8"
    )

    grid_pack = CharacterPack(grid_root)

    check(
        grid_pack.animation_info() == {"idle": 4},
        "Grid format detects four frames in a 2x2 sheet"
    )

    grid_clip = grid_pack.get_clip("idle")

    check(
        len(grid_clip.frames) == 4,
        "All four grid frames load successfully"
    )

print("\nALL SPRITESHEET CHECKS PASSED")
