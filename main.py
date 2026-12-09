import json
import math
import os
import random
import sys

# Run through XWayland so move() works (native Wayland ignores it).
# This must be set BEFORE QApplication is created.
if sys.platform.startswith("linux"):
    os.environ["QT_QPA_PLATFORM"] = "xcb"

from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QGuiApplication

from characters.animated_character import AnimatedCharacter, try_load_character, PET_SIZES
from characters.studio import CharacterStudioDialog, default_user_characters_dir
from characters.sprite_import import read_active_character, write_active_character
from PySide6.QtCore import QStandardPaths, QSettings
from PySide6.QtWidgets import QMenu, QMessageBox
from pathlib import Path

from reactions.reaction_engine import ReactionEngine
from ui.speech_bubble import SpeechBubble

try:
    from reactions.app_detector import AppLaunchDetector
except ImportError as exc:
    # The pet itself still works if the optional psutil dependency is missing.
    AppLaunchDetector = None
    APP_DETECTOR_IMPORT_ERROR = str(exc)
else:
    APP_DETECTOR_IMPORT_ERROR = None

TICK_MS = 16  # about 60 updates per second

# ---------------------------------------------------------------------------
# Facing (horizontal mirroring)
# ---------------------------------------------------------------------------
# Which way the artwork looks when it is drawn un-mirrored. The Tiny Cat's head
# is turned towards the LEFT in its run frames. If your cat ever looks like it
# is walking backwards, flip this one value.
#
# This is only the DEFAULT, used for packs that don't say. A pack can declare
# "facing": "left" | "right" per animation in its manifest (Character Studio
# writes it); sprite_faces_right() prefers that for whichever clip is showing.
SPRITE_FACES_RIGHT = False

FACE_DEADZONE_FALL = 0.5   # sideways speed needed to turn while falling/thrown
FACE_DEADZONE_DRAG = 1.0   # same while dragging (higher: mouse jitter is noisy)
FACING_TURN_STEP = 0.3     # mirror slides -1..1 in ~7 ticks, so a turn never "pops"

# ---------------------------------------------------------------------------
# Drawing the rotated / squashed sprite
# ---------------------------------------------------------------------------
# The window is exactly as big as the sprite canvas, so a rotated sprite would
# be clipped by its own window. While it turns we shrink it just enough to fit.
# 0.80 is the measured limit for the Tiny Cat silhouette (the cat fits inside a
# circle that needs 0.805x); use 0.72 for an unknown pack to be fully safe.
ROTATION_MIN_SCALE = 0.80

# ---------------------------------------------------------------------------
# Wall walking: the pet turns to stand on whichever screen edge it is on
# ---------------------------------------------------------------------------
# bottom edge = upright (0 deg), left edge = turned 90 deg clockwise (feet on
# the wall, head into the screen), top edge = upside down (180 deg). The turn
# is spread smoothly over WALL_TURN_ZONE px either side of each corner.
# Set WALL_WALKING = False to get the old behaviour back exactly.
WALL_WALKING = True
WALL_TURN_ZONE = None      # px each side of a corner; None = half the window size
WALL_TURN_EASE = 0.25      # fraction of the remaining angle covered per tick...
WALL_TURN_MAX = 5.0        # ...but never more than this many degrees per tick
# Wall walking replaces the "hang from the ceiling" trick (the pet now really
# walks there), and the pet should climb the wall more often than it flips.
TRICK_CHANCE_WALL = {"right": 1.0, "left": 0.30, "top": 0.0}
SQUASH_RECOVERY = 0.25     # how fast squash/stretch relaxes back to normal (per tick)

CROUCH_SQUASH = 0.18       # how flat the cat gets when crouching
STRETCH_NARROW = 0.08      # how much narrower it gets at take-off
LAND_SQUASH = 0.80         # flatness at the moment of landing after a somersault
TOP_LAND_SQUASH = 0.86

# ---------------------------------------------------------------------------
# Edge tricks (all lengths in pixels, all times in ticks)
# ---------------------------------------------------------------------------
# Left/right somersault (happens on the bottom edge, at the left/right ends)
SIDE_TRIGGER_DIST = 95     # start the trick this far from the boundary...
SIDE_MIN_DIST = 60         # ...but only if there is at least this much room left
SIDE_CROUCH_TICKS = 12
SIDE_AIR_TICKS = 40
SIDE_SPEED = 1.4           # sideways speed at take-off and landing (px per tick)
SIDE_HOP = 100             # hop height

# Top edge ceiling trick (the cat climbs the left edge towards the top corner)
TOP_TRIGGER_DIST = 150
TOP_MIN_DIST = 60
TOP_CROUCH_TICKS = 12
TOP_AIR_TICKS = 30
TOP_HANG_TICKS = 24        # time spent upside down
TOP_RETURN_TICKS = 26      # turning back upright
TOP_ARC = 24               # the leap bows out into the screen by this much
TOP_SWAY = 4               # degrees of wobble while hanging upside down

# Re-triggering
EDGE_REARM_DIST = 320      # after a trick, the cat must get this far away...
TRICK_COOLDOWN_TICKS = 160  # ...and wait this long before the next trick
TRICK_CHANCE = {"right": 1.0, "left": 0.55, "top": 0.6}
EDGE_VISIT_CHANCE = 0.5    # chance a trip that overshoots the right end goes there


def smoothstep(u):
    """0 -> 1 with a gentle start and a gentle end."""
    u = max(0.0, min(1.0, u))
    return u * u * (3.0 - 2.0 * u)


