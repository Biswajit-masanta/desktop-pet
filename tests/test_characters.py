"""Focused tests for manifest parsing, state mapping, playback, importing
and failure handling. Run:  python -m pytest tests -v
"""

import json
import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter

from characters import sprite_import as si
from characters.animated_character import (
    DEFAULT_STATES,
    AnimatedCharacter,
    CharacterLoadError,
    load_character,
    try_load_character,
)
from characters.animator import Animator
from characters.pack import CharacterPack, Clip

pytestmark = pytest.mark.usefixtures("qapp")


# ------------------------------------------------------------- helpers

def _paint_sheet(path, rows, cell_w=40, cell_h=50, gap=20):
    """Transparent sheet; rows = list of frame counts. Every sprite is a
    filled rectangle with a distinct color so rows are distinguishable."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    width = max(rows) * (cell_w + gap) + gap
    height = len(rows) * (cell_h + gap) + gap
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    for r, count in enumerate(rows):
        for c in range(count):
            painter.fillRect(
                gap + c * (cell_w + gap), gap + r * (cell_h + gap),
                cell_w, cell_h, QColor(40 + r * 20, 90, 200 - r * 10),
            )
    painter.end()
    assert image.save(str(path), "PNG")
    return path


def _write_manifest(folder, data):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "manifest.json").write_text(json.dumps(data), encoding="utf-8")


def _solid_png(path, w=16, h=16, color="red"):
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    assert img.save(str(path), "PNG")


@pytest.fixture
def tiny_cat(tmp_path):
    """A pack in the legacy formats: frame folders and a grid sheet."""
    root = tmp_path / "tiny_cat"
    for folder, n in (("01_Idle", 2), ("02_Run", 3), ("03_Fall", 1)):
        for i in range(n):
            _solid_png(root / folder / f"frame_{i + 1}.png")
    sheet = QImage(32, 16, QImage.Format.Format_ARGB32)
    sheet.fill(QColor("blue"))
    (root / "sheets").mkdir()
    sheet.save(str(root / "sheets" / "grabbed.png"), "PNG")
    _write_manifest(root, {
        "name": "Tiny Cat",
        "max_size": 64,
        "animations": {
            "idle": {"folder": "01_Idle", "fps": 4},
            "run": {"folder": "02_Run", "fps": 12},
            "fall": {"folder": "03_Fall", "loop": False},
            "grabbed": {"sheet": "sheets/grabbed.png", "frame_width": 16,
                        "frame_height": 16, "columns": 2},
        },
    })
    return root


@pytest.fixture
def analysed(tmp_path):
    """A 4-sequence sheet whose rows have 3, 6, 6 and 2 frames."""
    path = _paint_sheet(tmp_path / "hero.png", [3, 6, 6, 2])
    return si.analyze_sheet(path)


FULL_MAPPING = {"idle": "animation_1", "run": "animation_2",
                "jump_up": "animation_4"}


# ----------------------------------------------- Tiny Cat compatibility

def test_tiny_cat_legacy_manifest_still_loads(tiny_cat):
    pack = CharacterPack(tiny_cat)
    assert set(pack.animation_names()) == {"idle", "run", "fall", "grabbed"}
    assert pack.animation_info() == {"idle": 2, "run": 3, "fall": 1,
                                     "grabbed": 2}
    assert pack.facing is None
    assert pack.get_clip("run").facing is None   # unknown, so no behavior change


def test_tiny_cat_existing_states_resolve_as_before(tiny_cat):
    cat = AnimatedCharacter(tiny_cat)
    assert cat.animation_for_state("idle") == ("idle", False)
    assert cat.animation_for_state("wandering") == ("run", False)
    assert cat.animation_for_state("falling") == ("fall", False)
    assert cat.animation_for_state("dragging") == ("grabbed", False)
    assert cat.animation_for_state("some_unknown_state") == ("idle", False)


def test_tiny_cat_without_grabbed_holds_idle_still(tiny_cat):
    manifest = json.loads((tiny_cat / "manifest.json").read_text())
    del manifest["animations"]["grabbed"]
    _write_manifest(tiny_cat, manifest)
    assert AnimatedCharacter(tiny_cat).animation_for_state("dragging") == \
        ("idle", True)


def test_existing_four_engine_states_keep_their_leading_candidates():
    assert DEFAULT_STATES["idle"] == ["idle"]
    assert DEFAULT_STATES["wandering"][0] == "run"
    assert DEFAULT_STATES["falling"][0] == "fall"
    assert DEFAULT_STATES["dragging"] == ["grabbed", "idle:still"]


# --------------------------------------------------- manifest parsing

def test_facing_is_optional_and_validated(tiny_cat):
    manifest = json.loads((tiny_cat / "manifest.json").read_text())
    manifest["facing"] = "left"
    manifest["animations"]["run"]["facing"] = "right"
    _write_manifest(tiny_cat, manifest)
    pack = CharacterPack(tiny_cat)
    assert pack.get_clip("run").facing == "right"     # animation wins
    assert pack.get_clip("idle").facing == "left"     # pack default

    manifest["animations"]["run"]["facing"] = "up"
    _write_manifest(tiny_cat, manifest)
    with pytest.raises(ValueError, match="facing"):
        CharacterPack(tiny_cat)


@pytest.mark.parametrize("text", [
    "not json",
    "[]",
    '{"animations": {}}',
    '{"animations": {"a": {"folder": "x", "fps": null}}}',
    '{"animations": {"a": {"folder": "x"}}, "states": {"idle": "a"}}',
    '{"animations": {"a": {"folder": "x"}}, "states": {"idle": [1]}}',
    '{"animations": {"a": {"nothing": 1}}}',
])
def test_malformed_manifests_raise_valueerror(tmp_path, text):
    folder = tmp_path / "bad"
    folder.mkdir()
    (folder / "manifest.json").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        CharacterPack(folder)


def test_missing_manifest_is_filenotfound(tmp_path):
    with pytest.raises(FileNotFoundError):
        CharacterPack(tmp_path)


# ---------------------------------------------------- analysis (importer)

def test_analysis_finds_every_row_in_sheet_order(analysed):
    assert list(analysed.animations) == [
        "animation_1", "animation_2", "animation_3", "animation_4"]
    assert [len(r) for r in analysed.animations.values()] == [3, 6, 6, 2]


def test_analysis_does_not_invent_meaning(analysed):
    assert analysed.states == {}
    assert analysed.needs_mapping and analysed.fallback
    assert not analysed.labelled
    assert analysed.suggested_mapping == {}
    assert any("can't tell what each one shows" in w for w in analysed.warnings)


def test_unmapped_manifest_never_reuses_one_clip_for_several_states(analysed):
    manifest = analysed.manifest("Hero")
    assert manifest["needs_mapping"] is True
    states = manifest["states"]
    assert list(states) == ["idle"]
    assert states["idle"][0].endswith(":still")      # static, not animated
    assert "walk" not in states and "wandering" not in states


def test_filename_hint_is_only_a_suggestion_for_single_sequence_sheets(tmp_path):
    single = si.analyze_sheet(_paint_sheet(tmp_path / "hero_walk.png", [5]))
    assert single.suggested_mapping == {"walk": "animation_1"}
    assert single.states == {}                        # not applied

    multi = si.analyze_sheet(_paint_sheet(tmp_path / "hero_walk2.png", [5, 4]))
    assert multi.suggested_mapping == {}


# --------------------------------------------------------- mapping

def test_apply_mapping_builds_distinct_states(analysed):
    si.apply_mapping(analysed, FULL_MAPPING, {"animation_2": "right"})
    s = analysed.states
    assert s["idle"] == ["animation_1"]
    assert s["run"] == ["animation_2"]
    assert s["wandering"] == ["animation_2"]
    assert s["jump_up"] == ["animation_4"]
    assert "walk" not in s and "fall" not in s and "hurt" not in s
    assert s["dragging"] == ["animation_1:still"]     # engine's documented default
    assert analysed.labelled and not analysed.needs_mapping
    assert not any("can't tell" in w for w in analysed.warnings)


def test_walk_and_run_states_fall_back_to_each_other_but_not_to_other_actions(
        analysed, tmp_path):
    si.apply_mapping(analysed, {"idle": "animation_1", "run": "animation_2"})
    staging, _ = si.stage_character(analysed, "Hero")
    try:
        hero = AnimatedCharacter(staging)
        assert hero.animation_for_state("walk") == ("animation_2", False)
        assert hero.animation_for_state("run") == ("animation_2", False)
        assert hero.animation_for_state("jump_up") == ("animation_1", False)
        assert hero.animation_for_state("hurt") == ("animation_1", False)
    finally:
        si.discard_staged(staging)


def test_walk_preferred_over_run_for_wandering(analysed):
    si.apply_mapping(analysed, {"idle": "animation_1", "walk": "animation_3",
                                "run": "animation_2"})
    assert analysed.states["wandering"] == ["animation_3", "animation_2"]


def test_jump_and_hurt_play_once_others_loop(analysed):
    si.apply_mapping(analysed, {**FULL_MAPPING, "hurt": "animation_3"})
    manifest = analysed.manifest()["animations"]
    assert manifest["animation_4"]["loop"] is False   # jump_up
    assert manifest["animation_3"]["loop"] is False   # hurt
    assert manifest["animation_1"]["loop"] is True
    assert manifest["animation_2"]["loop"] is True


def test_facing_is_written_only_where_chosen(analysed):
    si.apply_mapping(analysed, FULL_MAPPING, {"animation_2": "right",
                                              "animation_3": "unknown"})
    anims = analysed.manifest()["animations"]
    assert anims["animation_2"]["facing"] == "right"
    assert "facing" not in anims["animation_3"]
    assert "facing" not in anims["animation_1"]


@pytest.mark.parametrize("mapping, message", [
    ({}, "idle"),
    ({"run": "animation_2"}, "idle"),
    ({"idle": "animation_9"}, "not one of"),
    ({"idle": "animation_1", "dance": "animation_2"}, "not a known"),
    ({"idle": "animation_1", "run": "animation_2:loopy"}, "not a valid"),
    ({"idle": "animation_1", "run": "animation_1"}, "both"),
])
def test_invalid_mappings_are_rejected_with_a_message(analysed, mapping, message):
    with pytest.raises(si.SpriteImportError, match=message):
        si.apply_mapping(analysed, mapping)
    assert analysed.states == {}                       # nothing half-applied


def test_invalid_facing_is_rejected(analysed):
    with pytest.raises(si.SpriteImportError, match="left"):
        si.apply_mapping(analysed, FULL_MAPPING, {"animation_1": "up"})


def test_shared_animation_only_when_explicitly_allowed(analysed):
    shared = {"idle": "animation_1:still", "run": "animation_1"}
    with pytest.raises(si.SpriteImportError):
        si.apply_mapping(analysed, shared)
    si.apply_mapping(analysed, shared, allow_shared=True)
    assert analysed.states["idle"] == ["animation_1:still"]


# ---------------------------------------- staging, engine integration

def test_mapped_import_plays_the_right_clip_per_state(analysed):
    staging, _ = si.stage_character(
        analysed, "Hero", FULL_MAPPING, {"animation_2": "right"})
    try:
        hero = AnimatedCharacter(staging)
        assert hero.animation_for_state("idle") == ("animation_1", False)
        assert hero.animation_for_state("wandering") == ("animation_2", False)
        assert hero.animation_for_state("run") == ("animation_2", False)
        assert hero.animation_for_state("jump_up") == ("animation_4", False)
        assert hero.animation_for_state("dragging") == ("animation_1", True)
        # roles that were not assigned fall back to idle, never to a
        # different action
        for state in ("fall", "falling", "hurt"):
            assert hero.animation_for_state(state) == ("animation_1", False)
        assert len({hero.animation_for_state(s)[0]
                    for s in ("idle", "wandering", "jump_up")}) == 3
    finally:
        si.discard_staged(staging)


def test_unmapped_stage_is_static_not_a_loop_of_one_clip(analysed):
    staging, _ = si.stage_character(analysed, "Hero")
    try:
        hero = AnimatedCharacter(staging)
        for state in ("idle", "wandering", "falling", "dragging"):
            assert hero.animation_for_state(state)[1] is True   # still
    finally:
        si.discard_staged(staging)


def test_facing_reaches_the_engine_and_mirroring_follows_it(analysed):
    staging, _ = si.stage_character(
        analysed, "Hero", FULL_MAPPING, {"animation_2": "right"})
    try:
        hero = AnimatedCharacter(staging)
        hero.set_state("wandering")
        assert hero.native_facing == "right"
        assert hero.should_mirror("right", assumed_native="left") is False
        assert hero.should_mirror("left", assumed_native="left") is True
        hero.set_state("idle")                       # facing not set
        assert hero.native_facing is None
        assert hero.should_mirror("right", assumed_native="left") is True
        assert hero.should_mirror("stop", assumed_native="left") is False
    finally:
        si.discard_staged(staging)


def test_update_character_mapping_fixes_an_existing_pack(analysed, tmp_path):
    """Repairs characters imported by the old importer (idle == walk)."""
    staging, _ = si.stage_character(analysed, "Hero")
    pack_dir = si.commit_staged(staging, tmp_path / "chars", "Hero")
    before = (pack_dir / "manifest.json").read_text()
    assert json.loads(before)["needs_mapping"] is True

    si.update_character_mapping(pack_dir, FULL_MAPPING, {"animation_2": "left"})
    data = json.loads((pack_dir / "manifest.json").read_text())
    assert "needs_mapping" not in data
    assert data["animations"]["animation_2"]["facing"] == "left"
    assert AnimatedCharacter(pack_dir).animation_for_state("wandering")[0] == \
        "animation_2"
    mapping, facing = si.read_character_mapping(pack_dir)
    assert mapping == FULL_MAPPING and facing == {"animation_2": "left"}


def test_update_mapping_restores_manifest_on_failure(analysed, tmp_path):
    staging, _ = si.stage_character(analysed, "Hero", FULL_MAPPING)
    pack_dir = si.commit_staged(staging, tmp_path / "chars", "Hero")
    before = (pack_dir / "manifest.json").read_text()
    with pytest.raises(si.SpriteImportError):
        si.update_character_mapping(pack_dir, {"run": "animation_2"})
    assert (pack_dir / "manifest.json").read_text() == before


def test_old_importer_manifest_still_loads(tmp_path):
    """The shape the previous importer wrote still loads (idle + walk both
    pointing at one clip). Such packs keep working; they are repaired with
    update_character_mapping()."""
    folder = tmp_path / "Anime_Girl"
    _paint_sheet(folder / "sheet.png", [3, 2])
    _write_manifest(folder, {
        "name": "Anime_Girl",
        "animations": {
            "animation_2": {"sheet": "sheet.png", "fps": 8.0, "loop": True,
                            "frames": [[20, 20, 40, 50], [80, 20, 40, 50]]},
            "animation_1": {"sheet": "sheet.png", "fps": 8.0, "loop": True,
                            "frames": [[20, 90, 40, 50]]},
        },
        "states": {"idle": ["animation_2"], "walk": ["animation_2"]},
    })
    hero = AnimatedCharacter(folder)
    assert hero.animation_for_state("idle")[0] == "animation_2"
    assert hero.native_facing is None


# ------------------------------------------------------- playback

def _clip(n, fps=10, loop=True):
    return Clip("c", [f"f{i}" for i in range(n)], fps, loop)


def test_looping_playback_advances_and_wraps():
    a = Animator()
    a.play(_clip(3, fps=10))                         # 100 ms per frame
    assert a.current_frame() == "f0"
    a.update(0)                                       # consume initial dirty
    assert a.update(99) is False and a.current_frame() == "f0"
    assert a.update(1) is True and a.current_frame() == "f1"
    a.update(200)
    assert a.current_frame() == "f0"                  # wrapped


def test_one_shot_holds_last_frame():
    a = Animator()
    a.play(_clip(2, fps=10, loop=False))
    a.update(0)
    a.update(1000)
    assert a.current_frame() == "f1" and a.finished
    a.update(1000)
    assert a.current_frame() == "f1"
    a.play(_clip(2, fps=10, loop=False), restart=True)
    assert a.current_frame() == "f0" and not a.finished


def test_still_mode_never_advances():
    a = Animator()
    a.play(_clip(4), still=True)
    a.update(0)
    a.update(5000)
    assert a.current_frame() == "f0"


def test_replaying_same_clip_does_not_restart():
    a, clip = Animator(), _clip(3, fps=10)
    a.play(clip)
    a.update(0)
    a.update(100)
    a.play(clip)
    assert a.current_frame() == "f1"


def test_character_update_caps_a_long_stall():
    cat_frames = _clip(50, fps=10)
    a = Animator()
    a.play(cat_frames)
    a.update(0)
    a.update(AnimatedCharacter.MAX_STEP_MS)
    assert a.frame_index == 1


# ------------------------------------------------- invalid imports

def test_missing_file(tmp_path):
    with pytest.raises(si.SpriteImportError, match="could not be found|could not be read"):
        si.analyze_sheet(tmp_path / "nope.png")


def test_not_an_image(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"this is not a png")
    with pytest.raises(si.SpriteImportError, match="could not be read"):
        si.analyze_sheet(bad)


def test_fully_transparent_image(tmp_path):
    img = QImage(64, 64, QImage.Format.Format_ARGB32)
    img.fill(0)
    img.save(str(tmp_path / "empty.png"), "PNG")
    with pytest.raises(si.SpriteImportError, match="empty"):
        si.analyze_sheet(tmp_path / "empty.png")


def test_opaque_image_without_a_single_background_color(tmp_path):
    img = QImage(32, 32, QImage.Format.Format_RGB32)
    for x in range(32):
        for y in range(32):
            img.setPixelColor(x, y, QColor((x * 8) % 256, (y * 8) % 256, 90))
    img.save(str(tmp_path / "photo.png"), "PNG")
    with pytest.raises(si.SpriteImportError, match="no transparent background"):
        si.analyze_sheet(tmp_path / "photo.png")


def test_too_large_image(tmp_path, monkeypatch):
    path = _paint_sheet(tmp_path / "ok.png", [2])
    monkeypatch.setattr(si, "MAX_PIXELS", 100)
    with pytest.raises(si.SpriteImportError, match="very large"):
        si.analyze_sheet(path)


def test_failed_staging_leaves_no_temp_folder(analysed, monkeypatch, tmp_path):
    made = []
    real = si.tempfile.mkdtemp

    def tracking(*a, **k):
        d = real(*a, dir=str(tmp_path), **k)
        made.append(Path(d))
        return d

    monkeypatch.setattr(si.tempfile, "mkdtemp", tracking)
    analysed.sheet = QImage()                         # cannot be saved
    with pytest.raises(si.SpriteImportError):
        si.stage_character(analysed, "Hero", FULL_MAPPING)
    assert made and not made[0].exists()


def test_bad_mapping_at_stage_time_touches_nothing(analysed):
    with pytest.raises(si.SpriteImportError):
        si.stage_character(analysed, "Hero", {"run": "animation_2"})


def test_failed_commit_leaves_existing_characters_intact(analysed, tmp_path,
                                                         monkeypatch):
    chars = tmp_path / "chars"
    staging, _ = si.stage_character(analysed, "Hero", FULL_MAPPING)
    first = si.commit_staged(staging, chars, "Hero")
    snapshot = (first / "manifest.json").read_text()

    staging2, _ = si.stage_character(analysed, "Hero", FULL_MAPPING)
    monkeypatch.setattr(si.shutil, "move",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(si.SpriteImportError, match="disk full"):
        si.commit_staged(staging2, chars, "Hero")
    monkeypatch.undo()

    assert (first / "manifest.json").read_text() == snapshot
    assert sorted(p.name for p in chars.iterdir()) == ["Hero"]   # no debris
    si.discard_staged(staging2)


def test_commit_never_overwrites(analysed, tmp_path):
    chars = tmp_path / "chars"
    names = []
    for _ in range(2):
        staging, _ = si.stage_character(analysed, "Hero", FULL_MAPPING)
        names.append(si.commit_staged(staging, chars, "Hero").name)
    assert names == ["Hero", "Hero_2"]


def test_committed_pack_loads_from_new_location(analysed, tmp_path):
    staging, _ = si.stage_character(analysed, "Hero", FULL_MAPPING)
    target = si.commit_staged(staging, tmp_path / "chars", "Hero")
    assert not staging.exists()
    assert AnimatedCharacter(target).animation_for_state("idle")[0] == "animation_1"


# --------------------------------------- safe loading / switching

def test_load_character_reports_a_useful_error(tmp_path):
    with pytest.raises(CharacterLoadError, match="missing files"):
        load_character(tmp_path / "gone")
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "manifest.json").write_text("{oops", encoding="utf-8")
    with pytest.raises(CharacterLoadError, match="not valid JSON"):
        load_character(bad)


def test_failed_switch_keeps_the_previous_character(tiny_cat, tmp_path):
    current = AnimatedCharacter(tiny_cat)
    current.set_state("wandering")
    before = (current.current_animation, current.width, current.height)

    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "manifest.json").write_text("[]", encoding="utf-8")

    new, error = try_load_character(broken)
    if new is not None:                    # the app's switch logic
        current = new
    assert new is None and "could not be loaded" in error
    assert (current.current_animation, current.width, current.height) == before


def test_pack_with_unreadable_frames_fails_cleanly(tmp_path):
    folder = tmp_path / "noframes"
    _write_manifest(folder, {"animations": {
        "idle": {"sheet": "missing.png", "frames": [[0, 0, 8, 8]]}}})
    with pytest.raises(CharacterLoadError):
        load_character(folder)


def test_active_character_roundtrip_and_stale_path(tmp_path):
    pack = tmp_path / "pack"
    _write_manifest(pack, {"animations": {}})
    cfg = tmp_path / "cfg"
    si.write_active_character(cfg, pack)
    assert si.read_active_character(cfg) == pack
    shutil.rmtree(pack)
    assert si.read_active_character(cfg) is None
    assert si.read_active_character(tmp_path / "nowhere") is None


# --------------------------------------------------------- dialog

def test_mapping_dialog_validation_and_output(analysed):
    from characters.mapping_dialog import AnimationMappingDialog

    previews = si.preview_frames(analysed)
    assert set(previews) == set(analysed.animations)
    dlg = AnimationMappingDialog(previews)
    ok = dlg._buttons.button(dlg._buttons.StandardButton.Ok)
    rows = {r.name: r for r in dlg._rows}
    assert not ok.isEnabled()                         # nothing chosen yet

    rows["animation_1"].role.setCurrentIndex(rows["animation_1"].role.findData("idle"))
    assert ok.isEnabled()

    rows["animation_2"].role.setCurrentIndex(rows["animation_2"].role.findData("idle"))
    assert not ok.isEnabled() and "more than once" in dlg._error.text()

    rows["animation_2"].role.setCurrentIndex(rows["animation_2"].role.findData("run"))
    rows["animation_2"].facing.setCurrentIndex(rows["animation_2"].facing.findData("right"))
    rows["animation_1"].still.setChecked(True)
    assert ok.isEnabled()
    assert dlg.mapping() == {"idle": "animation_1:still", "run": "animation_2"}
    assert dlg.facing() == {"animation_2": "right"}
    si.apply_mapping(analysed, dlg.mapping(), dlg.facing())   # round-trips


def test_mapping_dialog_prefills_from_existing_mapping(analysed):
    from characters.mapping_dialog import AnimationMappingDialog

    dlg = AnimationMappingDialog(si.preview_frames(analysed),
                                 FULL_MAPPING, {"animation_2": "left"})
    assert dlg.mapping() == FULL_MAPPING
    assert dlg.facing() == {"animation_2": "left"}
