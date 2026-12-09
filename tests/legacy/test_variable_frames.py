"""Variable-sized frame tests for characters/pack.py (synthetic PNGs)."""
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter

from characters.pack import CharacterPack

app = QGuiApplication.instance() or QGuiApplication(sys.argv)
RED = QColor(255, 0, 0, 255)


def make_png(path, w, h, art=None, padding_ok=True):
    """Transparent w*h image with an opaque red rect art=(x,y,w,h)."""
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(0)
    if art:
        p = QPainter(img)
        p.fillRect(*art, RED)
        p.end()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    assert img.save(str(path))
    return img


def write_manifest(root, animations, **extra):
    data = {"name": "t", "animations": animations, **extra}
    (Path(root) / "manifest.json").write_text(json.dumps(data))


def opaque_box(pixmap):
    """Visible bounds (x, y, w, h) of a rendered frame."""
    img = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    xs, ys = [], []
    for y in range(img.height()):
        for x in range(img.width()):
            if QColor.fromRgba(img.pixel(x, y)).alpha() > 8:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1


def test_same_size_legacy():
    with tempfile.TemporaryDirectory() as d:
        # 100x100 source, art union = x 10..49, y 20..79 -> 40x60
        make_png(f"{d}/a/1.png", 100, 100, (10, 20, 30, 40))
        make_png(f"{d}/a/2.png", 100, 100, (20, 40, 30, 40))
        write_manifest(d, {"a": {"folder": "a"}}, max_size=80)
        pack = CharacterPack(d)
        assert not pack._variable
        assert pack.scale == 0.8
        assert (pack.crop_rect.x(), pack.crop_rect.y(),
                pack.crop_rect.width(), pack.crop_rect.height()) == (10, 20, 40, 60)
        assert (pack.width, pack.height) == (32, 48)
        clip = pack.get_clip("a")
        assert all(f.width() == 32 and f.height() == 48 for f in clip.frames)


