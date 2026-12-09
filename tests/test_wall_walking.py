"""Wall walking: the pet turns to stand on the screen edge it is on.

bottom edge = upright (0 deg), left edge = 90 deg, top edge = upside down
(180 deg), blended smoothly over the corners. Reuses the fixtures from
test_integration.py (a Tiny Cat stand-in with its head on the LEFT, and a
Character Studio pack whose run clip faces right).

Run:  python -m pytest tests/test_wall_walking.py -v
"""

import math

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

# Fixtures and helpers shared with the other integration tests.
from test_integration import imported, main_ns, pet  # noqa: F401

pytestmark = pytest.mark.usefixtures("qapp")


# ------------------------------------------------------------- helpers

def _route(pet):
    top_len, side_len, bottom_len = pet.route_lengths()
    return top_len, side_len, bottom_len, top_len + side_len   # corner_bl


def _place(pet, s, mode="idle"):
    """Put the pet at route position s, already turned the way it should be."""
    pet.mode = mode
    pet.s = float(s)
    pet.place_on_route()
    pet.idle_ticks = 10 ** 9
    pet.wall_angle = pet.wall_target()
    pet.trick_cooldown = 10 ** 9           # no random tricks in these tests


def _settle(pet, ticks=80):
    for _ in range(ticks):
        pet.update_pose()


def _walk(pet, start, direction, dest):
    """Start a wandering trip from `start` (route position) towards `dest`."""
    _place(pet, start, mode="wandering")
    pet.direction = direction
    pet.dest_s = float(dest)
    pet.cruise_speed = 3.0
    pet.walk_speed = 0.0
    pet.facing = pet.route_facing(pet.s, direction)
    pet.facing_scale = float(pet.facing)


def _opaque_box(image, threshold=200):
    """(left, top, right, bottom) of the opaque pixels, or None."""
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    xs, ys = [], []
    for y in range(image.height()):
        for x in range(image.width()):
            if (image.pixel(x, y) >> 24) > threshold:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _opaque_count(image, threshold=200):
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    return sum(1 for y in range(image.height()) for x in range(image.width())
               if (image.pixel(x, y) >> 24) > threshold)


def _paint(pet):
    pet.repaint()
    return pet.grab().toImage()


def _white_centroid(image):
    """Centre of the white 'head' marker of the Tiny Cat stand-in, and of the
    whole body, both in window coordinates."""
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    wx = wy = wn = bx = by = bn = 0
    for y in range(image.height()):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            if c.alpha() < 200:
                continue
            bx, by, bn = bx + x, by + y, bn + 1
            if c.red() > 240 and c.green() > 240 and c.blue() > 240:
                wx, wy, wn = wx + x, wy + y, wn + 1
    assert wn and bn, "marker or body not found in the painted window"
    return (wx / wn, wy / wn), (bx / bn, by / bn)


# ------------------------------------------- the orientation function

def _angle(main_ns, s, top=500, side=600, zone=100):
    return main_ns["route_angle"](s, top, side, zone)


def test_route_angle_edges_and_corners(main_ns):
    assert _angle(main_ns, 0) == 180.0                    # top edge, upside down
    assert _angle(main_ns, 399) == 180.0
    assert _angle(main_ns, 500) == pytest.approx(135.0)   # top-left corner: halfway
    assert _angle(main_ns, 600) == pytest.approx(90.0)
    assert _angle(main_ns, 800) == 90.0                   # left edge
    assert _angle(main_ns, 1100) == pytest.approx(45.0)   # bottom-left corner
    assert _angle(main_ns, 1200) == 0.0                   # bottom edge
    assert _angle(main_ns, 2000) == 0.0


def test_route_angle_is_continuous_and_one_directional(main_ns):
    values = [_angle(main_ns, s / 2) for s in range(0, 2 * 1700)]
    steps = [b - a for a, b in zip(values, values[1:])]
    assert max(abs(d) for d in steps) < 0.5     # no jumps, half a pixel at a time
    assert max(steps) <= 1e-9                    # never turns back on itself


def test_route_angle_survives_tiny_and_degenerate_screens(main_ns):
    angle = main_ns["route_angle"]
    for top, side, zone in ((0, 0, 50), (10, 0, 50), (500, 20, 100), (0, 600, 100)):
        values = [angle(s, top, side, zone) for s in range(0, top + side + 300, 7)]
        assert all(0.0 <= v <= 180.0 for v in values)
    assert angle(0, 500, 0, 100) in (0.0, 90.0, 180.0)


