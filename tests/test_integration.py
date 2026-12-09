"""Integration tests: Character Studio's mapping step and main.py's use of
the new pack features (facing, role-mapped trick clips, safe switching).

Run:  python -m pytest tests -v
Assumes tests/ sits next to main.py and the characters/ package.

main.py starts the application at import time, so these tests execute only
the part of its source before `app = QApplication(...)` and drive PetWindow
directly. The Tiny Cat stand-in below uses the legacy manifest format with
no facing metadata and artwork whose head is on the LEFT.
"""

import json
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from characters import sprite_import as si
from characters.animated_character import AnimatedCharacter
from characters.mapping_dialog import AnimationMappingDialog
from characters.studio import CharacterStudioDialog

pytestmark = pytest.mark.usefixtures("qapp")

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "main.py"


# ------------------------------------------------------------- helpers

def _paint_sheet(path, rows, cell_w=40, cell_h=50, gap=20):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    width = max(rows) * (cell_w + gap) + gap
    height = len(rows) * (cell_h + gap) + gap
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    for r, count in enumerate(rows):
        for c in range(count):
            painter.fillRect(gap + c * (cell_w + gap), gap + r * (cell_h + gap),
                             cell_w, cell_h, QColor(40 + r * 20, 90, 200 - r * 10))
            # asymmetric marker so a mirrored frame differs from the original
            painter.fillRect(gap + c * (cell_w + gap), gap + r * (cell_h + gap),
                             12, 12, QColor("white"))
    painter.end()
    assert image.save(str(path), "PNG")
    return path


def _wait_for(studio, timeout_ms=5000):
    loop, timer = QEventLoop(), QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(timeout_ms)
    poll = QTimer()
    poll.timeout.connect(lambda: loop.quit() if studio._result is not None else None)
    poll.start(20)
    loop.exec()
    poll.stop()
    assert studio._result is not None, studio._status.text()


@pytest.fixture
def studio(tmp_path):
    sheet = _paint_sheet(tmp_path / "hero.png", [3, 6, 6, 2])
    dialog = CharacterStudioDialog(characters_dir=tmp_path / "chars")
    dialog.load_path(str(sheet))
    _wait_for(dialog)
    yield dialog
    dialog.reject()


MAPPING = {"idle": "animation_1", "run": "animation_2", "jump_up": "animation_4"}
FACING = {"animation_2": "right"}


# ------------------------------------------------- Studio: the workflow

def test_analysis_shows_clips_but_does_not_stage_or_enable_apply(studio):
    assert not studio._apply_btn.isEnabled()
    assert studio._map_btn.isEnabled()
    assert studio._staging is None and studio._pack is None
    assert studio._clip_choice.count() == 4
    assert studio._result.needs_mapping
    assert "Choose Animations" in studio._status.text()


def test_clip_choice_previews_each_detected_clip(studio):
    studio._clip_choice.setCurrentIndex(1)
    assert len(studio._frames) == 6
    studio._clip_choice.setCurrentIndex(3)
    assert len(studio._frames) == 2


def test_valid_mapping_stages_and_enables_apply(studio):
    assert studio._stage_mapping(MAPPING, FACING) is True
    assert studio._apply_btn.isEnabled()
    assert studio._staging is not None and studio._staging.is_dir()
    manifest = json.loads((studio._staging / "manifest.json").read_text())
    assert manifest["states"]["idle"] == ["animation_1"]
    assert manifest["states"]["wandering"] == ["animation_2"]
    assert manifest["states"]["jump_up"] == ["animation_4"]
    assert manifest["animations"]["animation_2"]["facing"] == "right"
    assert "needs_mapping" not in manifest
    # the same keys pack.py parses
    pack = studio._pack
    assert pack.states == manifest["states"]
    assert pack.get_clip("animation_2").facing == "right"


