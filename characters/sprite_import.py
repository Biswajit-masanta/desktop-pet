"""Automatic sprite-sheet analysis and character-pack creation.

Pipeline (Qt + standard library only):
  1. Load the sheet, build a visibility mask (alpha, or a corner color key
     for opaque sheets).
  2. Find connected sprite regions with run-length labelling.
  3. Merge small detached pieces into the nearby sprite they belong to.
  4. Group sprites into rows / sequences.
  5. Repack each sprite's own pixels into a clean sheet and describe it
     with the existing explicit-rectangle manifest format.

What the analysis can and cannot know
  Pixels tell us WHERE the frames are and how they group into sequences.
  They do not tell us WHAT a sequence shows (idle, walk, jump...) or which
  way it faces. So the importer never guesses: every sequence is named
  animation_1, animation_2, ... in sheet order, and the person chooses the
  meaning with `apply_mapping()` (Character Studio shows
  `mapping_dialog.AnimationMappingDialog` for this).

  If a character is staged without a mapping, it still loads, but only
  `idle` is defined, as a still pose (the first frame of the longest
  sequence), and the result is flagged `needs_mapping`. It never plays one
  animation for several states.
"""

import json
import os
import re
import shutil
import statistics
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QImageReader

from characters.pack import (
    DEFAULT_ALPHA_THRESHOLD,
    DEFAULT_FPS,
    MANIFEST_NAME,
    VALID_FACINGS,
    CharacterPack,
)

MAX_PIXELS = 16_000_000
# Ignore very faint alpha fringes during segmentation. The source pixels are
# preserved when frames are packed; this threshold only decides which pixels
# define a detected frame.
IMPORT_ALPHA_THRESHOLD = 16
MAX_RAW_COMPONENTS = 20_000
MAX_SPRITES = 1_000
SHEET_NAME = "sheet.png"
ACTIVE_FILE = "active_character.json"

_RUN = re.compile(rb"\x01+")

# Semantic roles a person can assign to an animation. Each maps to a state
# name the engine understands (see animated_character.DEFAULT_STATES).
ROLES = ("idle", "walk", "run", "jump_up", "fall", "hurt", "grabbed")
ROLE_LABELS = {
    "idle": "Idle (standing)",
    "walk": "Walk",
    "run": "Run",
    "jump_up": "Jump (going up)",
    "fall": "Fall",
    "hurt": "Hurt",
    "grabbed": "Being dragged",
}
# Roles that should play once and hold their last frame.
ONE_SHOT_ROLES = frozenset({"jump_up", "hurt"})
FACINGS = tuple(VALID_FACINGS)

# Filename words that suggest a role. Used ONLY to pre-select a suggestion
# for a sheet that contains a single sequence; never applied automatically.
_ROLE_WORDS = {
    "idle": ("idle", "stand"),
    "walk": ("walk",),
    "run": ("run",),
    "jump_up": ("jump",),
    "fall": ("fall",),
    "hurt": ("hurt",),
}


class SpriteImportError(Exception):
    """Problem with the user's image; message is safe to show."""


class SpriteImportCancelled(Exception):
    """Analysis was cancelled by the user."""


@dataclass
class _Sprite:
    x0: int
    y0: int
    x1: int  # exclusive
    y1: int  # exclusive
    runs: list
    area: int

    @property
    def w(self):
        return self.x1 - self.x0

    @property
    def h(self):
        return self.y1 - self.y0

    def absorb(self, other):
        self.x0 = min(self.x0, other.x0)
        self.y0 = min(self.y0, other.y0)
        self.x1 = max(self.x1, other.x1)
        self.y1 = max(self.y1, other.y1)
        self.runs.extend(other.runs)
        self.area += other.area