def test_rotation_fit_scale_old_calls_are_unchanged_and_boxed_calls_fit(main_ns):
    fit = main_ns["rotation_fit_scale"]
    assert fit(0, 100, 80) == 1.0
    assert fit(90, 100, 80) == pytest.approx(0.80)          # as before (floor)
    assert fit(90, 147, 200, 200, 200) == 1.0               # fits a square exactly
    assert fit(180, 147, 200, 200, 200) == 1.0
    mid = fit(45, 147, 200, 200, 200)
    assert main_ns["ROTATION_MIN_SCALE"] <= mid < 1.0       # shrinks only mid-turn


# -------------------------------------------------- window geometry

def test_window_is_a_fixed_square_with_the_canvas_bottom_centred(pet):
    c = pet.character
    side = max(c.width, c.height)
    assert (pet.width(), pet.height()) == (side, side)
    ox, oy = pet.canvas_origin()
    assert (ox, oy) == ((side - c.width) // 2, side - c.height)


def test_imported_portrait_character_gets_a_square_window(pet, imported):
    assert pet.apply_imported_character(imported)
    c = pet.character
    side = max(c.width, c.height)
    assert (pet.width(), pet.height()) == (side, side)
    assert pet.canvas_origin()[1] == side - c.height


def test_pet_starts_upright_on_the_bottom_edge(pet):
    left, top, right, bottom = pet.get_bounds()
    assert pet.wall_angle == 0.0
    assert pet.y() == bottom
    assert pet.mode == "idle"


def test_switch_off_restores_the_old_geometry_and_behaviour(pet, monkeypatch):
    monkeypatch.setitem(pet.ns, "WALL_WALKING", False)
    c = pet.character
    assert pet.window_size_for(c) == (c.width, c.height)
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    _place(pet, top_len + 50)                                  # on the left edge
    assert pet.wall_target() == 0.0
    assert pet.route_facing(pet.s, 1) == pet.heading_at(pet.s, 1)
    for _ in range(40):
        pet.update_pose()
    assert pet.wall_angle == 0.0
    assert pet.trick_cooldown > 0                              # untouched


# ------------------------------------------------------ walking round

def _record(pet, ticks=4000):
    left, top, right, bottom = pet.get_bounds()
    rec = []
    for _ in range(ticks):
        pet.update_movement()
        rec.append((pet.x(), pet.y(), pet.s, pet.wall_angle, pet.mode))
        assert pet.screen().availableGeometry().contains(pet.geometry())
        if pet.mode == "idle":
            break
    return rec


def test_walking_from_the_floor_to_the_ceiling_turns_smoothly(pet):
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    _walk(pet, corner_bl + 250, -1, 0)
    rec = _record(pet)
    assert rec[-1][4] == "idle", "the trip never finished"

    angles = [r[3] for r in rec]
    zone = pet.turn_zone()
    # start upright; in the middle of each edge the angle is exact
    assert angles[0] == 0.0
    for x, y, s, a, mode in rec:
        if top_len + zone + 5 < s < corner_bl - zone - 5:
            assert abs(a - 90.0) < 1.5, f"wall at s={s:.0f}: {a:.1f}"
        if s < top_len - zone - 5:
            assert abs(a - 180.0) < 1.5, f"ceiling at s={s:.0f}: {a:.1f}"
    assert max(angles) <= 180.0 + 1e-6
    # turns only forward, a little at a time: never a snap
    steps = [b - a for a, b in zip(angles, angles[1:])]
    assert max(steps) <= pet.ns["WALL_TURN_MAX"] + 1e-6
    assert min(steps) >= -1e-6
    # the window glides: never a jump bigger than the walking speed (+rounding)
    jumps = [abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(rec, rec[1:])]
    assert max(jumps) <= 6, f"window jumped {max(jumps)}px in one tick"


def test_walking_back_down_returns_to_upright(pet):
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    _walk(pet, 120, 1, corner_bl + 300)
    rec = _record(pet)
    assert rec[-1][4] == "idle"
    angles = [r[3] for r in rec]
    assert angles[0] == 180.0 and angles[-1] == 0.0
    assert max(b - a for a, b in zip(angles, angles[1:])) <= 1e-6      # only turns back
    assert rec[-1][1] == pet.get_bounds()[3]                           # on the floor


def test_a_settled_pet_does_not_repaint(pet):
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    for s in (50, top_len + 200, corner_bl + 200):                     # all 3 edges
        _place(pet, s)
        pet.update_pose()
        assert pet.update_pose() is False        # no work while standing still


# ------------------------------------------------------ rendering

def test_feet_are_on_the_edge_and_nothing_is_scaled_or_clipped(pet):
    c = pet.character
    pet.facing, pet.facing_scale = 1, 1.0
    _place(pet, _route(pet)[3] + 200)                                  # floor
    base = _paint(pet)
    cw, ch = _opaque_box(base)[2:], None
    flat = _opaque_box(base)
    flat_w, flat_h = flat[2] - flat[0] + 1, flat[3] - flat[1] + 1
    flat_count = _opaque_count(base)
    assert flat[3] == pet.height() - 1                                 # feet on the floor

    for angle, edge in ((90.0, "left"), (180.0, "top")):
        pet.wall_angle = angle
        image = _paint(pet)
        box = _opaque_box(image)
        w, h = box[2] - box[0] + 1, box[3] - box[1] + 1
        if edge == "left":
            assert box[0] == 0, "feet not on the left edge"
            assert (w, h) == (flat_h, flat_w)                          # turned, not resized
        else:
            assert box[1] == 0, "feet not on the top edge"
            assert (w, h) == (flat_w, flat_h)
        assert abs(_opaque_count(image) - flat_count) <= flat_count * 0.01   # same size


def test_mid_turn_never_touches_the_window_border(pet):
    pet.facing, pet.facing_scale = 1, 1.0
    _place(pet, _route(pet)[3] + 200)
    for angle in list(range(5, 90, 10)) + list(range(95, 180, 10)):
        pet.wall_angle = float(angle)
        box = _opaque_box(_paint(pet), threshold=8)
        side = pet.width()
        assert box[0] > 0 or angle in (90,), f"{angle}: clipped on the left"
        assert box[2] < side - 1 or angle in (0,), f"{angle}: clipped on the right"
        assert box[1] > 0 or angle in (180,), f"{angle}: clipped on the top"
        assert box[3] < side - 1 or angle in (0,), f"{angle}: clipped on the bottom"


def test_mirroring_and_frames_are_not_modified_by_turning(pet):
    pet.character.set_state("idle")
    before = pet.character.animator.current_frame().toImage()
    _place(pet, _route(pet)[0] + 200)
    pet.wall_angle = 90.0
    _paint(pet)
    after = pet.character.animator.current_frame().toImage()
    assert before == after                                            # frames untouched


# --------------------------------------------- facing on every edge

@pytest.mark.parametrize("edge, start_of, d, axis, sign", [
    ("floor", "floor", +1, 0, +1),      # moving right along the floor
    ("floor", "floor", -1, 0, -1),      # moving left
    ("wall", "wall", -1, 1, -1),        # moving UP the left wall
    ("wall", "wall", +1, 1, +1),        # moving DOWN the left wall
    ("ceiling", "ceiling", -1, 0, +1),  # moving RIGHT along the ceiling (s falls)
    ("ceiling", "ceiling", +1, 0, -1),  # moving LEFT along the ceiling
])
def test_the_head_leads_the_walk_on_every_edge(pet, edge, start_of, d, axis, sign):
    """The Tiny Cat stand-in has a white head marker on its left. Whatever the
    edge, the marker must be on the side the pet is walking towards."""
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    start = {"floor": corner_bl + 400, "wall": top_len + side_len // 2,
             "ceiling": top_len // 2}[start_of]
    dest = start + d * 120
    _walk(pet, start, d, dest)

    positions = []
    for _ in range(40):
        pet.update_movement()
        positions.append((pet.x(), pet.y()))
        if pet.mode != "wandering":
            break
    moved = (positions[-1][0] - positions[-6][0], positions[-1][1] - positions[-6][1])
    assert math.copysign(1, moved[axis]) == sign and abs(moved[axis]) > 2, \
        f"{edge}: the pet did not move the way the test expects: {moved}"
    assert abs(moved[1 - axis]) <= 1, f"{edge}: moved sideways: {moved}"

    for _ in range(20):                       # let the mirror finish turning
        pet.update_pose()
    marker, body = _white_centroid(_paint(pet))
    along = (marker[axis] - body[axis]) * sign
    assert along > 3, f"{edge}, d={d:+d}: the head is behind the walking direction"


def test_imported_character_faces_its_declared_way_on_the_wall(pet, imported):
    """Run clip is declared 'right'. Walking up the wall the route facing is -1
    (the sprite's own left), so it must be mirrored there and not on the way down."""
    assert pet.apply_imported_character(imported)
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    _walk(pet, top_len + side_len // 2, -1, top_len + 40)
    for _ in range(30):
        pet.update_movement()
    assert pet.character.native_facing == "right"
    assert pet.facing == -1 and pet.facing_scale == -1.0
    assert pet.sprite_faces_right() is True
    _walk(pet, top_len + side_len // 2, +1, corner_bl - 40)
    for _ in range(30):
        pet.update_movement()
    assert pet.facing == +1 and pet.facing_scale == 1.0


# ----------------------------------- dragging, throwing, tricks, switching

def test_dragging_and_throwing_from_the_ceiling_ends_upright_on_the_floor(pet):
    _place(pet, 100)
    assert pet.wall_angle == 180.0
    QTest.mousePress(pet, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
    assert pet.mode == "dragging"
    for _ in range(60):                       # held in the air: turns upright
        pet.update_movement()
    assert pet.wall_angle == 0.0
    pet.move(300, 200)
    pet.velocity_x = 6.0
    QTest.mouseRelease(pet, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
    assert pet.mode == "falling"
    for _ in range(400):
        pet.update_movement()
        assert pet.screen().availableGeometry().contains(pet.geometry())
        if pet.mode == "idle":
            break
    assert pet.mode == "idle"
    assert pet.wall_angle == 0.0 and pet.y() == pet.get_bounds()[3]


def test_turn_back_is_smooth_when_grabbed_on_the_wall(pet):
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    _place(pet, top_len + 200)
    QTest.mousePress(pet, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
    angles = []
    for _ in range(80):
        pet.update_movement()
        angles.append(pet.wall_angle)
    steps = [b - a for a, b in zip([90.0] + angles, angles)]
    assert angles[-1] == 0.0
    assert min(steps) >= -pet.ns["WALL_TURN_MAX"] - 1e-6 and max(steps) <= 1e-6
    QTest.mouseRelease(pet, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))


def test_side_trick_near_the_floor_corner_still_runs_upright(pet):
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    _walk(pet, corner_bl + 80, -1, corner_bl - 200)
    pet.start_trick("side")
    seen = set()
    for _ in range(300):
        pet.update_movement()
        seen.add(pet.mode)
        assert abs(pet.wall_angle) < 3.0
        if pet.mode != "trick":
            break
    assert pet.mode == "wandering" and "trick" in seen
    assert pet.rotation == 0.0


def test_walking_wall_replaces_the_ceiling_hang_trick(pet, monkeypatch):
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    monkeypatch.setattr("random.random", lambda: 0.0)    # "always do the trick"
    for flag, expected in ((True, False), (False, True)):
        monkeypatch.setitem(pet.ns, "WALL_WALKING", flag)
        pet.trick_cooldown = 0
        pet.edge_ready = {"right": True, "left": True, "top": True}
        pet.mode = "wandering"
        pet.s = float(top_len + 100)                       # climbing, near the top
        pet.direction = -1
        pet.dest_s = 0.0
        assert pet.check_edge_trick() is expected
        pet.cancel_trick()
        pet.mode = "wandering"


def test_switching_character_on_the_wall_keeps_everything_on_screen(pet, imported):
    top_len, side_len, bottom_len, corner_bl = _route(pet)
    _walk(pet, top_len + side_len // 2, -1, top_len + 50)
    for _ in range(20):
        pet.update_movement()
    assert pet.apply_imported_character(imported)
    assert (pet.width(), pet.height()) == (200, 200)
    for _ in range(200):
        pet.update_movement()
        assert pet.screen().availableGeometry().contains(pet.geometry())
    assert 0.0 <= pet.wall_angle <= 180.0
    assert pet.errors == []