def test_mapping_without_idle_is_rejected_and_nothing_is_assigned(studio):
    assert studio._stage_mapping({"run": "animation_2"}, {}) is False
    assert "idle" in studio._status.text().lower()
    assert not studio._apply_btn.isEnabled()
    assert studio._staging is None
    assert studio._result.needs_mapping            # nothing silently assigned


def test_rejected_remap_keeps_the_previous_valid_character(studio):
    assert studio._stage_mapping(MAPPING, FACING)
    staged = studio._staging
    assert studio._stage_mapping({"run": "animation_3"}, {}) is False
    assert studio._staging == staged and staged.is_dir()
    assert studio._mapping == MAPPING
    assert studio._apply_btn.isEnabled()


def test_remapping_replaces_and_removes_the_old_staging_folder(studio):
    studio._stage_mapping(MAPPING, FACING)
    first = studio._staging
    studio._stage_mapping({"idle": "animation_1", "walk": "animation_3"}, {})
    assert studio._staging != first and not first.exists()
    manifest = json.loads((studio._staging / "manifest.json").read_text())
    assert manifest["states"]["wandering"] == ["animation_3"]


def test_summary_lists_unassigned_roles_and_warns_about_missing_facing(studio):
    studio._stage_mapping(MAPPING, {})             # run facing not set
    text = studio._note.text()
    assert "Not assigned" in text and "Fall" in text and "Hurt" in text
    assert "walk backwards" in text
    studio._stage_mapping(MAPPING, FACING)
    assert "walk backwards" not in studio._note.text()
    assert "looks right" in studio._note.text()


def test_choose_animations_dialog_roundtrip(studio, monkeypatch):
    def fake_exec(self):
        rows = {r.name: r for r in self._rows}
        for name, role in (("animation_1", "idle"), ("animation_2", "run")):
            rows[name].role.setCurrentIndex(rows[name].role.findData(role))
        rows["animation_2"].facing.setCurrentIndex(
            rows["animation_2"].facing.findData("right"))
        return int(self.DialogCode.Accepted)

    monkeypatch.setattr(AnimationMappingDialog, "exec", fake_exec)
    studio._choose_animations()
    assert studio._mapping == {"idle": "animation_1", "run": "animation_2"}
    assert studio._facing == {"animation_2": "right"}
    assert studio._apply_btn.isEnabled()


def test_cancelling_the_mapping_dialog_changes_nothing(studio, monkeypatch):
    monkeypatch.setattr(AnimationMappingDialog, "exec",
                        lambda self: int(self.DialogCode.Rejected))
    studio._choose_animations()
    assert studio._staging is None and not studio._apply_btn.isEnabled()


def test_dialog_is_prefilled_with_earlier_choices(studio, monkeypatch):
    studio._stage_mapping(MAPPING, FACING)
    seen = {}

    def fake_exec(self):
        seen["mapping"], seen["facing"] = self.mapping(), self.facing()
        return int(self.DialogCode.Rejected)

    monkeypatch.setattr(AnimationMappingDialog, "exec", fake_exec)
    studio._choose_animations()
    assert seen == {"mapping": MAPPING, "facing": FACING}


def test_apply_commits_emits_and_the_pack_loads(studio, tmp_path):
    studio._stage_mapping(MAPPING, FACING)
    got = []
    studio.character_applied.connect(got.append)
    studio._apply()
    assert len(got) == 1 and (got[0] / "manifest.json").is_file()
    hero = AnimatedCharacter(got[0])
    assert hero.animation_for_state("idle") == ("animation_1", False)
    assert hero.animation_for_state("wandering") == ("animation_2", False)
    hero.set_state("wandering")
    assert hero.native_facing == "right"


def test_apply_is_a_noop_before_mapping(studio):
    got = []
    studio.character_applied.connect(got.append)
    studio._apply()
    assert got == []


def test_apply_reports_a_failed_commit_without_closing(studio, monkeypatch):
    studio._stage_mapping(MAPPING, FACING)
    got = []
    studio.character_applied.connect(got.append)

    def boom(*a, **k):
        raise si.SpriteImportError("Could not save the character: disk full")

    monkeypatch.setattr(si, "commit_staged", boom)
    studio._apply()
    assert got == [] and "disk full" in studio._status.text()
    assert studio._staging is not None             # still retryable