@dataclass
class ImportResult:
    """Everything needed to write a character pack."""
    source_name: str
    sheet: QImage
    animations: dict            # name -> [[x, y, w, h], ...] in sheet order
    states: dict                # engine state -> [animation refs]; {} until mapped
    best_animation: str         # longest sequence (preview/fallback only)
    labelled: bool              # True only after a person assigned roles
    sprite_count: int
    warnings: list = field(default_factory=list)
    mapping: dict = field(default_factory=dict)    # role -> "name[:still]"
    facing: dict = field(default_factory=dict)     # name -> "left" | "right"
    loops: dict = field(default_factory=dict)      # name -> bool
    suggested_mapping: dict = field(default_factory=dict)  # hint only

    @property
    def fallback(self):
        return not self.labelled

    @property
    def needs_mapping(self):
        return not self.mapping

    def effective_states(self):
        """The states that will be written to the manifest."""
        if self.states:
            return self.states
        # Unmapped: define idle only, as a still pose. Honest and static,
        # rather than playing a guessed animation for every state.
        return {"idle": [f"{self.best_animation}:still"]}

    def manifest(self, display_name=None):
        animations = {}
        for name, rects in self.animations.items():
            entry = {
                "sheet": SHEET_NAME,
                "frames": rects,
                "fps": DEFAULT_FPS,
                "loop": self.loops.get(name, True),
            }
            if name in self.facing:
                entry["facing"] = self.facing[name]
            animations[name] = entry

        data = {
            "name": display_name or Path(self.source_name).stem,
            "source_sprite_sheet": self.source_name,
            "animations": animations,
            "states": self.effective_states(),
        }
        if self.mapping:
            data["mapping"] = dict(self.mapping)
        else:
            data["needs_mapping"] = True
        return data


# ---------------------------------------------------------------- loading

def _check_cancel(cancelled):
    if cancelled is not None and cancelled():
        raise SpriteImportCancelled()


def _load_argb(path):
    reader = QImageReader(str(path))
    size = reader.size()
    if not Path(path).is_file():
        raise SpriteImportError("That file could not be found.")
    if not size.isValid() or size.isEmpty():
        raise SpriteImportError(
            "This file could not be read as an image. "
            "Please choose a PNG file."
        )
    if size.width() * size.height() > MAX_PIXELS:
        raise SpriteImportError(
            f"This image is very large ({size.width()}×{size.height()}). "
            "Please use a sprite sheet under 16 megapixels "
            "(for example 4000×4000)."
        )
    image = reader.read()
    if image.isNull():
        raise SpriteImportError(
            "This file could not be read as an image. "
            "Please choose a PNG file."
        )
    return image.convertToFormat(QImage.Format.Format_ARGB32)


def _alpha_plain(image):
    alpha = image.convertToFormat(QImage.Format.Format_Alpha8)
    w, h, stride = alpha.width(), alpha.height(), alpha.bytesPerLine()
    data = bytes(alpha.constBits())
    return b"".join(data[y * stride:y * stride + w] for y in range(h))


def _prepare(image):
    """Return (argb_image_with_alpha, alpha_bytes); color-key if opaque."""
    w, h = image.width(), image.height()
    alpha = _alpha_plain(image)

    if alpha.count(255) == w * h:
        corners = {
            image.pixel(0, 0), image.pixel(w - 1, 0),
            image.pixel(0, h - 1), image.pixel(w - 1, h - 1),
        }
        if len(corners) != 1:
            raise SpriteImportError(
                "This image has no transparent background. "
                "Please use a PNG with a transparent background, or one "
                "with a single solid background color."
            )
        bg = QColor.fromRgba(corners.pop())
        mask = image.createMaskFromColor(bg.rgba(), Qt.MaskMode.MaskOutColor)
        gray = mask.convertToFormat(QImage.Format.Format_Grayscale8)
        image = image.copy()
        image.setAlphaChannel(gray)
        alpha = _alpha_plain(image)

    return image, alpha


# ------------------------------------------------------------ detection

def _components(mask, w, h, progress, cancelled):
    """Run-length 8-connected labelling. Returns list of _Sprite."""
    parent = []
    runs = []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    prev = []
    for y in range(h):
        if y % 128 == 0:
            _check_cancel(cancelled)
            progress(10 + int(60 * y / h), "Finding sprites…")
        row = mask[y * w:(y + 1) * w]
        cur = []
        j = 0
        for m in _RUN.finditer(row):
            x0, x1 = m.span()
            rid = len(runs)
            runs.append((y, x0, x1))
            parent.append(rid)
            while j < len(prev) and prev[j][1] < x0:
                j += 1
            k = j
            while k < len(prev) and prev[k][0] <= x1:
                a, b = find(rid), find(prev[k][2])
                if a != b:
                    parent[a] = b
                k += 1
            cur.append((x0, x1, rid))
        prev = cur
        if len(runs) > MAX_RAW_COMPONENTS * 200:
            raise SpriteImportError(
                "This image is too detailed to analyze. "
                "It may be a texture rather than a character sheet."
            )

    groups = {}
    for rid, run in enumerate(runs):
        groups.setdefault(find(rid), []).append(run)

    if len(groups) > MAX_RAW_COMPONENTS:
        raise SpriteImportError(
            "This image contains too many separate pieces. "
            "It may be a texture or tileset rather than a character sheet."
        )

    sprites = []
    for group in groups.values():
        sprites.append(_Sprite(
            min(r[1] for r in group), min(r[0] for r in group),
            max(r[2] for r in group), max(r[0] for r in group) + 1,
            group, sum(r[2] - r[1] for r in group),
        ))
    return sprites