def rotation_fit_scale(angle_deg, width, height, box_w=None, box_h=None):
    """Scale that keeps a width x height sprite inside a box_w x box_h window
    (default: a window exactly as big as the sprite) when it is rotated by
    angle_deg about the window's centre. 1.0 whenever it already fits."""
    box_w = width if box_w is None else box_w
    box_h = height if box_h is None else box_h
    a = math.radians(angle_deg)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    fit = min(box_w / (width * c + height * s), box_h / (width * s + height * c))
    return max(min(fit, 1.0), ROTATION_MIN_SCALE)


def route_angle(s, top_len, side_len, zone):
    """Degrees to turn the pet at route position s: 180 on the top edge, 90 on
    the left edge, 0 on the bottom edge, with a smooth blend over `zone` px on
    each side of the two corners (top-left at s = top_len, bottom-left at
    s = top_len + side_len). The angle only ever grows towards the top, so a
    walk round a corner always turns the short, natural way.

    The right edge is not part of the patrol route, so there is no right-wall
    case: it would be -90 (feet on the right wall) mirroring the left edge."""
    corner_top, corner_bottom = float(top_len), float(top_len + side_len)
    zone = max(0.0, min(float(zone), top_len / 2.0, side_len / 2.0))
    if zone <= 0.0:                                  # degenerate tiny screen
        return 180.0 if s < corner_top else (90.0 if s < corner_bottom else 0.0)
    if s <= corner_top - zone:
        return 180.0
    if s < corner_top + zone:
        return 180.0 - 90.0 * smoothstep((s - (corner_top - zone)) / (2.0 * zone))
    if s <= corner_bottom - zone:
        return 90.0
    if s < corner_bottom + zone:
        return 90.0 - 90.0 * smoothstep((s - (corner_bottom - zone)) / (2.0 * zone))
    return 0.0