def test_importing_a_new_sheet_resets_the_mapping(studio, tmp_path):
    studio._stage_mapping(MAPPING, FACING)
    old = studio._staging
    studio.load_path(str(_paint_sheet(tmp_path / "other.png", [4, 4])))
    assert studio._mapping == {} and not old.exists()
    assert not studio._apply_btn.isEnabled()
    _wait_for(studio)
    assert studio._clip_choice.count() == 2


# ---------------------------------------------------- main.py harness

@pytest.fixture(scope="module")
def main_ns():
    if not MAIN.is_file():
        pytest.skip("main.py not found next to tests/")
    src = MAIN.read_text(encoding="utf-8")
    marker = "\napp = QApplication(sys.argv)"
    if marker not in src:
        pytest.skip("main.py layout changed: cannot load definitions")
    ns = {"__name__": "pet_main", "__file__": str(MAIN)}
    real = sys.platform
    sys.platform = "test-harness"                  # skip main.py's xcb override
    try:
        exec(compile(src[:src.index(marker)], str(MAIN), "exec"), ns)
    finally:
        sys.platform = real
    return ns


def _tiny_cat(root):
    """Legacy manifest, no facing metadata, head drawn on the LEFT."""
    anims = {}
    for name, n in (("idle", 2), ("run", 3), ("fall", 1), ("jump_up", 2)):
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(n):
            img = QImage(100, 80, QImage.Format.Format_ARGB32)
            img.fill(0)
            p = QPainter(img)
            p.fillRect(10, 20, 80, 55, QColor("#c08040"))
            p.fillRect(10, 20, 22, 22, QColor("white"))
            p.end()
            img.save(str(folder / f"f{i + 1}.png"), "PNG")
        anims[name] = {"folder": name, "fps": 8}
    (root / "manifest.json").write_text(json.dumps(
        {"name": "Tiny Cat", "max_size": 100, "animations": anims}))
    return root


@pytest.fixture
def imported(tmp_path):
    """A Character Studio pack: run faces right; idle has no facing set."""
    sheet = _paint_sheet(tmp_path / "hero.png", [3, 6, 6, 2, 2])
    staging, _ = si.stage_character(
        si.analyze_sheet(sheet), "Hero",
        {"idle": "animation_1", "run": "animation_2",
         "jump_up": "animation_4", "fall": "animation_5"}, FACING)
    return si.commit_staged(staging, tmp_path / "chars", "Hero")


@pytest.fixture
def pet(main_ns, tmp_path, monkeypatch):
    cat_dir = _tiny_cat(tmp_path / "tiny_cat")

    class Cat(AnimatedCharacter):
        def __init__(self, pack_dir=cat_dir):
            super().__init__(pack_dir)

    # PetWindow looks these names up in main.py's own namespace, so patch
    # that one (monkeypatch restores it); never touch the real config.
    saved = []
    ns = main_ns
    monkeypatch.setitem(ns, "AnimatedCharacter", Cat)
    monkeypatch.setitem(ns, "read_active_character", lambda d: None)
    monkeypatch.setitem(ns, "write_active_character",
                        lambda d, p: saved.append(Path(p)))
    monkeypatch.setitem(ns, "SPRITE_FACES_RIGHT", False)
    window = ns["PetWindow"]()
    window.movement_timer.stop()
    window.saved = saved
    window.errors = []
    window.report_character_error = window.errors.append
    window.ns = ns
    window.setitem = monkeypatch.setitem
    window.show()
    yield window
    window.close()


