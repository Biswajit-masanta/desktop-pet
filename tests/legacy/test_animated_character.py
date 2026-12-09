"""Tests for the new animation layer.

  python3 test_animated_character.py --no-window   # automatic checks only
  python3 test_animated_character.py               # checks + visual viewer
"""

import logging
import os
import sys
import tempfile
import time
from pathlib import Path

# Must happen BEFORE QApplication is created (same idea as main.py)
HEADLESS = "--no-window" in sys.argv
if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen" if HEADLESS else "xcb")

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from characters.animated_character import AnimatedCharacter

logging.basicConfig(level=logging.WARNING)

FAILURES = []


def check(label, condition):
    print(f"  [{'PASS' if condition else 'FAIL'}] {label}")
    if not condition:
        FAILURES.append(label)


def run_frames(character, count, ms=16):
    for _ in range(count):
        character.update(ms)


# ---------------------------------------------------------------------------
# Checks on the real Tiny Cat pack
# ---------------------------------------------------------------------------

def check_real_pack():
    print("\n== Tiny Cat pack ==")
    started = time.perf_counter()
    c = AnimatedCharacter()
    load_ms = (time.perf_counter() - started) * 1000
    pack = c.pack

    print(f"  startup (scan + idle load): {load_ms:.0f} ms")
    print(f"  animations: {pack.animation_info()}")
    print(f"  scale: {pack.scale:.3f}   window size: {c.width} x {c.height}")
    print(f"  crop rect (source pixels): {pack.crop_rect}")
    for name, rect in pack.bounds_by_animation.items():
        print(f"    visible bounds of '{name}': "
              f"x={rect.x()} y={rect.y()} w={rect.width()} h={rect.height()}")

    # Lazy loading
    check("only 'idle' is loaded at start",
          pack.loaded_animation_names() == ["idle"])
    c.set_state("wandering")
    check("'run' loaded on demand",
          sorted(pack.loaded_animation_names()) == ["idle", "run"])
    check("hurt / dead / jump_up not loaded",
          not any(n in pack.loaded_animation_names()
                  for n in ("hurt", "dead", "jump_up")))
    check("wandering uses run", c.current_animation == "run")

    # No reset when the same state is requested again
    c.set_state("idle")
    run_frames(c, 30)                      # ~480 ms at 8 fps -> frame 3
    index = c.animator.frame_index
    check("idle advanced past frame 0", index > 0)
    c.set_state("idle")
    check("repeating set_state does not reset the animation",
          c.animator.frame_index == index)

    # Dragging: first idle frame, held
    c.set_state("dragging")
    check("dragging uses idle", c.current_animation == "idle")
    check("dragging is still, on frame 0",
          c.animator.still and c.animator.frame_index == 0)
    run_frames(c, 60)
    check("dragging stays on frame 0", c.animator.frame_index == 0)

    # Falling: one-shot, holds the last frame
    c.set_state("falling")
    check("falling uses fall", c.current_animation == "fall")
    run_frames(c, 200)
    last = len(c.animator.clip.frames) - 1
    check("fall holds its last frame",
          c.animator.finished and c.animator.frame_index == last)
    check("no repaint requested while holding", c.update(16) is False)

    # Landing
    c.set_state("idle")
    check("landing returns to a playing idle",
          c.current_animation == "idle" and not c.animator.still)

    # Explicit one-shot and fallbacks
    check("play() of unknown animation returns False",
          c.play("does_not_exist") is False)
    check("play('dead') works", c.play("dead") is True)
    run_frames(c, 300)
    last = len(c.animator.clip.frames) - 1
    check("dead holds its last frame",
          c.animator.finished and c.animator.frame_index == last)
    c.set_state("sleeping")                 # a state nobody defined
    check("unknown state falls back to idle", c.current_animation == "idle")

    # Stable canvas: every loaded frame is exactly the window size
    sizes_ok = all(
        f.width() == c.width and f.height() == c.height
        for clip in pack.loaded_clips() for f in clip.frames
    )
    check("every loaded frame equals the window size", sizes_ok)

    mb = pack.loaded_bytes() / 1_000_000
    print(f"\n  loaded now: {pack.loaded_animation_names()}")
    print(f"  estimated pixel memory of loaded frames: {mb:.2f} MB "
          "(estimate, not a process measurement)")


# ---------------------------------------------------------------------------
# Checks on a tiny made-up pack: missing animations + anchor stability
# ---------------------------------------------------------------------------

