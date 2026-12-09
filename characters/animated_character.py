"""The character interface the desktop window talks to.

main.py only needs:  width, height, draw(painter), set_state(mode), update().
It never sees folders, frames or manifests.

Switching characters safely: build the new one with `try_load_character()`
and only replace the current one if it returns a character. A failed load
returns an error message and leaves the current character untouched.
"""

import time
from pathlib import Path
from PySide6.QtCore import QRect
from .animator import Animator
from .pack import CharacterPack

DEFAULT_PACK_DIR = Path(__file__).resolve().parent / "tiny_cat"
# Drawn size as a fraction of the character's original size (100% = original).
PET_SIZES = {"20%": 0.2, "40%": 0.4, "60%": 0.6, "80%": 0.8, "100%": 1.0}
# Used when a pack's manifest doesn't define a state. "name:still" means
# "show the first frame of that animation, not animated".
#
# The first four entries are the states the desktop window uses today.
# Their candidate lists only ever GAIN trailing alternatives, so a pack that
# resolved to an animation before still resolves to the same one.
# The last five are the semantic roles Character Studio can assign; an
# unassigned role falls back to idle instead of borrowing another action.
DEFAULT_STATES = {
    "idle":      ["idle"],
    "wandering": ["run", "walk", "idle"],
    "falling":   ["fall", "idle"],
    "dragging":  ["grabbed", "idle:still"],
    "walk":      ["walk", "run", "idle"],
    "run":       ["run", "walk", "idle"],
    "jump_up":   ["jump_up", "idle"],
    "fall":      ["fall", "idle"],
    "hurt":      ["hurt", "idle"],
}


class CharacterLoadError(Exception):
    """A character could not be loaded; the message is safe to show."""


class AnimatedCharacter:
    # If a timer tick is delayed (system busy), don't let the animation
    # jump ahead by more than this.
    MAX_STEP_MS = 100.0

    def __init__(self, pack_dir=DEFAULT_PACK_DIR):
        self.pack = CharacterPack(pack_dir)
        self.animator = Animator()

        # Same names main.py's draw code relies on
        self.scale = 1.0
        self.width = self.pack.width
        self.height = self.pack.height


        self._states = dict(DEFAULT_STATES)
        self._states.update(self.pack.states)   # manifest overrides defaults
        self._state = None
        self._last_time = None

        self.set_state("idle")
    def set_scale(self, scale):
        """Change the drawn size. main.py reads width/height, so the window follows."""
        self.scale = float(scale)
        self.width = max(1, round(self.pack.width * self.scale))
        self.height = max(1, round(self.pack.height * self.scale))
    # ---------- Interface used by the desktop window ----------

    def set_state(self, state):
        """Tell the character what the pet is doing ("idle", "wandering",
        "dragging", "falling"). Safe to call every tick."""
        if state == self._state:
            return
        self._state = state
        clip, still = self._resolve(state)
        self.animator.play(clip, still=still)

    def update(self, elapsed_ms=None):
        """Advance the animation. Returns True if the window should repaint.

        With no argument, real elapsed time is measured (and capped), so no
        extra timer is needed.
        """
        if elapsed_ms is None:
            now = time.perf_counter()
            if self._last_time is None:
                elapsed_ms = 0.0
            else:
                elapsed_ms = min((now - self._last_time) * 1000.0,
                                 self.MAX_STEP_MS)
            self._last_time = now
        return self.animator.update(elapsed_ms)
    def draw(self, painter):
        # Scale from the original frame every time, so size changes never blur it.
        painter.drawPixmap(QRect(0, 0, self.width, self.height),
                        self.animator.current_frame())
    

    # ---------- Facing ----------

    @property
    def native_facing(self):
        """Which way the CURRENT animation looks when drawn unmirrored:
        "left", "right", or None if the pack doesn't say (for example Tiny
        Cat), in which case the window should use its own convention."""
        clip = self.animator.clip
        return clip.facing if clip is not None else None

    def should_mirror(self, direction, assumed_native):
        """Should the window flip the sprite to look toward `direction`?

        direction       "left" or "right": where the pet is moving/looking.
        assumed_native  the window's existing convention, used only when the
                        pack doesn't declare a facing.
        """
        if direction not in ("left", "right"):
            return False
        return direction != (self.native_facing or assumed_native)

    # ---------- Extras (for tests and later features) ----------

    def play(self, animation_name, restart=False):
        """Play a specific animation, ignoring the state mapping.
        Returns False if the pack doesn't have it."""
        clip = self.pack.get_clip(animation_name)
        if clip is None:
            return False
        self._state = None
        self.animator.play(clip, restart=restart)
        return True

    @property
    def current_animation(self):
        return self.animator.clip.name

    def animation_for_state(self, state):
        """(animation_name, still) a state would play, without playing it."""
        clip, still = self._resolve(state)
        return clip.name, still

    # ---------- Internals ----------

    def _candidates(self, state, _seen=()):
        """Yield (animation_name, still) for a state, best first.

        A candidate that names an animation is used as is (this is how
        Tiny Cat resolves, unchanged). A candidate that is not an animation
        but IS a state name is followed, so a pack whose animations are
        called animation_1... still gets "walk" -> its "run" mapping.
        """
        for candidate in self._states.get(state, []):
            name, _, flag = candidate.partition(":")
            if self.pack.has_animation(name):
                yield name, flag == "still"
            elif name != state and name not in _seen and name in self._states:
                for inner, inner_still in self._candidates(
                        name, _seen + (state,)):
                    yield inner, inner_still or flag == "still"

    def _resolve(self, state):
        """Pick the first available animation for a state."""
        # Unknown states behave like idle
        for source in (state, "idle"):
            for name, still in self._candidates(source):
                clip = self.pack.get_clip(name)    # None if it fails to load
                if clip is not None:
                    return clip, still

        # Last resort: whatever the pack declares first
        for name in self.pack.animation_names():
            clip = self.pack.get_clip(name)
            if clip is not None:
                return clip, False

        raise RuntimeError(f"Pack '{self.pack.name}' has no loadable animation")


def load_character(pack_dir=DEFAULT_PACK_DIR):
    """Build an AnimatedCharacter or raise CharacterLoadError.

    The first animation is fully decoded here, so a broken pack fails now,
    not on the first paint.
    """
    label = Path(pack_dir).name or str(pack_dir)
    try:
        return AnimatedCharacter(pack_dir)
    except FileNotFoundError as exc:
        raise CharacterLoadError(
            f"Character '{label}' is missing files: {exc}"
        ) from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise CharacterLoadError(
            f"Character '{label}' could not be loaded: {exc}"
        ) from exc


def try_load_character(pack_dir=DEFAULT_PACK_DIR):
    """Never raises. Returns (character, None) or (None, error_message)."""
    try:
        return load_character(pack_dir), None
    except CharacterLoadError as exc:
        return None, str(exc)