class PetWindow(QWidget):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("Desktop Pet")

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        # Load the last selected character, falling back to Tiny Cat.
        config_dir = Path(QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppConfigLocation
        )) / "desktop_pet"
        active_pack = read_active_character(config_dir)
        self.character = None
        if active_pack:
            self.character, load_error = try_load_character(active_pack)
            if load_error:
                print(f"Character Studio: {load_error} Using the default "
                      "character instead.", file=sys.stderr)
        if self.character is None:
            self.character = AnimatedCharacter()
        self._character_config_dir = config_dir
        # Persist the dialogue mute preference across restarts.
        self._settings = QSettings("DesktopPet", "DesktopPet")
        self.dialogues_muted = self._settings.value(
            "mute_dialogues", False, type=bool
        )
        self.size_name = self.load_size_name()
        self.character.set_scale(PET_SIZES[self.size_name])
        self._character_studio = None
        self._error_box = None
        self.setFixedSize(*self.window_size_for(self.character))

        # State: "idle", "wandering", "dragging", "falling" or "trick"
        self.mode = "idle"

        # Wandering. "s" is the distance along the patrol route:
        #   0 = top midpoint -> top-left corner -> down the left edge
        #   -> bottom-left corner -> bottom-right corner
        self.s = 0.0
        self.dest_s = 0.0
        self.direction = 1          # +1 = towards bottom-right, -1 = back
        self.walk_speed = 0.0       # current speed in pixels per tick
        self.cruise_speed = 3.0     # top speed for the current trip
        self.accel = 0.07           # speeding up
        self.decel = 0.07           # slowing down
        self.turn_speed = 1.2       # speed when passing through a corner
        self.idle_ticks = 0

        # Physics (unchanged)
        self.velocity_x = 0.0
        self.velocity_y = 0.0
        self.gravity = 0.7
        self.friction = 0.96
        self.max_throw_speed = 20.0
        self.throw_scale = 0.5

        # Float position used while falling (move() only takes whole numbers)
        self.float_x = 0.0
        self.float_y = 0.0

        # Drag helpers
        self.drag_offset = None
        self.last_pos = self.pos()

        # Pose: HOW the sprite is drawn. It never changes where the window is.
        self.facing = 1             # +1 = facing right on screen, -1 = left
        self.facing_scale = 1.0     # slides towards self.facing (quick turn, no pop)
        self.rotation = 0.0         # degrees, only non-zero during a trick
        self.wall_angle = 0.0       # degrees, the edge the pet is standing on
        self.squash_x = 1.0         # always <= 1 so the sprite never outgrows the window
        self.squash_y = 1.0
        self._drawn_pose = None     # the pose that was last painted

        # Edge tricks
        self.trick_kind = None      # "side" or "top" while mode == "trick"
        self.trick_phase = None     # "crouch" / "air" / "hang" / "return"
        self.trick_tick = 0         # ticks spent in the current phase
        self.trick_dir = 1          # route direction the cat was going in
        self.trick_speed = 0.0      # speed it had when the trick started
        self.trick_heading = 0      # +1/-1: the way it was heading on screen
        self.trick_spin = 1         # +1 clockwise, -1 counter-clockwise
        self.trick_anchor = 0.0     # route position where the leap began
        self.trick_cooldown = 0
        self.edge_ready = {"right": True, "left": True, "top": True}

        # Start still for a moment: on the middle of the bottom edge when wall
        # walking (upright, like always), else in the top-left corner as before
        top_len, side_len, bottom_len = self.route_lengths()
        self.s = float(top_len + side_len + bottom_len // 2) if WALL_WALKING \
            else float(top_len)
        self.place_on_route()
        self.start_idle(1.0, 2.0)
        self.character.set_state(self.mode)    # start the matching animation

        # The one and only movement timer
        self.movement_timer = QTimer(self)
        self.movement_timer.timeout.connect(self.update_movement)
        self.movement_timer.start(TICK_MS)

        # One reusable bubble and one low-frequency app-launch detector.
        self.reaction_engine = ReactionEngine()
        self.speech_bubble = SpeechBubble()
        self.app_detector = None
        if AppLaunchDetector is not None:
            try:
                self.app_detector = AppLaunchDetector(
                    self.reaction_engine.apps, interval_ms=1800,
                    cooldown_seconds=8.0, parent=self,
                )
                self.app_detector.app_launched.connect(self.on_app_launched)
            except (OSError, RuntimeError) as exc:
                print(f"App reactions disabled: {exc}", file=sys.stderr)
        else:
            print(
                "App reactions disabled: install psutil with "
                "'python -m pip install psutil'. "
                f"({APP_DETECTOR_IMPORT_ERROR})",
                file=sys.stderr,
            )

    # ---------- App-opening reactions ----------

    def on_app_launched(self, app_id):
        if self.dialogues_muted:
            return
        reaction = self.reaction_engine.get_reaction(app_id)
        if reaction:
            self.speech_bubble.show_reaction(reaction)
            self.speech_bubble.follow_pet(self)

    def set_dialogues_muted(self, muted):
        """Enable/disable on-screen app-opening dialogue bubbles."""
        self.dialogues_muted = bool(muted)
        self._settings.setValue("mute_dialogues", self.dialogues_muted)
        if self.dialogues_muted:
            self.speech_bubble.hide()

    def closeEvent(self, event):
        """Stop background work and explicitly quit when the pet is closed."""
        self.movement_timer.stop()
        if self.app_detector is not None:
            self.app_detector.stop()
        self.speech_bubble.close()
        event.accept()
        # The pet is a Qt.Tool window, so it is not reliably counted as a
        # normal top-level window by quitOnLastWindowClosed. The manager may
        # close independently; only closing the pet itself should quit.
        QApplication.quit()

    # ---------- Helpers ----------

    def window_size_for(self, character):
        """Window size for a character. With wall walking it is a square big
        enough for the sprite lying on its side, so turning never needs the
        window to change size (no flicker) and a turned sprite is not clipped.
        Otherwise it is exactly the sprite canvas, as before."""
        if WALL_WALKING:
            side = max(character.width, character.height)
            return side, side
        return character.width, character.height

    def canvas_origin(self):
        """Where the sprite canvas sits in the window: bottom-centre, so the
        feet are on the window edge that touches the screen edge."""
        return ((self.width() - self.character.width) // 2,
                self.height() - self.character.height)

    def get_bounds(self):
        """Return (left, top, right, bottom): the furthest the window's
        top-left corner can go while the whole window stays on screen."""
        screen = self.screen() or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()

        left = area.left()
        top = area.top()
        right = area.left() + area.width() - self.width()
        bottom = area.top() + area.height() - self.height()
        return left, top, right, bottom

    def route_lengths(self):
        """Lengths of the three route pieces: (top, left edge, bottom)."""
        left, top, right, bottom = self.get_bounds()
        return (right - left) // 2, bottom - top, right - left

    def position_on_route(self, s):
        """Convert a distance along the route into window x, y."""
        left, top, right, bottom = self.get_bounds()
        top_len, side_len, bottom_len = self.route_lengths()

        if s <= top_len:                        # top edge (midpoint -> corner)
            return left + top_len - s, top
        if s <= top_len + side_len:             # down the left edge
            return left, top + (s - top_len)
        return left + (s - top_len - side_len), bottom   # bottom edge

    def place_on_route(self):
        """Move the window to the spot that matches self.s."""
        total = sum(self.route_lengths())
        self.s = max(0.0, min(float(total), self.s))
        x, y = self.position_on_route(self.s)
        self.move(round(x), round(y))

    def place_with_offset(self, s, dx=0.0, dy=0.0):
        """Like place_on_route(), plus a visual offset for hops and arcs.
        The result is clamped, so the window can never leave the screen."""
        left, top, right, bottom = self.get_bounds()
        total = float(sum(self.route_lengths()))
        self.s = max(0.0, min(total, s))
        x, y = self.position_on_route(self.s)
        x = max(left, min(right, x + dx))
        y = max(top, min(bottom, y + dy))
        self.move(round(x), round(y))

    def heading_at(self, s, direction):
        """Which way the window moves ON SCREEN (+1 right, -1 left) when it
        travels along the route from s in the given direction. 0 on the
        vertical left edge, where there is no sideways movement."""
        total = float(sum(self.route_lengths()))
        x0, _ = self.position_on_route(max(0.0, min(total, s)))
        x1, _ = self.position_on_route(max(0.0, min(total, s + direction * 2.0)))
        if x1 - x0 > 0.5:
            return 1
        if x1 - x0 < -0.5:
            return -1
        return 0

    def route_facing(self, s, direction):
        """Which way the sprite should face, in its OWN frame, while it walks
        along the route in `direction`. With wall walking this is simply the
        walking direction: the route runs counter-clockwise round the screen,
        and the sprite is turned the same way, so what is "forward" for the
        sprite never flips at a corner. Without it, the old on-screen heading."""
        return direction if WALL_WALKING else self.heading_at(s, direction)

    def turn_zone(self):
        return WALL_TURN_ZONE if WALL_TURN_ZONE is not None else self.width() / 2.0

    def wall_target(self):
        """The angle the pet wants right now. Only a pet walking or standing on
        the route follows the edges; while dragged, thrown, falling or doing a
        trick it stays upright."""
        if not WALL_WALKING or self.mode not in ("idle", "wandering"):
            return 0.0
        top_len, side_len, _ = self.route_lengths()
        return route_angle(self.s, top_len, side_len, self.turn_zone())

    def face_from_velocity(self, vx, deadzone):
        """Turn to face the way we are moving. Inside the deadzone the facing
        is left alone, so a cat that is (nearly) still never flickers."""
        if vx > deadzone:
            self.facing = 1
        elif vx < -deadzone:
            self.facing = -1

    # ---------- Painting ----------

    def sprite_faces_right(self):
        """Which way the clip being drawn looks when it is NOT mirrored.

        Uses the pack's own "facing" for the current animation. Packs that
        don't declare one (Tiny Cat, older imports) report None, and then
        the global SPRITE_FACES_RIGHT decides, exactly as before."""
        native = getattr(self.character, "native_facing", None)
        if native == "right":
            return True
        if native == "left":
            return False
        return SPRITE_FACES_RIGHT

    def apply_pose(self, painter):
        """Set up the painter so character.draw() draws the current pose.

        Order matters. Qt applies the LAST call to the sprite first, so the
        sprite is: squashed and mirrored (about its bottom centre), then
        shrunk-to-fit and rotated by a trick (about its centre), then placed
        bottom-centre in the window, and finally turned to the screen edge it
        is standing on (about the window centre). Mirroring happens before
        any rotation, so rotations always turn an already-correct facing, and
        the stored sprite frames are never modified."""
        cw, ch = self.character.width, self.character.height
        ww, wh = self.width(), self.height()

        # 4. Edge orientation: turn everything about the window centre. The
        #    window is square, so at 0 / 90 / 180 deg this fits exactly and
        #    the feet end up on the window edge that is on the screen edge.
        if self.wall_angle:
            wall_fit = rotation_fit_scale(self.wall_angle, cw, ch, ww, wh)
            painter.translate(ww / 2, wh / 2)
            painter.rotate(self.wall_angle)
            painter.scale(wall_fit, wall_fit)
            painter.translate(-ww / 2, -wh / 2)

        # 3. The sprite canvas sits bottom-centre in the window
        ox, oy = self.canvas_origin()
        painter.translate(ox, oy)

        # 2. Trick rotation (unchanged): about the canvas centre
        fit = rotation_fit_scale(self.rotation, cw, ch)
        painter.translate(cw / 2, ch / 2)
        painter.rotate(self.rotation)
        painter.scale(fit, fit)
        painter.translate(-cw / 2, -ch / 2)

        # 1. Mirror and squash about the bottom centre
        mirror = self.facing_scale if self.sprite_faces_right() else -self.facing_scale
        if abs(mirror) < 0.03:          # avoid a zero-width (singular) transform
            mirror = 0.03 if mirror >= 0 else -0.03
        painter.translate(cw / 2, ch)
        painter.scale(mirror * self.squash_x, self.squash_y)
        painter.translate(-cw / 2, -ch)

    def paintEvent(self, event):
        painter = QPainter(self)
        # Clear the whole window first. A rotated sprite no longer covers every
        # pixel, so without this the previous frame could ghost through.
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.apply_pose(painter)
        self.character.draw(painter)
        painter.end()

    def update_pose(self):
        """Runs every tick. Eases the mirror and relaxes squash/stretch.
        Returns True if the sprite needs repainting because the pose changed."""
        # Mirror: slide towards the facing direction instead of snapping
        diff = self.facing - self.facing_scale
        if diff:
            self.facing_scale += max(-FACING_TURN_STEP, min(FACING_TURN_STEP, diff))

        # Squash/stretch: a trick drives it directly; otherwise it relaxes to 1
        if self.mode != "trick":
            self.squash_x += (1.0 - self.squash_x) * SQUASH_RECOVERY
            self.squash_y += (1.0 - self.squash_y) * SQUASH_RECOVERY
            if abs(1.0 - self.squash_x) < 0.005:
                self.squash_x = 1.0
            if abs(1.0 - self.squash_y) < 0.005:
                self.squash_y = 1.0

        # Edge orientation: follow the wanted angle, quickly but never in a snap
        if WALL_WALKING:
            diff = self.wall_target() - self.wall_angle
            if abs(diff) < 0.05:
                self.wall_angle += diff            # land exactly on 0 / 90 / 180
            else:
                step = diff * WALL_TURN_EASE
                self.wall_angle += max(-WALL_TURN_MAX, min(WALL_TURN_MAX, step))

        pose = (round(self.facing_scale, 3), round(self.rotation, 2),
                round(self.wall_angle, 2),
                round(self.squash_x, 3), round(self.squash_y, 3))
        changed = pose != self._drawn_pose
        self._drawn_pose = pose
        return changed

    # ---------- Timer: chooses what to do based on the state ----------

    def update_movement(self):
        if self.trick_cooldown > 0:
            self.trick_cooldown -= 1

        if self.mode == "idle":
            self.update_idle()
        elif self.mode == "wandering":
            self.update_wandering()
        elif self.mode == "dragging":
            self.update_drag_velocity()
        elif self.mode == "falling":
            self.update_falling()
        elif self.mode == "trick":
            self.update_trick()

        # Animation: pick the clip for the current mode (does nothing if it
        # is unchanged), advance it, and repaint if the frame or pose changed.
        # During a trick the trick itself picks the jump/fall clips.
        if self.mode != "trick":
            self.character.set_state(self.mode)
        frame_changed = self.character.update()
        pose_changed = self.update_pose()
        if frame_changed or pose_changed:
            self.update()

        # The bubble is a separate click-through window, so it follows the pet
        # without changing the pet's own size, painting, or input handling.
        if self.speech_bubble.isVisible():
            self.speech_bubble.follow_pet(self)

    # ---------- Idle ----------

    def start_idle(self, min_seconds, max_seconds):
        seconds = random.uniform(min_seconds, max_seconds)
        self.idle_ticks = int(seconds * 1000 / TICK_MS)
        self.walk_speed = 0.0
        self.mode = "idle"

    def update_idle(self):
        # Re-place on the route so we stay correct if the screen size changes
        self.place_on_route()

        self.idle_ticks -= 1
        if self.idle_ticks <= 0:
            self.start_wandering()

    # ---------- Wandering ----------

    def start_wandering(self):
        total = float(sum(self.route_lengths()))

        # Pick a direction and distance; turn around if it runs off the route
        direction = random.choice((-1, 1))
        distance = random.uniform(150, 600)
        target = self.s + direction * distance
        if target < 0 or target > total:
            # Sometimes run all the way to the right end instead of turning
            # back early; the somersault trick happens when we get there.
            room = total - self.s
            if (target > total and room >= SIDE_TRIGGER_DIST + 30
                    and random.random() < EDGE_VISIT_CHANCE):
                target = total
            else:
                direction = -direction
                target = self.s + direction * distance
        target = max(0.0, min(total, target))

        # Trip too short (tiny screen / stuck at an end): go to the far end
        if abs(target - self.s) < 60:
            target = 0.0 if self.s > total / 2 else total

        self.dest_s = target
        self.direction = 1 if target > self.s else -1
        self.cruise_speed = random.uniform(1.8, 3.6)   # vary the speed per trip
        self.walk_speed = 0.0                          # always start from rest
        self.mode = "wandering"

        # Face the way we are about to walk, so there is no moonwalking
        heading = self.route_facing(self.s, self.direction)
        if heading:
            self.facing = heading

    def corner_speed_limit(self):
        """Slow down before a corner that we will walk through."""
        top_len, side_len, bottom_len = self.route_lengths()
        limit = self.cruise_speed

        for corner in (top_len, top_len + side_len):
            ahead = (corner - self.s) * self.direction
            beyond = (self.dest_s - corner) * self.direction
            if ahead > 0 and beyond > 0:   # corner is between us and the goal
                braking = math.sqrt(
                    self.turn_speed ** 2 + 2 * self.decel * ahead
                )
                limit = min(limit, braking)
        return limit

    def update_wandering(self):
        # Close to a screen edge? Maybe do a trick instead of just walking on.
        if self.check_edge_trick():
            return

        total = float(sum(self.route_lengths()))
        self.dest_s = min(self.dest_s, total)
        remaining = abs(self.dest_s - self.s)

        # Arrived: stand still for 1-4 seconds
        if remaining <= 0.5:
            self.s = self.dest_s
            self.place_on_route()
            self.start_idle(1.0, 4.0)
            return

        # Speed we would like right now: cruise speed, but slow down in time
        # to stop at the destination and to take corners gently
        target_speed = min(
            self.cruise_speed,
            math.sqrt(2 * self.decel * remaining),
            self.corner_speed_limit(),
        )
        target_speed = max(target_speed, 0.3)   # never crawl forever

        # Change speed gradually towards the wanted speed
        if self.walk_speed < target_speed:
            self.walk_speed = min(target_speed, self.walk_speed + self.accel)
        else:
            self.walk_speed = max(target_speed, self.walk_speed - self.decel)

        # Never step past the destination
        step = min(self.walk_speed, remaining)
        self.s += self.direction * step
        self.place_on_route()

        # Facing follows the sideways direction of travel. On the vertical
        # left edge there is none (heading 0), so the facing simply stays.
        heading = self.route_facing(self.s, self.direction)
        if heading:
            self.facing = heading

    # ---------- Edge tricks: deciding when ----------

    def check_edge_trick(self):
        """Called every wandering tick. Starts a trick (and returns True) when
        the cat is walking towards a screen edge that its trip would reach."""
        top_len, side_len, bottom_len = self.route_lengths()
        corner_tl = float(top_len)                  # top-left corner
        corner_bl = float(top_len + side_len)       # bottom-left corner
        total = corner_bl + bottom_len              # bottom-right corner
        s, d = self.s, self.direction

        # name: (distance to it, heading at it, trip reaches it, trigger, min, kind)
        edges = {
            "right": (total - s, s > corner_bl and d == 1,
                      self.dest_s >= total - 1,
                      SIDE_TRIGGER_DIST, SIDE_MIN_DIST, "side"),
            "left": (s - corner_bl, s > corner_bl and d == -1,
                     self.dest_s <= corner_bl + 1,
                     SIDE_TRIGGER_DIST, SIDE_MIN_DIST, "side"),
            "top": (s - corner_tl, corner_tl < s <= corner_bl and d == -1,
                    self.dest_s <= corner_tl + 1,
                    TOP_TRIGGER_DIST, TOP_MIN_DIST, "top"),
        }

        # Re-arm an edge once we have walked well away from it
        for name, (dist, heading, reaches, trigger, minimum, kind) in edges.items():
            if abs(dist) > EDGE_REARM_DIST:
                self.edge_ready[name] = True

        if self.trick_cooldown > 0:
            return False

        for name, (dist, heading, reaches, trigger, minimum, kind) in edges.items():
            if not (self.edge_ready[name] and heading and reaches
                    and minimum <= dist <= trigger):
                continue
            # One decision per approach: a "no" is not re-rolled every tick
            self.edge_ready[name] = False
            chances = TRICK_CHANCE_WALL if WALL_WALKING else TRICK_CHANCE
            if random.random() < chances[name]:
                self.start_trick(kind)
                return True
        return False

    # ---------- Edge tricks: running them ----------

    def start_trick(self, kind):
        self.mode = "trick"
        self.trick_kind = kind
        self.trick_phase = "crouch"
        self.trick_tick = 0
        self.trick_dir = self.direction
        self.trick_speed = self.walk_speed
        self.trick_heading = self.heading_at(self.s, self.direction)
        if kind == "side":
            self.trick_spin = -self.trick_heading    # a back-flip off the wall
        else:
            self.trick_spin = random.choice((-1, 1))

    def update_trick(self):
        if self.trick_kind == "side":
            self.update_side_trick()
        else:
            self.update_top_trick()

    def trick_animation(self, role):
        """(animation_name, still) to show for a trick role ("jump_up" /
        "fall"), or None if the pack has nothing for it.

        An animation literally called `role` wins (Tiny Cat, as before). A
        pack whose animations have other names (Character Studio imports:
        animation_1, ...) is asked through the role mapping it declares. A
        role nobody assigned gives None, so the current clip carries on and
        the idle pose is never mistaken for a jump."""
        pack = self.character.pack
        if pack.has_animation(role):
            return role, False
        if role in pack.states:
            name, still = self.character.animation_for_state(role)
            if pack.has_animation(name):
                return name, still
        return None

    def play_trick_clip(self, name):
        """Play the pack's clip for a trick role ("jump_up" / "fall"). If the
        pack lacks it, the current clip just carries on. Called every tick,
        so asking for what is already playing must do nothing."""
        target = self.trick_animation(name)
        if target is None:
            return
        animation, still = target
        clip = self.character.pack.get_clip(animation)
        animator = self.character.animator
        if clip is None or (animator.clip is clip and animator.still == still):
            return
        self.character.play(animation)      # also lets set_state() resume later
        if still:
            animator.play(clip, still=True)

    def end_trick(self):
        """Back to normal wandering after a finished trick."""
        self.trick_kind = None
        self.trick_phase = None
        self.trick_cooldown = TRICK_COOLDOWN_TICKS
        self.mode = "wandering"

    def cancel_trick(self):
        """Throw away a trick part-way (the user grabbed the cat)."""
        self.rotation = 0.0
        self.squash_x = 1.0
        self.squash_y = 1.0
        self.trick_kind = None
        self.trick_phase = None
        self.trick_cooldown = TRICK_COOLDOWN_TICKS

    # -- Left/right somersault --
    # crouch (slow down, squash) -> air (hop, spin, turn round at the top)
    # -> back on the ground, running the other way.

    def update_side_trick(self):
        self.trick_tick += 1
        t = self.trick_tick

        if self.trick_phase == "crouch":
            u = min(1.0, t / SIDE_CROUCH_TICKS)
            e = smoothstep(u)
            # Ease the speed to the take-off speed while crouching down
            speed = self.trick_speed + (SIDE_SPEED - self.trick_speed) * e
            self.squash_y = 1.0 - CROUCH_SQUASH * e
            self.place_with_offset(self.s + self.trick_dir * speed)
            self.play_trick_clip("jump_up")
            if t >= SIDE_CROUCH_TICKS:
                self.trick_phase = "air"
                self.trick_tick = 0
                self.trick_anchor = self.s
            return

        u = min(1.0, t / SIDE_AIR_TICKS)

        # Sideways: lean towards the wall, stop at the top of the hop, come
        # back. reach is chosen so the speed at take-off and landing is exactly
        # SIDE_SPEED, which is the speed the crouch ended on and the new trip
        # starts from: no sudden velocity changes.
        reach = SIDE_SPEED * SIDE_AIR_TICKS / math.pi
        sideways = reach * math.sin(math.pi * u)
        hop = SIDE_HOP * 4.0 * u * (1.0 - u)          # parabola: up, then down

        # One full, smooth turn. Half way (u = 0.5) the cat is upside down at
        # the top of the hop, which is where it also turns to face the new way.
        self.rotation = self.trick_spin * 360.0 * smoothstep(u)
        if u >= 0.5:
            self.facing = -self.trick_heading

        # Spring out of the crouch: un-squash, slightly narrow, then settle
        launch = min(1.0, u * 4.0)
        self.squash_y = 1.0 - CROUCH_SQUASH * (1.0 - smoothstep(launch))
        self.squash_x = 1.0 - STRETCH_NARROW * math.sin(math.pi * launch)

        self.play_trick_clip("jump_up" if u < 0.5 else "fall")
        self.place_with_offset(self.trick_anchor + self.trick_dir * sideways, dy=-hop)

        if t >= SIDE_AIR_TICKS:
            self.finish_side_trick()

    def finish_side_trick(self):
        total = float(sum(self.route_lengths()))

        # Resume wandering the opposite way, starting at the speed we landed at
        new_direction = -self.trick_dir
        target = self.s + new_direction * random.uniform(320, 600)
        target = max(0.0, min(total, target))
        if abs(target - self.s) < 60:
            target = 0.0 if self.s > total / 2 else total
        self.dest_s = target
        self.direction = 1 if target > self.s else -1
        self.cruise_speed = random.uniform(1.8, 3.6)
        self.walk_speed = SIDE_SPEED

        # 360 degrees looks identical to 0, so reset exactly and squash on landing
        self.rotation = 0.0
        self.squash_x = 1.0
        self.squash_y = LAND_SQUASH
        self.facing = -self.trick_heading
        self.end_trick()

    # -- Top edge ceiling trick --
    # crouch -> leap up the edge while turning upside down -> hang at the
    # ceiling for a moment -> turn back upright -> carry on with the trip.

    def update_top_trick(self):
        self.trick_tick += 1
        t = self.trick_tick
        corner = float(self.route_lengths()[0])      # route position of the top-left corner

        if self.trick_phase == "crouch":
            u = min(1.0, t / TOP_CROUCH_TICKS)
            e = smoothstep(u)
            speed = self.trick_speed * (1.0 - e)     # come to a stop while crouching
            self.squash_y = 1.0 - CROUCH_SQUASH * e
            self.place_with_offset(self.s + self.trick_dir * speed)
            self.play_trick_clip("jump_up")
            if t >= TOP_CROUCH_TICKS:
                self.trick_phase = "air"
                self.trick_tick = 0
                self.trick_anchor = self.s
            return

        if self.trick_phase == "air":
            u = min(1.0, t / TOP_AIR_TICKS)
            rise = 1.0 - (1.0 - u) ** 2              # fast launch, slows towards the top
            self.rotation = self.trick_spin * 180.0 * smoothstep(u)
            launch = min(1.0, u * 4.0)
            self.squash_y = 1.0 - CROUCH_SQUASH * (1.0 - smoothstep(launch))
            self.squash_x = 1.0 - STRETCH_NARROW * math.sin(math.pi * launch)
            self.play_trick_clip("jump_up" if u < 0.6 else "fall")
            # Bow out into the screen and back, and land exactly on the corner
            self.place_with_offset(
                self.trick_anchor + (corner - self.trick_anchor) * rise,
                dx=TOP_ARC * math.sin(math.pi * u),
            )
            if t >= TOP_AIR_TICKS:
                self.trick_phase = "hang"
                self.trick_tick = 0
                # Turn to face the way we will leave, while upside down
                heading = self.heading_at(corner, self.trick_dir)
                if heading:
                    self.facing = heading
            return

        if self.trick_phase == "hang":
            u = min(1.0, t / TOP_HANG_TICKS)
            sway = TOP_SWAY * math.sin(2.0 * math.pi * 1.5 * u)
            self.rotation = self.trick_spin * (180.0 + sway)
            self.play_trick_clip("fall")
            self.place_with_offset(corner)
            if t >= TOP_HANG_TICKS:
                self.trick_phase = "return"
                self.trick_tick = 0
            return

        # "return": rotate back to upright, still at the corner
        u = min(1.0, t / TOP_RETURN_TICKS)
        self.rotation = self.trick_spin * 180.0 * (1.0 - smoothstep(u))
        self.play_trick_clip("fall")
        self.place_with_offset(corner)
        if t >= TOP_RETURN_TICKS:
            self.finish_top_trick()

    def finish_top_trick(self):
        # Same trip as before (dest_s and direction are untouched); we are now
        # at the corner, so it carries on along the top edge.
        self.walk_speed = 0.5
        self.rotation = 0.0
        self.squash_x = 1.0
        self.squash_y = TOP_LAND_SQUASH
        self.end_trick()

    # ---------- Dragging ----------

    # ---------- Character Studio ----------

    def open_character_studio(self):
        # Open importer without disturbing movement state.
        if self._character_studio is not None:
            self._character_studio.raise_()
            self._character_studio.activateWindow()
            return

        dialog = CharacterStudioDialog(
            characters_dir=default_user_characters_dir(),
            active_character=self.character.pack.pack_dir,
            active_size=self.size_name,
            parent=None,
        )
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.character_applied.connect(self.apply_imported_character)
        dialog.size_changed.connect(self.apply_size)
        dialog.finished.connect(self._studio_closed)
        self._character_studio = dialog
        dialog.show()

    def _studio_closed(self, _result):
        self._character_studio = None

    def report_character_error(self, message):
        """Tell the person why a character could not be used."""
        print(f"Character Studio: {message}", file=sys.stderr)
        box = QMessageBox(QMessageBox.Icon.Warning, "Character Studio", message)
        box.setInformativeText("Your current character was kept.")
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._error_box = box       # keep a reference while it is open
        box.show()

    def sync_route_to_window(self):
        """Work out which route position the window is standing on now.

        The route is measured in window sizes, so after the window changes
        size self.s no longer matches where the pet is, and the next tick
        would throw it somewhere else."""
        left, top, right, bottom = self.get_bounds()
        top_len, side_len, _ = self.route_lengths()
        x, y = self.x(), self.y()
        d_bottom, d_left, d_top = abs(y - bottom), abs(x - left), abs(y - top)
        if d_bottom <= d_left and d_bottom <= d_top:
            self.s = float(top_len + side_len + (x - left))
        elif d_left <= d_top:
            self.s = float(top_len + (y - top))
        else:
            self.s = float(top_len - (x - left))
        self.place_on_route()

    def load_size_name(self):
        try:
            data = json.loads((self._character_config_dir / "size.json").read_text("utf-8"))
            name = data.get("size")
            return name if name in PET_SIZES else "100%"
        except (OSError, ValueError, AttributeError):
            return "100%"

    def save_size_name(self):
        try:
            self._character_config_dir.mkdir(parents=True, exist_ok=True)
            (self._character_config_dir / "size.json").write_text(
                json.dumps({"size": self.size_name}), encoding="utf-8")
        except OSError as exc:
            print(f"Could not remember pet size: {exc}", file=sys.stderr)

    def apply_size(self, name):
        if name not in PET_SIZES:
            return
        self.size_name = name
        if self.mode == "trick":
            self.cancel_trick()
            self.start_idle(0.3, 0.6)

        old_y, old_h = self.y(), self.height()
        old_cx = self.x() + self.width() // 2

        self.character.set_scale(PET_SIZES[name])
        self.setFixedSize(*self.window_size_for(self.character))

        # Keep feet and horizontal centre where they were
        left, top, right, bottom = self.get_bounds()
        new_x = max(left, min(right, old_cx - self.width() // 2))
        new_y = max(top, min(bottom, old_y + old_h - self.height()))
        self.move(new_x, new_y)

        if self.mode == "falling":
            self.float_x = float(self.x())
            self.float_y = float(self.y())
        elif self.mode in ("idle", "wandering"):
            self.sync_route_to_window()
            if self.mode == "wandering":
                self.start_idle(0.3, 0.6)

        self.save_size_name()
        self._drawn_pose = None
        self.update()

    def apply_imported_character(self, pack_dir):
        """Switch character while keeping movement and physics state.
        Returns True on success. The replacement is loaded completely before
        anything changes, so on failure the current character stays and the
        person is told why."""
        replacement, error = try_load_character(pack_dir)
        if replacement is None:
            self.report_character_error(error)
            return False

        old_x, old_y = self.x(), self.y()
        old_height = self.height()

        # A trick is drawn and timed for the old size: end it cleanly.
        if self.mode == "trick":
            self.cancel_trick()
            self.start_idle(0.3, 0.6)

        self.character = replacement
        self.character.set_scale(PET_SIZES[self.size_name])
        self.setFixedSize(*self.window_size_for(replacement))

        # Keep the pet's bottom edge approximately where it was.
        left, top, right, bottom = self.get_bounds()
        new_x = max(left, min(right, old_x))
        new_y = max(top, min(bottom, old_y + old_height - replacement.height))
        self.move(new_x, new_y)

        # Re-sync whatever tracks the position, using the new window size.
        if self.mode == "falling":
            self.float_x = float(self.x())
            self.float_y = float(self.y())
        elif self.mode in ("idle", "wandering"):
            self.sync_route_to_window()
            if self.mode == "wandering":
                # The old destination was measured on the old route.
                self.start_idle(0.3, 0.6)
        self.character.set_state(self.mode)

        try:
            write_active_character(self._character_config_dir, pack_dir)
        except OSError as exc:
            # The pet already switched; it just won't be remembered.
            print(f"Character Studio: could not remember the character: {exc}",
                  file=sys.stderr)
        self._drawn_pose = None
        self.update()
        return True

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            menu = QMenu(self)
            studio_action = menu.addAction("Character Manager…")
            dialogue_action = menu.addAction("Mute Dialogues")
            dialogue_action.setCheckable(True)
            dialogue_action.setChecked(self.dialogues_muted)
            dialogue_action.toggled.connect(self.set_dialogues_muted)
            size_menu = menu.addMenu("Size")
            size_actions = {}
            for n in PET_SIZES:
                act = size_menu.addAction(n)
                act.setCheckable(True)
                act.setChecked(n == self.size_name)
                size_actions[act] = n
            menu.addSeparator()
            close_action = menu.addAction("Close")
            chosen = menu.exec(event.globalPosition().toPoint())
            if chosen == studio_action:
                self.open_character_studio()
            elif chosen in size_actions:
                self.apply_size(size_actions[chosen])
            elif chosen == close_action:
                self.close()
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            if self.mode == "trick":
                self.cancel_trick()      # the user wins: drop the trick at once
            self.mode = "dragging"
            self.walk_speed = 0.0
            self.velocity_x = 0.0
            self.velocity_y = 0.0
            self.last_pos = self.pos()
            self.drag_offset = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
        event.accept()

    def mouseMoveEvent(self, event):
        if self.mode == "dragging" and self.drag_offset is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                self.move(event.globalPosition().toPoint() - self.drag_offset)
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.mode == "dragging":
            self.drag_offset = None

            # Turn drag speed into a small amount of sideways momentum
            throw = self.velocity_x * self.throw_scale
            self.velocity_x = max(-self.max_throw_speed,
                                  min(self.max_throw_speed, throw))
            self.velocity_y = 0.0

            self.float_x = float(self.x())
            self.float_y = float(self.y())
            self.mode = "falling"
        event.accept()

    def update_drag_velocity(self):
        """Runs every tick while dragging: estimate how fast we're moving."""
        current = self.pos()
        dx = current.x() - self.last_pos.x()
        # Smooth the value so one jittery frame doesn't cause a huge throw
        self.velocity_x = 0.6 * self.velocity_x + 0.4 * dx
        self.last_pos = current
        self.face_from_velocity(self.velocity_x, FACE_DEADZONE_DRAG)

    # ---------- Falling ----------

    def update_falling(self):
        left, top, right, bottom = self.get_bounds()

        # Gravity and sideways drift
        self.velocity_y += self.gravity
        self.velocity_x *= self.friction
        self.float_x += self.velocity_x
        self.float_y += self.velocity_y
        self.face_from_velocity(self.velocity_x, FACE_DEADZONE_FALL)

        # Keep inside the screen horizontally (stop drifting on a wall)
        if self.float_x < left:
            self.float_x = float(left)
            self.velocity_x = 0.0
        elif self.float_x > right:
            self.float_x = float(right)
            self.velocity_x = 0.0

        # Never above the top edge
        if self.float_y < top:
            self.float_y = float(top)
            self.velocity_y = 0.0

        # Landing on the bottom edge
        if self.float_y >= bottom:
            x = max(left, min(right, int(self.float_x)))

            # Work out where on the bottom edge of the route we landed
            top_len, side_len, bottom_len = self.route_lengths()
            self.s = float(top_len + side_len + (x - left))
            self.place_on_route()

            self.velocity_x = 0.0
            self.velocity_y = 0.0
            self.start_idle(0.5, 1.0)      # short pause, then wander again
            return

        self.move(int(self.float_x), int(self.float_y))


app = QApplication(sys.argv)
# Character Manager is a normal dialog while the pet uses Qt.Tool. Without
# this, accepting/closing the manager can make Qt think the last window closed.
app.setQuitOnLastWindowClosed(False)

pet = PetWindow()
pet.show()

sys.exit(app.exec())