def _painted_like_frame(pet):
    """True if the pixels PetWindow paints equal the frame un-mirrored."""
    frame = (pet.character.animator.current_frame().toImage()
             .convertToFormat(QImage.Format.Format_ARGB32))
    # The window can be larger than the sprite canvas (wall walking uses a
    # square one), so compare just the area the canvas is drawn in.
    ox, oy = pet.canvas_origin()
    shot = (pet.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)
            .copy(ox, oy, frame.width(), frame.height()))
    flipped = frame.flipped(Qt.Orientation.Horizontal)

    def distance(a, b):
        n = 0
        for y in range(0, a.height(), 2):
            for x in range(0, a.width(), 2):
                ca, cb = a.pixelColor(x, y), b.pixelColor(x, y)
                if (abs(ca.red() - cb.red()) + abs(ca.green() - cb.green())
                        + abs(ca.alpha() - cb.alpha())) > 60:
                    n += 1
        return n

    return distance(shot, frame) < distance(shot, flipped)


def _face(pet, direction):
    pet.mode = "idle"
    pet.facing, pet.facing_scale = direction, float(direction)
    pet.rotation, pet.squash_x, pet.squash_y = 0.0, 1.0, 1.0
    pet.wall_angle = 0.0
    pet.update()
    pet.repaint()


# --------------------------------------------- main.py: facing metadata

def test_tiny_cat_still_follows_the_global_default(pet):
    ns = pet.ns
    assert pet.character.native_facing is None
    assert pet.sprite_faces_right() is ns["SPRITE_FACES_RIGHT"]
    pet.character.set_state("wandering")
    _face(pet, -1)
    assert _painted_like_frame(pet)                # head is left: moving left = as drawn
    _face(pet, +1)
    assert not _painted_like_frame(pet)            # moving right = mirrored


def test_tiny_cat_follows_the_global_when_it_is_flipped(pet):
    pet.setitem(pet.ns, "SPRITE_FACES_RIGHT", True)
    assert pet.sprite_faces_right() is True
    pet.character.set_state("wandering")
    _face(pet, +1)
    assert _painted_like_frame(pet)                # now right-facing art: as drawn


def test_pack_facing_overrides_the_global_per_clip(pet, imported):
    assert pet.apply_imported_character(imported) is True
    pet.character.set_state("wandering")           # run: declared "right"
    assert pet.character.native_facing == "right"
    assert pet.sprite_faces_right() is True
    for global_default in (True, False):           # global must not matter...
        pet.setitem(pet.ns, "SPRITE_FACES_RIGHT", global_default)
        assert pet.sprite_faces_right() is True    # ...for a clip that declares it
    pet.character.set_state("idle")                # idle declares nothing
    assert pet.character.native_facing is None
    pet.setitem(pet.ns, "SPRITE_FACES_RIGHT", True)
    assert pet.sprite_faces_right() is True        # idle falls back to the global
    pet.setitem(pet.ns, "SPRITE_FACES_RIGHT", False)
    assert pet.sprite_faces_right() is False


def test_imported_run_is_painted_unmirrored_when_moving_the_way_it_faces(pet, imported):
    pet.apply_imported_character(imported)
    pet.character.set_state("wandering")
    _face(pet, +1)
    assert _painted_like_frame(pet)                # was mirrored (backwards) before
    _face(pet, -1)
    assert not _painted_like_frame(pet)


# ------------------------------------------- main.py: role-mapped tricks

def test_trick_animation_prefers_literal_names_like_tiny_cat(pet):
    assert pet.trick_animation("jump_up") == ("jump_up", False)
    assert pet.trick_animation("fall") == ("fall", False)


def test_trick_animation_follows_the_role_mapping(pet, imported):
    pet.apply_imported_character(imported)
    assert pet.trick_animation("jump_up") == ("animation_4", False)
    assert pet.trick_animation("fall") == ("animation_5", False)


def test_unassigned_trick_role_changes_nothing(pet, tmp_path):
    sheet = _paint_sheet(tmp_path / "bare.png", [3, 6])
    staging, _ = si.stage_character(
        si.analyze_sheet(sheet), "Bare",
        {"idle": "animation_1", "run": "animation_2"}, FACING)
    pet.apply_imported_character(si.commit_staged(staging, tmp_path / "c", "Bare"))
    pet.character.set_state("wandering")
    before = pet.character.current_animation
    assert pet.trick_animation("jump_up") is None
    pet.play_trick_clip("jump_up")
    assert pet.character.current_animation == before == "animation_2"


