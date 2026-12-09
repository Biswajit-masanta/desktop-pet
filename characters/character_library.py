"""Lightweight discovery helpers for Desktop Pet character packs.

Discovery reads manifests and hashes referenced source assets only; it never
creates QPixmaps or decodes animation frames. Identical copies of an imported
pack are represented once, while distinct packs with the same display name
remain separate.
"""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

MANIFEST_NAME = "manifest.json"
_SKIP_DIRS = {"__pycache__", "built_in", "custom", "tests", "backup"}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


@dataclass(frozen=True)
class CharacterEntry:
    path: Path
    name: str
    description: str
    category: str
    built_in: bool
    animations: tuple[str, ...]
    animation_counts: tuple[tuple[str, int], ...]
    thumbnail: Path | None = None
    identity: str = ""

    @property
    def animation_count(self):
        return len(self.animations)

    @property
    def frame_count(self):
        return sum(count for _, count in self.animation_counts)


def _asset_paths(pack_dir, data):
    """Return referenced animation assets in a stable, de-duplicated order."""
    assets = set()
    animations = data.get("animations", {})
    if not isinstance(animations, dict):
        return []
    for spec in animations.values():
        if not isinstance(spec, dict):
            continue
        sheet = spec.get("sheet")
        if sheet:
            candidate = (pack_dir / str(sheet)).resolve()
            if candidate.is_file() and candidate.is_relative_to(pack_dir.resolve()):
                assets.add(candidate)
        folder = spec.get("folder")
        if folder:
            candidate = (pack_dir / str(folder)).resolve()
            if candidate.is_dir() and candidate.is_relative_to(pack_dir.resolve()):
                try:
                    assets.update(p for p in candidate.iterdir()
                                  if p.is_file() and p.suffix.lower() in _IMAGE_SUFFIXES)
                except OSError:
                    pass
    return sorted(assets, key=lambda p: p.relative_to(pack_dir.resolve()).as_posix())


def _pack_identity(pack_dir, data):
    """Fingerprint pack behaviour + source art, excluding display name/path."""
    digest = hashlib.sha256()
    semantic = {
        "animations": data.get("animations", {}),
        "states": data.get("states", {}),
        "mapping": data.get("mapping", {}),
        "facing": data.get("facing", {}),
    }
    digest.update(json.dumps(semantic, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False, default=str).encode("utf-8"))
    assets = _asset_paths(pack_dir, data)
    if not assets:
        # No source assets means we cannot safely infer that two packs are equal.
        digest.update(str(pack_dir.resolve()).encode("utf-8"))
    for asset in assets:
        try:
            digest.update(asset.relative_to(pack_dir.resolve()).as_posix().encode("utf-8"))
            with asset.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
        except OSError:
            digest.update(str(asset).encode("utf-8"))
    return digest.hexdigest()


def _read_entry(pack_dir, built_in):
    pack_dir = Path(pack_dir).resolve()
    manifest = pack_dir / MANIFEST_NAME
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        animations = data.get("animations")
        if not isinstance(animations, dict) or not animations:
            return None
        counts = []
        for name, spec in animations.items():
            if not isinstance(spec, dict):
                continue
            if isinstance(spec.get("frames"), list):
                count = len(spec["frames"])
            elif isinstance(spec.get("count"), int):
                count = max(0, spec["count"])
            elif "sheet" in spec and "columns" in spec and "frame_width" in spec:
                count = max(0, int(spec["columns"]) * int(spec.get("rows", 1)))
            elif spec.get("sheet"):
                count = len(spec.get("frames", [])) or 1
            else:
                folder = spec.get("folder")
                if folder:
                    frame_dir = pack_dir / str(folder)
                    count = sum(1 for p in frame_dir.iterdir()
                                if p.is_file() and p.suffix.lower() in _IMAGE_SUFFIXES) if frame_dir.is_dir() else 0
                else:
                    count = 0
            counts.append((str(name), count))
        if not counts:
            return None
        thumb_value = data.get("thumbnail") or data.get("preview")
        thumbnail = (pack_dir / str(thumb_value)) if thumb_value else None
        if thumbnail is not None and not thumbnail.is_file():
            thumbnail = None
        return CharacterEntry(
            path=pack_dir,
            name=str(data.get("name") or pack_dir.name.replace("_", " ").title()),
            description=str(data.get("description") or "A ready-to-use desktop companion."),
            category=str(data.get("category") or ("Built-in" if built_in else "Custom")),
            built_in=bool(built_in),
            animations=tuple(name for name, _ in counts),
            animation_counts=tuple(counts),
            thumbnail=thumbnail,
            identity=_pack_identity(pack_dir, data),
        )
    except (OSError, ValueError, TypeError, KeyError):
        return None


