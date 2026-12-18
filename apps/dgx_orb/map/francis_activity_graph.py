"""A projected, read-only branch of the Orb. Each link denotes membership only."""

import math

import francis_lanes as lanes
import francis_map_activity as strip


KEY = strip.KEY
PARENTS = {KEY: "francis", **dict.fromkeys(lanes.KEYS.values(), KEY)}
# Place this branch in its own stable world slots. Use the host camera and its
# actual hit map in every frame, including growth, travel, zoom and pan.
SLOTS = {
    KEY: (0.0, -0.39, 0.0),
    lanes.KEYS["reply"]: (-0.55, -0.63, 0.26),
    lanes.KEYS["warmup"]: (-0.72, -0.25, -0.19),
    lanes.KEYS["model"]: (-0.58, 0.18, 0.39),
    lanes.KEYS["review"]: (0.46, -0.7, -0.34),
    lanes.KEYS["prediction"]: (0.75, -0.21, 0.23),
    lanes.KEYS["business"]: (0.56, 0.33, -0.42),
}
SKY = (0.46, 0.79, 1.0)
SEA = (0.38, 0.94, 0.77)
AMBER = (1.0, 0.74, 0.47)
DUSK = (0.59, 0.67, 0.76)
INK = (0.041, 0.062, 0.089)


def member(n):
    return n.key in PARENTS and n.parent == PARENTS[n.key] and n.source is None


def place(world, branches):
    # Only place points the host already projected. Never create an orphan.
    if KEY not in world or (KEY, False) not in branches.get("francis", ()):
        return
    world[KEY] = SLOTS[KEY]
    for key, capability in branches.get(KEY, ()):
        if not capability and key in world and key in SLOTS:
            world[key] = SLOTS[key]


def tint(code):
    if code == "LIVE":
        return SEA
    if code == "STALE":
        return AMBER
    return DUSK


def glyph(c, lane, x, y, r, color, alpha=1.0):
    """Small, stroke-weight matched signs with no font dependency."""
    c.save()
    c.translate(x, y)
    c.scale(r / 10, r / 10)
    c.set_line_width(1.6)
    c.set_line_cap(1)
    c.set_line_join(1)
    c.set_source_rgba(*color, alpha)

    def path(*points):
        c.move_to(*points[0])
        for point in points[1:]:
            c.line_to(*point)

    def ring(a, b, r):
        c.new_sub_path()
        c.arc(a, b, r, 0, math.tau)

    if lane == "reply":
        path((-7, 5), (-7, 8), (-2, 5), (5, 5))
        c.curve_to(9, 5, 9, -6, 5, -6)
        c.line_to(-5, -6)
        c.curve_to(-9, -6, -9, 4, -7, 5)
        path((-4, -1), (4, -1))
        path((-4, 2), (0, 2))
    elif lane == "warmup":
        path((-8, -4), (0, -8), (8, -4), (0, 0), (-8, -4))
        for base in (0, 4):
            path((-8, base), (0, base + 4), (8, base))
    elif lane == "model":
        ring(-3, 0, 5.8)
        ring(3, 0, 5.8)
    elif lane == "review":
        ring(0, 0, 8)
        path((-4, 0), (-1, 3), (4, -3))
    elif lane == "prediction":
        path((-8, 5), (-3, -1), (1, 2), (7, -6))
        path((2, -6), (7, -6), (7, -1))
    elif lane == "business":
        c.rectangle(-8, -4, 16, 11)
        path((-3, -4), (-3, -7), (3, -7), (3, -4))
        path((-8, 0), (8, 0))
        path((0, 0), (0, 2))
    else:
        for a, b in ((-7, -4), (7, -4), (0, 8)):
            ring(a, b, 2)
            path((0, 0), (a * 0.72, b * 0.72))
        ring(0, 0, 2)
    c.stroke()
    c.restore()


def _line(c, a, b, color, width, opacity):
    c.set_source_rgba(*color, opacity)
    c.set_line_width(width)
    c.move_to(*a[:2])
    c.line_to(*b[:2])
    c.stroke()


def _light(c, pos, color, radius, alpha, fill=True, width=1.0):
    c.set_source_rgba(*color, alpha)
    c.arc(*pos[:2], radius, 0, math.tau)
    if fill:
        c.fill()
    else:
        c.set_line_width(width)
        c.stroke()


