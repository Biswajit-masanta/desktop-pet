"""Guards the bundled Tiny Cat pack: it must keep working exactly as before
(legacy manifest, no facing metadata, literal animation names)."""

from pathlib import Path

import pytest

from characters.animated_character import AnimatedCharacter
from characters.pack import CharacterPack

pytestmark = pytest.mark.usefixtures("qapp")

TINY_CAT = Path(__file__).resolve().parents[1] / "characters" / "tiny_cat"


@pytest.fixture(scope="module")
def cat(qapp):
    return AnimatedCharacter(TINY_CAT)


def test_manifest_and_animations_load():
    pack = CharacterPack(TINY_CAT)
    assert pack.name == "Tiny Cat"
    assert set(pack.animation_names()) == {
        "idle", "run", "jump_up", "fall", "hurt", "dead"}
    assert pack.facing is None


def test_no_clip_declares_a_facing(cat):
    for name in cat.pack.animation_names():
        assert cat.pack.get_clip(name).facing is None


@pytest.mark.parametrize("state, expected", [
    ("idle", ("idle", False)),
    ("wandering", ("run", False)),
    ("falling", ("fall", False)),
    ("dragging", ("idle", True)),        # no "grabbed" clip: still idle pose
    ("anything_else", ("idle", False)),
])
def test_engine_states_resolve_as_before(cat, state, expected):
    assert cat.animation_for_state(state) == expected


def test_jump_and_fall_are_one_shot_clips(cat):
    assert cat.pack.get_clip("jump_up").loop is False
    assert cat.pack.get_clip("fall").loop is False
    assert cat.pack.get_clip("run").loop is True