def make_png(path, rects):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = QImage(100, 80, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    for x, y, w, h in rects:
        painter.fillRect(x, y, w, h, QColor(255, 0, 0))
    painter.end()
    image.save(str(path))


def check_synthetic_pack():
    print("\n== Synthetic pack (no fall, no grabbed, different bounds) ==")
    manifest = (
        '{"name": "Synthetic", "max_size": 100, "animations": {'
        '"idle": {"folder": "idle", "fps": 4},'
        '"run":  {"folder": "run",  "fps": 8}}}'
    )
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "manifest.json").write_text(manifest, encoding="utf-8")
        make_png(root / "idle" / "f_01.png", [(10, 10, 30, 30)])
        make_png(root / "idle" / "f_02.png", [(12, 10, 30, 30)])
        make_png(root / "run" / "f_01.png", [(50, 40, 40, 30)])
        make_png(root / "run" / "f_02.png", [(50, 40, 40, 30)])

        c = AnimatedCharacter(root)

        # Union of (10..41 x 10..39) and (50..89 x 40..69) = 80 x 60
        check("canvas is the union of ALL animations (80 x 60)",
              (c.width, c.height) == (80, 60))

        c.set_state("falling")
        check("missing 'fall' falls back to idle", c.current_animation == "idle")
        c.set_state("dragging")
        check("missing 'grabbed' falls back to still idle",
              c.current_animation == "idle" and c.animator.still)
        c.set_state("wandering")
        check("wandering uses run", c.current_animation == "run")

        # Anchor: idle square starts at canvas (0,0); run square at (40,30)
        c.set_state("idle")
        idle_img = c.animator.current_frame().toImage()
        check("idle sprite sits at canvas (0, 0)",
              idle_img.pixelColor(0, 0).alpha() == 255)
        c.set_state("wandering")
        run_img = c.animator.current_frame().toImage()
        check("run sprite sits at canvas (40, 30)",
              run_img.pixelColor(40, 30).alpha() == 255
              and run_img.pixelColor(0, 0).alpha() == 0)


# ---------------------------------------------------------------------------
# Visual viewer: cycles through the pet's states
# ---------------------------------------------------------------------------

SEQUENCE = [
    ("idle", "standing"),
    ("wandering", "walking along the edge"),
    ("dragging", "being dragged"),
    ("falling", "thrown / falling"),
    ("idle", "landed"),
]
TICKS_PER_STATE = int(3000 / 16)     # about 3 seconds each
PAD = 30


class Viewer(QWidget):
    def __init__(self):
        super().__init__()
        self.character = AnimatedCharacter()
        self.setWindowTitle("AnimatedCharacter viewer")
        self.setFixedSize(self.character.width + 2 * PAD,
                          self.character.height + 2 * PAD + 40)

        self.step = 0
        self.ticks = 0
        self.character.set_state(SEQUENCE[0][0])

        # One timer, like the real app (no per-animation timers)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)

    def tick(self):
        self.ticks += 1
        if self.ticks >= TICKS_PER_STATE:
            self.ticks = 0
            self.step = (self.step + 1) % len(SEQUENCE)
            self.character.set_state(SEQUENCE[self.step][0])
        if self.character.update():
            self.update()

    def paintEvent(self, event):
        c = self.character
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(235, 235, 235))

        # Dashed outline = the fixed canvas. It must never change.
        painter.setPen(QPen(QColor(130, 130, 130), 1, Qt.PenStyle.DashLine))
        painter.drawRect(PAD - 1, PAD - 1, c.width + 1, c.height + 1)

        painter.translate(PAD, PAD)
        c.draw(painter)
        painter.resetTransform()

        state, note = SEQUENCE[self.step]
        painter.setPen(QColor(40, 40, 40))
        painter.drawText(
            10, c.height + 2 * PAD + 10,
            f"state: {state} ({note})  ->  animation: {c.current_animation}",
        )
        painter.end()


def main():
    app = QApplication([sys.argv[0]])    # needed before any QPixmap exists

    check_real_pack()
    check_synthetic_pack()

    print("\n" + ("ALL CHECKS PASSED" if not FAILURES
                  else f"{len(FAILURES)} CHECK(S) FAILED"))

    if HEADLESS:
        return 1 if FAILURES else 0

    viewer = Viewer()
    viewer.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
