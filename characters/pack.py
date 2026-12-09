"""Character pack supporting frame folders and sprite sheets.

Manifest formats:
  {"folder": "01_Idle"}
  {"sheet": "sheets/idle.png", "frame_width": 64,
   "frame_height": 64, "columns": 6, "rows": 1}
  {"sheet": "sheets/all.png",
   "frames": [[0, 0, 64, 64], [64, 0, 64, 64]]}

Optional keys (ignored by older packs, so existing manifests still load):
  "facing": "left" | "right"      on the pack and/or on one animation.
        Which way the artwork looks when drawn unmirrored. If absent the
        facing is unknown (None) and the desktop window keeps its own
        default.

Frames are cropped to a shared canvas. Animations load lazily.

If frames have different source dimensions, each frame's visible artwork
is aligned to a shared bottom-center anchor on a common canvas.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QPainter, QPixmap

log = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
DEFAULT_MAX_SIZE = 200
DEFAULT_ALPHA_THRESHOLD = 8
DEFAULT_FPS = 8.0
VALID_FACINGS = ("left", "right")


@dataclass
class Clip:
    """One animation ready for playback."""
    name: str
    frames: list
    fps: float
    loop: bool
    facing: str | None = None   # "left", "right" or None (unknown)


@dataclass
class _Spec:
    """Animation metadata; pixel frames are loaded on demand."""
    name: str
    fps: float
    loop: bool
    kind: str
    files: list
    folder: Path | None = None
    sheet_path: Path | None = None
    facing: str | None = None
    # Parallel to `files`: visible bounds (QRect in the frame's own
    # coordinates) or None for a fully transparent frame.
    bounds: list = field(default_factory=list)


def _natural_key(path):
    """Sort frame_2 before frame_10."""
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", path.name)
    ]


def _visible_bounds(image, threshold):
    """Return visible pixel bounds, or None for a transparent frame."""
    alpha = image.convertToFormat(QImage.Format.Format_Alpha8)
    width, height = alpha.width(), alpha.height()
    stride = alpha.bytesPerLine()
    data = bytes(alpha.constBits())
    table = bytes(1 if value > threshold else 0 for value in range(256))

    min_x, max_x = width, -1
    min_y, max_y = height, -1

    for y in range(height):
        row = data[y * stride:y * stride + width].translate(table)
        first = row.find(1)
        if first < 0:
            continue

        last = row.rfind(1)
        min_x = min(min_x, first)
        max_x = max(max_x, last)
        min_y = min(min_y, y)
        max_y = max(max_y, y)

    if max_x < 0:
        return None

    return QRect(min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)


def _anchor_extents(bounds):
    """Return (left, right, height) of visible art around its anchor.

    The anchor is the bottom-center of the visible bounds, using integer
    division so every frame rounds the same way.
    """
    anchor_x = bounds.x() + bounds.width() // 2
    left = anchor_x - bounds.x()
    right = bounds.x() + bounds.width() - anchor_x
    return left, right, bounds.height()


class CharacterPack:
    """One character's animations, with a shared canvas and scale."""

    def __init__(self, pack_dir):
        self.pack_dir = Path(pack_dir)
        self._clips = {}
        self.bounds_by_animation = {}

        try:
            self._read_manifest()
        except (TypeError, AttributeError, KeyError) as exc:
            # e.g. "fps": null or a manifest that is a JSON list
            raise ValueError(
                f"{self.pack_dir / MANIFEST_NAME} is malformed: {exc!r}"
            ) from exc
        self._scan_frames()
        self._compute_canvas()

    # ---------- Manifest ----------

    def _read_manifest(self):
        path = self.pack_dir / MANIFEST_NAME

        if not path.is_file():
            raise FileNotFoundError(
                f"Missing {MANIFEST_NAME} in {self.pack_dir}"
            )

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} is not valid JSON: {exc}") from exc

        if not isinstance(data, dict):
            raise ValueError(f"{path}: top level must be a JSON object")

        animations = data.get("animations")
        if not isinstance(animations, dict) or not animations:
            raise ValueError(
                f"{path}: 'animations' must be a non-empty object"
            )

        self.name = str(data.get("name", self.pack_dir.name))
        self.max_size = int(data.get("max_size", DEFAULT_MAX_SIZE))
        self.alpha_threshold = int(
            data.get("alpha_threshold", DEFAULT_ALPHA_THRESHOLD)
        )

        if self.max_size <= 0:
            raise ValueError(f"{path}: 'max_size' must be positive")

        self.states = data.get("states", {})
        if not isinstance(self.states, dict) or any(
            not isinstance(value, list)
            or any(not isinstance(item, str) for item in value)
            for value in self.states.values()
        ):
            raise ValueError(
                f"{path}: 'states' must map names to lists of animation names"
            )

        self.facing = self._read_facing(data.get("facing"), path, "pack")

        self._specs = {}

        for name, entry in animations.items():
            if not isinstance(entry, dict):
                raise ValueError(
                    f"{path}: animation '{name}' must be an object"
                )

            fps = float(entry.get("fps", DEFAULT_FPS))
            if fps <= 0:
                raise ValueError(
                    f"{path}: animation '{name}' fps must be positive"
                )

            loop = bool(entry.get("loop", True))
            facing = self._read_facing(entry.get("facing"), path, name)

            if "folder" in entry:
                spec = _Spec(
                    name=name,
                    fps=fps,
                    loop=loop,
                    kind="folder",
                    files=[],
                    folder=self.pack_dir / str(entry["folder"]),
                    facing=facing,
                )

            elif "sheet" in entry:
                sheet_path = self.pack_dir / str(entry["sheet"])

                if "frames" in entry:
                    rects = []
                    for rect in entry["frames"]:
                        if (
                            not isinstance(rect, list)
                            or len(rect) != 4
                            or any(
                                not isinstance(value, int)
                                or isinstance(value, bool)
                                for value in rect
                            )
                        ):
                            raise ValueError(
                                f"{path}: '{name}' frames must contain "
                                "[x, y, width, height] integer lists"
                            )

                        x, y, width, height = rect
                        if x < 0 or y < 0 or width <= 0 or height <= 0:
                            raise ValueError(
                                f"{path}: '{name}' has an invalid frame rectangle"
                            )

                        rects.append(QRect(x, y, width, height))

                    if not rects:
                        raise ValueError(
                            f"{path}: '{name}' must define at least one frame"
                        )

                else:
                    try:
                        fw = int(entry["frame_width"])
                        fh = int(entry["frame_height"])
                        columns = int(entry["columns"])
                        rows = int(entry.get("rows", 1))
                        count = int(entry.get("count", columns * rows))
                        margin_x = int(entry.get("margin_x", 0))
                        margin_y = int(entry.get("margin_y", 0))
                        spacing_x = int(entry.get("spacing_x", 0))
                        spacing_y = int(entry.get("spacing_y", 0))
                    except (KeyError, TypeError, ValueError) as exc:
                        raise ValueError(
                            f"{path}: '{name}' needs frame_width, "
                            "frame_height and columns, or explicit frames"
                        ) from exc

                    if min(fw, fh, columns, rows, count) <= 0:
                        raise ValueError(
                            f"{path}: '{name}' grid values must be positive"
                        )

                    if count > columns * rows:
                        raise ValueError(
                            f"{path}: '{name}' count exceeds grid capacity"
                        )

                    if min(margin_x, margin_y, spacing_x, spacing_y) < 0:
                        raise ValueError(
                            f"{path}: '{name}' margins and spacing cannot be negative"
                        )

                    rects = [
                        QRect(
                            margin_x + (i % columns) * (fw + spacing_x),
                            margin_y + (i // columns) * (fh + spacing_y),
                            fw,
                            fh,
                        )
                        for i in range(count)
                    ]

                spec = _Spec(
                    name=name,
                    fps=fps,
                    loop=loop,
                    kind="sheet",
                    files=[(sheet_path, rect) for rect in rects],
                    sheet_path=sheet_path,
                    facing=facing,
                )

            else:
                raise ValueError(
                    f"{path}: animation '{name}' needs 'folder' or 'sheet'"
                )

            self._specs[name] = spec

    @staticmethod
    def _read_facing(value, path, owner):
        if value is None:
            return None
        if value not in VALID_FACINGS:
            raise ValueError(
                f"{path}: '{owner}' facing must be \"left\" or \"right\""
            )
        return value

    # ---------- Scan frames and calculate bounds ----------

    def _scan_frames(self):
        """Inspect frames without keeping their pixel data in memory.

        Only sizes and visible bounds are retained, never pixels. Frames
        with different sizes are accepted; `_compute_canvas` decides how
        to lay them out.
        """
        self._union = None
        self._source_size = None   # size of the first frame (legacy path)
        self._max_source_w = 0
        self._max_source_h = 0
        self._variable = False

        for spec in self._specs.values():
            sheet = None

            if spec.kind == "folder":
                if not spec.folder.is_dir():
                    log.warning(
                        "Animation '%s': folder not found: %s",
                        spec.name, spec.folder,
                    )
                    continue

                sources = [
                    (path, None)
                    for path in sorted(
                        spec.folder.glob("*.png"),
                        key=_natural_key,
                    )
                ]
            else:
                if not spec.sheet_path.is_file():
                    log.warning(
                        "Animation '%s': sheet not found: %s",
                        spec.name, spec.sheet_path,
                    )
                    continue

                sheet = QImage(str(spec.sheet_path))
                if sheet.isNull():
                    log.warning(
                        "Animation '%s': unreadable sheet: %s",
                        spec.name, spec.sheet_path,
                    )
                    continue

                sources = []
                for source_path, rect in spec.files:
                    if (
                        rect.x() + rect.width() > sheet.width()
                        or rect.y() + rect.height() > sheet.height()
                    ):
                        log.warning(
                            "Animation '%s': frame %s exceeds sheet bounds",
                            spec.name, rect,
                        )
                        continue

                    sources.append((source_path, rect))

            valid_sources = []
            valid_bounds = []

            for source_path, rect in sources:
                if sheet is not None:
                    # Reuse the already-loaded sheet for this animation.
                    image = sheet.copy(rect)
                else:
                    image = QImage(str(source_path))
                    if image.isNull():
                        log.warning(
                            "Skipping unreadable image: %s", source_path
                        )
                        continue

                size = (image.width(), image.height())

                if self._source_size is None:
                    self._source_size = size
                elif size != self._source_size:
                    self._variable = True

                self._max_source_w = max(self._max_source_w, size[0])
                self._max_source_h = max(self._max_source_h, size[1])

                bounds = _visible_bounds(image, self.alpha_threshold)

                if bounds is not None:
                    previous = self.bounds_by_animation.get(spec.name)
                    self.bounds_by_animation[spec.name] = (
                        bounds if previous is None
                        else previous.united(bounds)
                    )

                    self._union = (
                        bounds if self._union is None
                        else self._union.united(bounds)
                    )

                valid_sources.append((source_path, rect))
                valid_bounds.append(bounds)

            spec.files = valid_sources
            spec.bounds = valid_bounds

        self._specs = {
            name: spec
            for name, spec in self._specs.items()
            if spec.files
        }

        if not self._specs or self._source_size is None:
            raise FileNotFoundError(
                f"No usable animation frames found in {self.pack_dir}"
            )

    def _compute_canvas(self):
        if self._variable:
            self._compute_variable_canvas()
            return

        # Legacy path: all frames share one size. Unchanged behavior.
        src_w, src_h = self._source_size

        if self._union is None:
            self._union = QRect(0, 0, src_w, src_h)

        self.scale = min(
            self.max_size / src_w,
            self.max_size / src_h,
        )

        self.crop_rect = self._union
        self.width = max(1, round(self.crop_rect.width() * self.scale))
        self.height = max(1, round(self.crop_rect.height() * self.scale))

    def _variable_geometry(self, bounds):
        """Scaled (left_px, right_px, height_px) of one frame's artwork."""
        left, right, height = _anchor_extents(bounds)
        left_px = round(left * self.scale)
        right_px = round(right * self.scale)
        if left_px + right_px < 1:
            right_px = 1
        return left_px, right_px, max(1, round(height * self.scale))

    def _compute_variable_canvas(self):
        """Common canvas for frames of different sizes.

        Every frame's visible artwork is placed by its bottom-center
        anchor. One scale is used for the whole pack, and each frame's
        scaled extents are integers computed the same way here and in
        `get_clip`, so the canvas always fits what is rendered.
        """
        all_bounds = [
            b
            for spec in self._specs.values()
            for b in spec.bounds
            if b is not None
        ]

        if not all_bounds:
            # Every frame is transparent: use the largest source frame.
            self.scale = min(
                self.max_size / self._max_source_w,
                self.max_size / self._max_source_h,
            )
            self.width = max(1, round(self._max_source_w * self.scale))
            self.height = max(1, round(self._max_source_h * self.scale))
            self._anchor_px = self.width // 2
            self.crop_rect = QRect(
                0, 0, self._max_source_w, self._max_source_h
            )
            return

        extents = [_anchor_extents(b) for b in all_bounds]
        max_left = max(e[0] for e in extents)
        max_right = max(e[1] for e in extents)
        max_height = max(e[2] for e in extents)
        union_w = max_left + max_right

        # Scale relative to the largest source frame (like the legacy
        # path), but never let the anchored artwork exceed max_size.
        ref_w = max(self._max_source_w, union_w)
        ref_h = max(self._max_source_h, max_height)
        self.scale = min(self.max_size / ref_w, self.max_size / ref_h)

        geometry = [self._variable_geometry(b) for b in all_bounds]
        self._anchor_px = max(g[0] for g in geometry)
        self.width = max(1, max(self._anchor_px + g[1] for g in geometry))
        self.height = max(1, max(g[2] for g in geometry))

        # Nominal source-space description of the shared canvas.
        self.crop_rect = QRect(0, 0, union_w, max_height)

    # ---------- Public queries ----------

    def animation_names(self):
        return list(self._specs)

    def has_animation(self, name):
        return name in self._specs

    def animation_info(self):
        return {
            name: len(spec.files)
            for name, spec in self._specs.items()
        }

    def loaded_animation_names(self):
        return list(self._clips)

    def loaded_clips(self):
        return list(self._clips.values())

    def loaded_bytes(self):
        """Estimate loaded frame pixel memory, not total process memory."""
        frames = sum(
            len(clip.frames) for clip in self._clips.values()
        )
        return frames * self.width * self.height * 4

    # ---------- Lazy loading ----------

    def _render_variable(self, image, bounds):
        """Place one frame's visible art on the shared canvas."""
        canvas = QImage(
            self.width, self.height,
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        canvas.fill(Qt.GlobalColor.transparent)

        if bounds is None:
            return canvas

        left_px, right_px, height_px = self._variable_geometry(bounds)
        art = image.copy(bounds).scaled(
            left_px + right_px,
            height_px,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

        painter = QPainter(canvas)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.drawImage(
            self._anchor_px - left_px,
            self.height - height_px,
            art,
        )
        painter.end()
        return canvas

    def get_clip(self, name):
        """Load an animation on first use; return None if unavailable."""
        clip = self._clips.get(name)
        if clip is not None:
            return clip

        spec = self._specs.get(name)
        if spec is None:
            return None

        frames = []

        for index, (source_path, rect) in enumerate(spec.files):
            image = QImage(str(source_path))
            if image.isNull():
                log.warning("Could not load frame: %s", source_path)
                continue

            if rect is not None:
                image = image.copy(rect)

            if self._variable:
                bounds = (
                    spec.bounds[index] if index < len(spec.bounds) else None
                )
                frames.append(QPixmap.fromImage(
                    self._render_variable(image, bounds)
                ))
                continue

            cropped = image.copy(self.crop_rect)
            scaled = cropped.scaled(
                self.width,
                self.height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

            frames.append(QPixmap.fromImage(scaled))

        if not frames:
            del self._specs[name]
            return None

        clip = Clip(
            name=name,
            frames=frames,
            fps=spec.fps,
            loop=spec.loop,
            facing=spec.facing or self.facing,
        )
        self._clips[name] = clip
        return clip