def _box_gap(a, b):
    dx = max(0, a.x0 - b.x1, b.x0 - a.x1)
    dy = max(0, a.y0 - b.y1, b.y0 - a.y1)
    return max(dx, dy)


def _merge_satellites(sprites):
    """Attach small detached pieces to a nearby large sprite."""
    areas = sorted(s.area for s in sprites)
    ref = areas[int(0.75 * (len(areas) - 1))]
    large = [s for s in sprites if s.area >= 0.25 * ref]
    small = sorted(
        (s for s in sprites if s.area < 0.25 * ref),
        key=lambda s: -s.area,
    )
    if not small:
        return large, 0

    mh = sorted(s.h for s in large)[len(large) // 2]
    gap = max(3, round(0.25 * mh))
    noise = max(4, 0.02 * ref)
    dropped = 0

    for s in small:
        best, best_d = None, None
        for big in large:
            d = _box_gap(s, big)
            if d <= gap and (best_d is None or d < best_d):
                best, best_d = big, d
        if best is not None:
            best.absorb(s)
        elif s.area < noise:
            dropped += 1
        else:
            large.append(s)

    return large, dropped


def _group_rows(sprites):
    rows = []
    for s in sorted(sprites, key=lambda s: (s.y0 + s.y1) / 2):
        if rows and (s.y0 + s.y1) / 2 <= rows[-1]["bottom"]:
            rows[-1]["items"].append(s)
            rows[-1]["bottom"] = max(rows[-1]["bottom"], s.y1)
        else:
            rows.append({"items": [s], "bottom": s.y1})
    return [sorted(r["items"], key=lambda s: s.x0) for r in rows]


def _split_row(items):
    """Split a row at gaps much wider than the typical gap."""
    if len(items) < 4:
        return [items]
    gaps = [b.x0 - a.x1 for a, b in zip(items, items[1:])]
    med = statistics.median(gaps)
    mw = statistics.median(s.w for s in items)
    limit = max(3 * max(med, 1), 0.6 * mw)
    parts = [[items[0]]]
    for gap, s in zip(gaps, items[1:]):
        if gap > limit:
            parts.append([s])
        else:
            parts[-1].append(s)
    return parts


def _hinted_role(filename):
    """A role suggested by the file name, or None. Weak evidence only."""
    tokens = re.split(r"[^a-z]+", Path(filename).stem.lower())
    found = {
        role
        for role, words in _ROLE_WORDS.items()
        for token in tokens
        if any(token.startswith(word) for word in words)
    }
    return found.pop() if len(found) == 1 else None


def _build_sheet(source, sequences):
    pad = 1
    widths = [sum(s.w for s in seq) + pad * (len(seq) + 1)
              for seq in sequences]
    heights = [max(s.h for s in seq) for seq in sequences]
    out = QImage(
        max(widths), sum(heights) + pad * (len(sequences) + 1),
        QImage.Format.Format_ARGB32,
    )
    out.fill(0)
    src, ss = source.constBits(), source.bytesPerLine()
    dst, ds = out.bits(), out.bytesPerLine()

    all_rects = []
    y = pad
    for seq, row_h in zip(sequences, heights):
        x = pad
        rects = []
        for s in seq:
            for ry, rx0, rx1 in s.runs:
                dy = y + ry - s.y0
                dx = x + rx0 - s.x0
                dst[dy * ds + dx * 4:dy * ds + (dx + rx1 - rx0) * 4] = \
                    src[ry * ss + rx0 * 4:ry * ss + rx1 * 4]
            rects.append([x, y, s.w, s.h])
            x += s.w + pad
        all_rects.append(rects)
        y += row_h + pad
    return out, all_rects


def analyze_sheet(path, progress=None, cancelled=None):
    """Analyze a sprite sheet and return an ImportResult."""
    progress = progress or (lambda percent, message: None)

    progress(2, "Opening image…")
    image = _load_argb(path)
    _check_cancel(cancelled)

    progress(6, "Checking transparency…")
    image, alpha = _prepare(image)
    w, h = image.width(), image.height()
    table = bytes(1 if v > IMPORT_ALPHA_THRESHOLD else 0 for v in range(256))
    mask = alpha.translate(table)
    del alpha
    if mask.count(1) == 0:
        raise SpriteImportError("This image is empty: nothing visible found.")

    sprites = _components(mask, w, h, progress, cancelled)
    del mask

    progress(72, "Grouping frames…")
    warnings = []
    sprites, dropped = _merge_satellites(sprites)
    if dropped:
        warnings.append(f"Ignored {dropped} tiny stray pixel group(s).")
    if len(sprites) > MAX_SPRITES:
        raise SpriteImportError(
            f"Found {len(sprites)} separate sprites, which is more than "
            "a character sheet normally has. Try a simpler sheet."
        )

    sequences = []
    for row in _group_rows(sprites):
        sequences.extend(_split_row(row))
    _check_cancel(cancelled)

    best = max(range(len(sequences)), key=lambda i: (len(sequences[i]), -i))

    # Names carry no meaning: they only record sheet order.
    names = [f"animation_{i + 1}" for i in range(len(sequences))]
    best_name = names[best]

    progress(85, "Building character…")
    sheet, rects = _build_sheet(image, sequences)
    del image

    # Natural sheet order, so animation_N is the N-th sequence found.
    animations = {names[i]: rects[i] for i in range(len(sequences))}

    suggested = {}
    role = _hinted_role(Path(path).name)
    if role and len(sequences) == 1:
        suggested[role] = best_name

    if len(sequences) == 1:
        warnings.append(
            "Only one animation was found. Tell us what it shows (or use "
            "a still pose) before applying."
        )
    else:
        warnings.append(
            f"Found {len(sequences)} animations, but an image alone can't "
            "tell what each one shows or which way it faces. Choose the "
            "meaning of each animation before applying."
        )

    progress(100, "Done")
    return ImportResult(
        source_name=Path(path).name,
        sheet=sheet,
        animations=animations,
        states={},
        best_animation=best_name,
        labelled=False,
        sprite_count=sum(len(s) for s in sequences),
        warnings=warnings,
        suggested_mapping=suggested,
    )


# ------------------------------------------------------------- mapping

def _split_ref(ref):
    name, _, flag = str(ref).partition(":")
    return name, flag


def normalize_mapping(animation_names, mapping, facing=None,
                      allow_shared=False):
    """Validate a person's choices. Returns (mapping, facing), cleaned.

    mapping  role -> animation name, or "name:still" for a held first frame.
             Roles that are None/"" are treated as unassigned.
    facing   animation name -> "left" | "right" (unknown entries dropped).

    Raises SpriteImportError with a message that is safe to show.
    """
    names = set(animation_names)
    clean = {}
    for role, ref in (mapping or {}).items():
        if ref in (None, ""):
            continue
        if role not in ROLES:
            raise SpriteImportError(f"'{role}' is not a known animation role.")
        name, flag = _split_ref(ref)
        if name not in names:
            raise SpriteImportError(
                f"'{name}' is not one of this character's animations."
            )
        if flag not in ("", "still"):
            raise SpriteImportError(f"'{ref}' is not a valid animation choice.")
        clean[role] = f"{name}:still" if flag else name

    if "idle" not in clean:
        raise SpriteImportError(
            "Choose which animation is the idle (standing) pose. If none "
            "fits, pick any animation and tick 'still pose'."
        )

    if not allow_shared:
        used = {}
        for role, ref in clean.items():
            name = _split_ref(ref)[0]
            if name in used:
                raise SpriteImportError(
                    f"{name} is chosen for both "
                    f"{ROLE_LABELS[used[name]]} and {ROLE_LABELS[role]}. "
                    "Pick a different animation for each."
                )
            used[name] = role

    clean_facing = {}
    for name, value in (facing or {}).items():
        if value in (None, "", "unknown"):
            continue
        if name not in names:
            raise SpriteImportError(
                f"'{name}' is not one of this character's animations."
            )
        if value not in FACINGS:
            raise SpriteImportError("Facing must be 'left' or 'right'.")
        clean_facing[name] = value

    return clean, clean_facing


def build_states(mapping):
    """Turn a validated role mapping into manifest `states`.

    Nothing is invented: a state exists only if a role was assigned, except
    `dragging`, which follows the engine's own documented default of
    showing the idle pose as a still image when no 'grabbed' clip exists.
    """
    states = {"idle": [mapping["idle"]]}
    for role in ("walk", "run", "jump_up", "fall", "hurt"):
        if role in mapping:
            states[role] = [mapping[role]]

    wander = [mapping[r] for r in ("walk", "run") if r in mapping]
    if wander:
        states["wandering"] = wander
    if "fall" in mapping:
        states["falling"] = [mapping["fall"]]

    if "grabbed" in mapping:
        states["dragging"] = [mapping["grabbed"]]
    else:
        states["dragging"] = [f"{_split_ref(mapping['idle'])[0]}:still"]
    return states


def build_loops(mapping):
    """animation name -> loop flag. Jump/hurt play once and hold."""
    loops = {}
    for role, ref in mapping.items():
        name = _split_ref(ref)[0]
        looping = role not in ONE_SHOT_ROLES
        loops[name] = loops.get(name, False) or looping
    return loops


def apply_mapping(result, mapping, facing=None, allow_shared=False):
    """Record a person's role/facing choices on an ImportResult."""
    clean, clean_facing = normalize_mapping(
        result.animations, mapping, facing, allow_shared
    )
    result.mapping = clean
    result.states = build_states(clean)
    result.loops = build_loops(clean)
    result.facing = clean_facing
    result.labelled = True
    result.warnings = [
        w for w in result.warnings if "Choose the meaning" not in w
        and "Tell us what it shows" not in w
    ]
    return result


def update_character_mapping(pack_dir, mapping, facing=None,
                             allow_shared=False):
    """Fix the role/facing mapping of an already-imported character.

    Rewrites only manifest.json (atomically) and keeps the old file if the
    result would not load. Meant for Character Studio packs; it resets
    every animation's `loop` flag from the new roles.
    """
    manifest_path = Path(pack_dir) / MANIFEST_NAME
    try:
        original = manifest_path.read_text(encoding="utf-8")
        data = json.loads(original)
        animations = data["animations"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SpriteImportError("This character's manifest is unreadable.") from exc

    clean, clean_facing = normalize_mapping(
        animations, mapping, facing, allow_shared
    )
    loops = build_loops(clean)
    for name, entry in animations.items():
        entry["loop"] = loops.get(name, True)
        if name in clean_facing:
            entry["facing"] = clean_facing[name]
        else:
            entry.pop("facing", None)
    data["states"] = build_states(clean)
    data["mapping"] = clean
    data.pop("needs_mapping", None)

    _atomic_write(manifest_path, json.dumps(data, indent=2))
    try:
        validate_pack(pack_dir)
    except SpriteImportError:
        _atomic_write(manifest_path, original)
        raise


def read_character_mapping(pack_dir):
    """(mapping, facing) stored in a character's manifest, for prefilling
    the mapping dialog. Missing/invalid data gives empty dicts."""
    try:
        data = json.loads(
            (Path(pack_dir) / MANIFEST_NAME).read_text(encoding="utf-8")
        )
        mapping = data.get("mapping", {})
        facing = {
            n: e["facing"]
            for n, e in data["animations"].items()
            if isinstance(e, dict) and "facing" in e
        }
        return (mapping if isinstance(mapping, dict) else {}), facing
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, {}


# ------------------------------------------------------------- previews

def _thumbs(sheet, rects_by_name, max_frames, max_height):
    out = {}
    for name, rects in rects_by_name.items():
        frames = []
        for x, y, w, h in rects[:max_frames]:
            frame = sheet.copy(QRect(x, y, w, h))
            if frame.height() > max_height:
                frame = frame.scaledToHeight(
                    max_height, Qt.TransformationMode.SmoothTransformation
                )
            frames.append(frame)
        out[name] = frames
    return out


def preview_frames(result, max_frames=12, max_height=72):
    """Small copies of each animation's frames for the mapping dialog."""
    return _thumbs(result.sheet, result.animations, max_frames, max_height)


def preview_frames_from_pack(pack_dir, max_frames=12, max_height=72):
    """Same, for an already-imported (explicit-rectangle) character."""
    pack_dir = Path(pack_dir)
    try:
        data = json.loads(
            (pack_dir / MANIFEST_NAME).read_text(encoding="utf-8")
        )
        rects_by_name = {}
        sheet = None
        for name, entry in data["animations"].items():
            rects_by_name[name] = [list(r) for r in entry["frames"]]
            if sheet is None:
                sheet = QImage(str(pack_dir / entry["sheet"]))
    except (OSError, ValueError, KeyError, TypeError):
        raise SpriteImportError(
            "This character has no previewable sprite sheet."
        )
    if sheet is None or sheet.isNull():
        raise SpriteImportError("This character's sprite sheet is unreadable.")
    return _thumbs(sheet, rects_by_name, max_frames, max_height)


# ------------------------------------------------- staging and saving

def _atomic_write(path, text):
    """Write text so a crash never leaves a half-written file."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def stage_character(result, display_name=None, mapping=None, facing=None):
    """Write the character to a temp folder and validate it.

    Pass `mapping` (and optionally `facing`) to apply a person's choices in
    the same call. Returns (staging_dir, CharacterPack). Needs a
    QGuiApplication because validation loads real clips. Nothing outside
    the temp dir is touched, and the temp dir is removed on any failure.

    NOTE: the returned pack reads frames from the staging folder, which
    commit_staged() moves. After committing, build a new character from
    the committed folder instead of reusing this pack.
    """
    if mapping is not None:
        apply_mapping(result, mapping, facing)

    staging = Path(tempfile.mkdtemp(prefix="character-studio-"))
    try:
        if not result.sheet.save(str(staging / SHEET_NAME), "PNG"):
            raise SpriteImportError("Could not save the processed sprite sheet.")
        (staging / MANIFEST_NAME).write_text(
            json.dumps(result.manifest(display_name), indent=2),
            encoding="utf-8",
        )
        pack = validate_pack(staging, result)
        return staging, pack
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def validate_pack(directory, result=None):
    try:
        pack = CharacterPack(directory)
    except (OSError, ValueError) as exc:
        raise SpriteImportError(
            f"The generated character could not be loaded: {exc}"
        ) from exc
    if pack.width < 1 or pack.height < 1:
        raise SpriteImportError("The generated character has no visible size.")
    for name, count in pack.animation_info().items():
        clip = pack.get_clip(name)
        if clip is None or len(clip.frames) != count:
            raise SpriteImportError(
                "The generated character has frames that failed to load."
            )
        if any(f.isNull() for f in clip.frames):
            raise SpriteImportError("The generated character has empty frames.")
    if result is not None and set(pack.animation_names()) != set(result.animations):
        raise SpriteImportError("Some animations were lost during import.")

    names = set(pack.animation_names())
    for state, refs in pack.states.items():
        missing = [r for r in refs if _split_ref(r)[0] not in names]
        if missing:
            raise SpriteImportError(
                f"State '{state}' points at a missing animation: {missing[0]}"
            )
    return pack


def discard_staged(staging):
    shutil.rmtree(staging, ignore_errors=True)


def commit_staged(staging, characters_dir, display_name):
    """Move a validated staged character into the user characters folder.

    Never overwrites: a numeric suffix is added if the name is taken. The
    moved copy is validated again; if anything fails, the half-made folder
    is removed and SpriteImportError is raised, so existing characters are
    never touched.
    """
    characters_dir = Path(characters_dir)
    characters_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", display_name).strip("_") or "character"

    target, n = characters_dir / slug, 2
    while target.exists():
        target = characters_dir / f"{slug}_{n}"
        n += 1

    try:
        manifest_path = Path(staging) / MANIFEST_NAME
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["name"] = display_name
        _atomic_write(manifest_path, json.dumps(data, indent=2))

        shutil.move(str(staging), str(target))
        validate_pack(target)
    except SpriteImportError:
        shutil.rmtree(target, ignore_errors=True)
        raise
    except (OSError, ValueError) as exc:
        shutil.rmtree(target, ignore_errors=True)
        raise SpriteImportError(
            f"Could not save the character to {characters_dir}: {exc}"
        ) from exc
    return target


def write_active_character(config_dir, pack_dir):
    """Remember the active character across restarts.

    Call this only AFTER the new character has loaded successfully.
    """
    config_dir = Path(config_dir)
    config_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write(
        config_dir / ACTIVE_FILE, json.dumps({"pack_dir": str(pack_dir)})
    )


def read_active_character(config_dir):
    """Return the remembered pack dir if it still has a manifest, else None."""
    try:
        data = json.loads((Path(config_dir) / ACTIVE_FILE).read_text("utf-8"))
        path = Path(data["pack_dir"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return path if (path / MANIFEST_NAME).is_file() else None