def test_folder_bottom_center_alignment_and_no_clipping():
    with tempfile.TemporaryDirectory() as d:
        # Different sizes and very different padding; art is bottom-aligned
        # by anchor: art bottom-center must coincide in output.
        make_png(f"{d}/a/1.png", 64, 64, (10, 30, 20, 20))     # 20x20, bottom y=50
        make_png(f"{d}/a/2.png", 128, 96, (50, 10, 40, 80))    # 40x80, bottom y=90
        make_png(f"{d}/a/3.png", 32, 200, (0, 150, 31, 10))    # 31x10, odd width
        write_manifest(d, {"a": {"folder": "a"}}, max_size=1000)
        pack = CharacterPack(d)
        assert pack._variable
        clip = pack.get_clip("a")
        sizes = {(f.width(), f.height()) for f in clip.frames}
        assert sizes == {(pack.width, pack.height)}, sizes

        boxes = [opaque_box(f) for f in clip.frames]
        assert all(b is not None for b in boxes)
        # Bottom edges coincide at the canvas bottom.
        assert all(b[1] + b[3] == pack.height for b in boxes), boxes
        # Anchor (bottom-center) x coincides across frames.
        src_widths = [20, 40, 31]
        anchors = {
            b[0] + round((w // 2) * pack.scale)
            for b, w in zip(boxes, src_widths)
        }
        assert anchors == {pack._anchor_px}, (anchors, boxes)
        # Nothing clipped: art keeps its scaled size (scale is shared).
        expected = [(20, 20), (40, 80), (31, 10)]
        for (_, _, w, h), (ew, eh) in zip(boxes, expected):
            assert abs(w - ew * pack.scale) <= 1.5, (w, ew, pack.scale)
            assert abs(h - eh * pack.scale) <= 1.5, (h, eh, pack.scale)
        # Proportions not stretched per-frame.
        w2, h2 = boxes[1][2], boxes[1][3]
        assert abs(w2 / h2 - 0.5) < 0.05


def test_max_size_respected_and_transparent_frame():
    with tempfile.TemporaryDirectory() as d:
        make_png(f"{d}/a/1.png", 300, 300, (0, 0, 300, 300))
        make_png(f"{d}/a/2.png", 100, 50, None)  # fully transparent
        write_manifest(d, {"a": {"folder": "a"}}, max_size=100)
        pack = CharacterPack(d)
        assert pack._variable
        assert pack.width <= 100 and pack.height <= 100
        clip = pack.get_clip("a")
        assert len(clip.frames) == 2
        assert opaque_box(clip.frames[1]) is None
        assert (clip.frames[1].width(), clip.frames[1].height()) == (pack.width, pack.height)


def test_all_transparent_variable_pack():
    with tempfile.TemporaryDirectory() as d:
        make_png(f"{d}/a/1.png", 40, 30, None)
        make_png(f"{d}/a/2.png", 20, 60, None)
        write_manifest(d, {"a": {"folder": "a"}}, max_size=50)
        pack = CharacterPack(d)
        clip = pack.get_clip("a")
        assert len(clip.frames) == 2 and pack.width >= 1 and pack.height >= 1


def test_sheet_grid_and_shared_sheet_and_rects():
    with tempfile.TemporaryDirectory() as d:
        # Sheet 128x64: left 64x64 cell has 20x20 art, right cell 64x64 has 30x40.
        sheet = QImage(128, 64, QImage.Format.Format_ARGB32)
        sheet.fill(0)
        p = QPainter(sheet)
        p.fillRect(10, 40, 20, 20, RED)      # cell 0: bottom y=60
        p.fillRect(64 + 5, 20, 30, 40, RED)  # cell 1
        p.end()
        (Path(d) / "sheets").mkdir()
        sheet.save(f"{d}/sheets/s.png")
        # Folder anim with a different frame size forces the variable path.
        make_png(f"{d}/f/1.png", 50, 90, (5, 10, 40, 80))
        write_manifest(d, {
            "grid": {"sheet": "sheets/s.png", "frame_width": 64,
                     "frame_height": 64, "columns": 2, "rows": 1},
            "rects": {"sheet": "sheets/s.png",
                      "frames": [[0, 0, 64, 64], [64, 0, 64, 64], [0, 0, 64, 30]]},
            "f": {"folder": "f"},
        }, max_size=1000)
        pack = CharacterPack(d)
        assert pack._variable
        assert pack.animation_info() == {"grid": 2, "rects": 3, "f": 1}
        # Bounds of extracted frames are in cell coordinates.
        b0 = pack._specs["grid"].bounds[0]
        assert (b0.x(), b0.y(), b0.width(), b0.height()) == (10, 40, 20, 20)
        # The [0,0,64,30] rect only sees empty top rows of cell 0 -> transparent.
        assert pack._specs["rects"].bounds[2] is None
        for name in ("grid", "rects", "f"):
            clip = pack.get_clip(name)
            for f in clip.frames:
                assert (f.width(), f.height()) == (pack.width, pack.height)
        grid = pack.get_clip("grid")
        for f in grid.frames:
            b = opaque_box(f)
            assert b[1] + b[3] == pack.height
            assert b[0] + b[2] // 2 == pack._anchor_px


def test_lazy_loading_preserved():
    with tempfile.TemporaryDirectory() as d:
        make_png(f"{d}/a/1.png", 64, 64, (10, 10, 10, 10))
        make_png(f"{d}/b/1.png", 32, 48, (4, 4, 10, 10))
        write_manifest(d, {"a": {"folder": "a"}, "b": {"folder": "b"}})
        pack = CharacterPack(d)
        assert pack.loaded_animation_names() == []
        pack.get_clip("a")
        assert pack.loaded_animation_names() == ["a"]


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("PASS", t.__name__)
    print(f"{len(tests)} tests passed")