def test_trick_clip_is_not_restarted_every_tick(pet, imported):
    pet.apply_imported_character(imported)
    pet.play_trick_clip("jump_up")
    pet.character.animator.frame_index = 1
    pet.play_trick_clip("jump_up")                 # called every tick by the tricks
    assert pet.character.animator.frame_index == 1


def test_set_state_resumes_after_a_trick_clip(pet, imported):
    pet.apply_imported_character(imported)
    pet.character.set_state("wandering")
    pet.play_trick_clip("fall")
    assert pet.character.current_animation == "animation_5"
    pet.character.set_state("wandering")
    assert pet.character.current_animation == "animation_2"


# ------------------------------------------- main.py: safe switching

def test_failed_apply_keeps_the_current_character_and_explains(pet, tmp_path):
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "manifest.json").write_text("[]", encoding="utf-8")
    before, size = pet.character, (pet.width(), pet.height())
    assert pet.apply_imported_character(bad) is False
    assert pet.character is before and (pet.width(), pet.height()) == size
    assert pet.isVisible()
    assert pet.errors and "could not be loaded" in pet.errors[0]
    assert pet.saved == []                         # not remembered


def test_missing_folder_is_reported_not_raised(pet, tmp_path):
    assert pet.apply_imported_character(tmp_path / "gone") is False
    assert pet.errors


def test_successful_apply_switches_and_remembers(pet, imported):
    assert pet.apply_imported_character(imported) is True
    assert (pet.width(), pet.height()) == pet.window_size_for(pet.character)
    assert pet.saved == [imported]
    assert pet.errors == []


@pytest.mark.parametrize("setup", ["bottom", "left", "trick", "falling", "idle"])
def test_switching_does_not_teleport_or_leave_the_screen(pet, imported, setup):
    total_top, side, bottom = pet.route_lengths()
    if setup in ("bottom", "trick", "idle"):
        pet.s = float(total_top + side + bottom // 2)
    elif setup == "left":
        pet.s = float(total_top + side // 2)
    if setup != "falling":
        pet.place_on_route()
        pet.start_wandering()
    if setup == "trick":
        pet.start_trick("side")
        for _ in range(20):
            pet.update_movement()
    if setup == "idle":
        pet.start_idle(5, 6)
    if setup == "falling":
        pet.move(300, 100)
        pet.float_x, pet.float_y = 300.0, 100.0
        pet.velocity_x = pet.velocity_y = 0.0
        pet.mode = "falling"

    assert pet.apply_imported_character(imported)
    last, worst = (pet.x(), pet.y()), 0
    for _ in range(120):
        pet.update_movement()
        now = (pet.x(), pet.y())
        worst = max(worst, abs(now[0] - last[0]) + abs(now[1] - last[1]))
        last = now
        assert pet.screen().availableGeometry().contains(pet.geometry())
    limit = 40 if setup == "falling" else 15       # falling legitimately moves fast
    assert worst <= limit, f"{setup}: moved {worst}px in one tick"


def test_startup_falls_back_when_the_remembered_character_is_broken(
        main_ns, tmp_path, monkeypatch):
    cat_dir = _tiny_cat(tmp_path / "tiny_cat")
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "manifest.json").write_text("{nope", encoding="utf-8")

    class Cat(AnimatedCharacter):
        def __init__(self, pack_dir=cat_dir):
            super().__init__(pack_dir)

    monkeypatch.setitem(main_ns, "AnimatedCharacter", Cat)
    monkeypatch.setitem(main_ns, "read_active_character", lambda d: broken)
    window = main_ns["PetWindow"]()
    window.movement_timer.stop()
    assert window.character.pack.name == "Tiny Cat"
    window.close()