def discover_characters(built_in_root, custom_root, legacy_root=None, preferred_path=None):
    """Discover packs once, preferring ``preferred_path`` among identical copies."""
    found = {}
    preferred = Path(preferred_path).resolve() if preferred_path else None

    def add(entry):
        current = found.get(entry.identity)
        if current is None:
            found[entry.identity] = entry
            return
        # Preserve the currently active path when identical copies exist.
        if preferred is not None:
            if entry.path == preferred:
                found[entry.identity] = entry
                return
            if current.path == preferred:
                return
        # Otherwise prefer the built-in copy; it cannot be accidentally removed.
        if entry.built_in and not current.built_in:
            found[entry.identity] = entry

    def scan(root, built_in, skip_names=()):
        root = Path(root) if root else None
        if root is None or not root.is_dir():
            return
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            return
        for child in children:
            if not child.is_dir() or child.name in _SKIP_DIRS or child.name in skip_names:
                continue
            entry = _read_entry(child, built_in)
            if entry is not None:
                add(entry)

    scan(built_in_root, True)
    if legacy_root:
        built_root = Path(built_in_root).resolve() if built_in_root else None
        skip = {built_root.name} if built_root else set()
        scan(legacy_root, True, skip_names=skip)
    scan(custom_root, False)

    return sorted(found.values(), key=lambda e: (not e.built_in, e.name.casefold(), str(e.path)))


def load_thumbnail(entry, size=180):
    """Read and scale one representative image for a library card."""
    import re
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QImage, QPixmap

    if entry.thumbnail is not None:
        image = QImage(str(entry.thumbnail))
    else:
        image = QImage()
        try:
            data = json.loads((entry.path / MANIFEST_NAME).read_text(encoding="utf-8"))
            animations = data.get("animations", {})
            states = data.get("states", {})
            idle_refs = states.get("idle", []) if isinstance(states, dict) else []
            candidates = [str(ref).partition(":")[0] for ref in idle_refs]
            candidates += ["idle"] + list(animations)
            spec = next((animations[name] for name in dict.fromkeys(candidates)
                         if name in animations), None)
            if spec:
                if spec.get("folder"):
                    folder = entry.path / str(spec["folder"])
                    frames = sorted(
                        (p for p in folder.iterdir()
                         if p.is_file() and p.suffix.lower() in _IMAGE_SUFFIXES),
                        key=lambda p: [int(part) if part.isdigit() else part.lower()
                                       for part in re.split(r"(\d+)", p.name)],
                    ) if folder.is_dir() else []
                    if frames:
                        image = QImage(str(frames[0]))
                elif spec.get("sheet"):
                    sheet = QImage(str(entry.path / str(spec["sheet"])))
                    if not sheet.isNull():
                        if isinstance(spec.get("frames"), list) and spec["frames"]:
                            rect = QRect(*spec["frames"][0])
                        else:
                            fw = int(spec["frame_width"])
                            fh = int(spec["frame_height"])
                            mx, my = int(spec.get("margin_x", 0)), int(spec.get("margin_y", 0))
                            rect = QRect(mx, my, fw, fh)
                        image = sheet.copy(rect)
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            image = QImage()

    if image.isNull():
        return None
    return QPixmap.fromImage(image).scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