def _boxes(w, h, positions, selected, barriers, urgent=()):
    """Place callouts by the projected anchors. Leave covered points unlabeled."""
    blocked = list(barriers)
    if w >= 1040:
        blocked.append((w - 403, max(150, h // 2 - 176) - 10, w, max(150, h // 2 - 176) + 379))
    if w >= 1440:
        blocked.append((0, 118, 355, h - 75))
    covers = tuple(blocked)
    for x, y, _ in positions.values():
        blocked.append((x - 14, y - 14, x + 14, y + 14))
    result = {}
    for key in sorted(positions, key=lambda k: (k != selected, k not in urgent, k != KEY, k)):
        x, y, _ = positions[key]
        if not 0 <= x < w or not 0 <= y < h or any(a <= x <= d and b <= y <= e for a, b, d, e in covers):
            continue
        compact = key not in urgent and key not in (KEY, selected)
        width = (136 if key == lanes.KEYS["warmup"] else 112) if compact else (168 if w >= 1230 else 137)
        height = 32 if compact else 44
        # Prefer an outward label, then progressively try higher and lower
        # rows. No coordinate in the graph is moved to make a label fit.
        for shift in (0, -26, 26, -52, 52, -78, 78, -104, 104, -130, 130, -156, 156):
            for left in (x < w / 2, x >= w / 2):
                ax = x - 24 - width if left else x + 24
                ay = y - height / 2 + shift
                bx, by = ax + width, ay + height
                if ax < 10 or bx > w - 10 or ay < 78 or by > h - 78:
                    continue
                if any(ax < d + 5 and a < bx + 5 and ay < e + 5 and b < by + 5 for a, b, d, e in blocked):
                    continue
                result[key] = (ax, ay, width, height)
                blocked.append((ax, ay, bx, by))
                break
            else:
                continue
            break
    return result


def _label(c, ui, node, box, chosen, color, opacity):
    x, y, w, h = box
    lane = lanes.lane_for(node.key)
    ui.rect(c, box, 11)
    c.set_source_rgba(*INK, 0.94 * opacity)
    c.fill_preserve()
    c.set_source_rgba(*color, (0.93 if chosen else 0.4) * opacity)
    c.set_line_width(1.4 if chosen else 1)
    c.stroke()
    glyph(c, lane, x + 18, y + h / 2, 10, color, opacity)
    if h < 40:
        ui.label(c, x + 34, y + h / 2 + 4.5, lanes.TITLES[lane], 12.5, color, True, limit=w - 40)
        return
    ui.label(c, x + 35, y + 18, lanes.TITLES[lane], 12.5, ui.MIST, True, limit=w - 41)
    ui.label(c, x + 35, y + 34, node.detail, 11, color, limit=w - 41)


def shade(c, w, h, xy):
    c.save()
    c.set_operator(5)  # cairo.OPERATOR_ATOP
    c.rectangle(0, 120, w, max(1, h - 195))
    c.clip()
    c.rectangle(0, 0, w, h)
    if "francis" in xy:
        c.new_sub_path()
        c.arc_negative(*xy["francis"][:2], 43, math.tau, 0)
    c.set_source_rgba(*INK, 0.64)
    c.fill()
    c.restore()


def draw(c, w, h, ordered, xy, selected, alpha, blocked, ui, *, overlay=False):
    """Overlay the same snapshot used by Cairo and GPU. Return true in focused view."""
    if KEY not in xy:
        return False
    group = {n.key: n for n in ordered if n.key in xy and member(n) and alpha.get(n.key, 1) > 0.11}
    if KEY not in group:
        return False
    focused = selected in group
    coords = {k: xy[k] for k in group}
    colors = {
        k: SEA if n.kind == "live" else AMBER if n.kind == "stale" else SKY if k == KEY or k == selected else DUSK
        for k, n in group.items()
    }
    if any(n.kind == "live" for n in group.values()):
        colors[KEY] = SEA
    c.save()
    try:
        c.set_line_cap(1)
        if focused and not overlay:
            shade(c, w, h, xy)
        c.save()
        if "francis" in xy:
            c.rectangle(0, 0, w, h)
            c.new_sub_path()
            c.arc(*xy["francis"][:2], 35, 0, math.tau)
            c.set_fill_rule(1)  # Even-odd clipping keeps branch lighting off the Orb.
            c.clip()
        for key, n in group.items():
            if n.parent not in xy or (n.parent != "francis" and n.parent not in group):
                continue
            active = colors[key] == SEA
            if not focused and not active:
                continue
            strength = min(alpha.get(key, 1), alpha.get(n.parent, 1))
            a, b = xy[n.parent], xy[key]
            emphasis = active or key in (selected, KEY)
            if emphasis:
                _line(c, a, b, colors[key], 6, 0.085 * strength)
                _line(c, a, b, colors[key], 3, 0.16 * strength)
            _line(c, a, b, colors[key], 1.25 if emphasis else 1, (0.85 if emphasis else 0.48) * strength)
        c.restore()
        for key, n in group.items():
            point = xy[key]
            color = colors[key]
            opacity = alpha.get(key, 1)
            active = color == SEA
            if focused or active or key == KEY or color == AMBER:
                radius = 10 if key == KEY else 8 if active or key == selected else 6
                if active or key in (selected, KEY):
                    _light(c, point, color, radius + 8, 0.07 * opacity)
                    _light(c, point, color, radius + 4, 0.13 * opacity)
                _light(c, point, INK, radius, 0.94 * opacity)
                _light(c, point, color, radius, 0.94 * opacity, False, 1.6)
                _light(c, point, color, radius * 0.52, 0.99 * opacity)
                if key == selected:
                    _light(c, point, ui.MIST, radius + 4, 0.93 * opacity, False)
        if focused or overlay:
            active_keys = {k for k, n in group.items() if n.kind == "live"}
            if not focused and not active_keys:
                return False
            boxes = _boxes(w, h, coords, selected, blocked, active_keys)
            if not focused:
                boxes = {k: v for k, v in boxes.items() if k in active_keys}
            for key, (x, y, ww, hh) in boxes.items():
                pos = xy[key]
                end = (x + ww if x < pos[0] else x, y + hh / 2)
                _line(c, pos, end, colors[key], 1, 0.54 * alpha.get(key, 1))
            for key, box in boxes.items():
                _label(c, ui, group[key], box, key == selected, colors[key], alpha.get(key, 1))
        return focused
    finally:
        c.restore()
