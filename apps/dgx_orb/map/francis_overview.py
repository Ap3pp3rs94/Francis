"""Two projected satellites and a live view of observed graph changes.

The snapshot worker compares complete relationships independent of camera and
selection. Only the UI thread projects the resulting small sets of endpoints.
"""

from dataclasses import dataclass
import math
import time

import francis_work_map as work

ACTIVITY = work.KEY
JOURNAL = "francis-life"
MOONS = (ACTIVITY, JOURNAL)
ORBITS_PER_TURN = 2
MOON = (0.77, 0.72, 1)
SEA, SKY, AMBER = work.graph.SEA, work.graph.SKY, work.graph.AMBER
FRESH = 6
MAX_SEEN = 65536


class World(dict):
    """Keep moving endpoints out of the static GPU buffer. Both renderers project them below."""

    def get(self, key, default=None):
        # The host's Bring to front control requests an aim vector. Aim
        # at the top of the orbit, independently of the retained mesh.
        if key in MOONS:
            yaw = 0.23 + MOONS.index(key) * math.pi / ORBITS_PER_TURN
            return (-math.sin(yaw), 0, math.cos(yaw))
        return super().get(key, default)


def fixed(world):
    if "francis" not in world or not all(key in world for key in MOONS):
        return world
    result = World(world)
    for key in MOONS:
        del result[key]
    return result


def emerging(interpolate, world, growth):
    positions = interpolate(world, growth)
    if isinstance(world, World) and not isinstance(positions, World):
        return World(positions)
    return positions


def orbit(world, out, w, h, angle):
    if isinstance(world, World) and "francis" in out:
        # Use the same paused rotation phase as the globe. Integer turns
        # keep projection continuous at the map's full rotation boundary.
        cx, cy, depth = out["francis"]
        r = min(135, max(78, min(w, h) * 0.136))
        phase = angle * ORBITS_PER_TURN - math.pi / 2
        dx, dy = r * math.cos(phase), r * 0.84 * math.sin(phase)
        for key, side in zip(MOONS, (1, -1)):
            out[key] = (cx + side * dx, cy + side * dy, depth)
    return out


@dataclass(frozen=True)
class Edge:
    a: str
    b: str
    title: str
    detail: str
    kind: str = "branch"
    since: float = 0.0


def _short(text):
    return " ".join(text.split())[:48]


class Connections:
    def __init__(self):
        self._seen = set()
        self._ready = False
        self._signals_ready = False
        self._bundle = (None, (), ())

    def observe(self, nodes, relationships, now):
        """One call per source snapshot, including when the map is closed."""
        stamp, _, previous = self._bundle
        if stamp is not None and now < stamp:
            return
        by_key = {n.key: n for n in nodes}
        if not nodes or len(by_key) != len(nodes) or "francis" not in by_key:
            self._bundle = (None, (), ())
            self._ready = self._signals_ready = False
            return
        active, new, present = [], [], set()
        graph = getattr(by_key["francis"], "connections", None)
        signals = getattr(graph, "signals", None)
        ready = self._ready and stamp is not None and now - stamp <= FRESH

        def observe(a, b, kind, detail, eligible):
            key = (a, b, kind)
            present.add(key)
            if key in self._seen or not eligible or not ready:
                return
            new.append(Edge(a, b, _short(by_key[a].title) + " ↔ " + _short(by_key[b].title), detail, kind, now))

        for n in relationships:
            parent = by_key.get(n.parent)
            if not parent or "stale" in (parent.kind, n.kind):
                continue
            ref = getattr(n, "source", None)
            source = getattr(ref, "kind", "")
            if (n.kind == "live" and source in ("board_task", "hermes_session", "hermes_specialist")) or (
                n.kind == "handoff" and source == "hermes_handoff"
            ):
                active.append(Edge(n.parent, n.key, _short(parent.title), _short(n.title)))
            structural = n.kind.startswith(("cap-", "structure"))
            brief = n.parent == JOURNAL and n.kind == "receipt"
            if structural or ref or brief:
                # An old record returning to a bounded query is not a new event.
                recent = not structural and isinstance(n.epoch, (float, int)) and 0 <= time.time() - n.epoch <= FRESH
                observe(
                    n.parent,
                    n.key,
                    "branch",
                    "Private brief" if brief else "Structure" if structural else "Source record",
                    structural or recent,
                )
        for link in getattr(graph, "links", ()):
            if link.a in by_key and link.b in by_key and link.fresh:
                observe(link.a, link.b, "link", "Declared" if link.declared_by else "Shared topic", True)
        complete = signals is not None and not signals.partial
        if complete:
            for link in signals.links:
                if link.a in by_key and link.b in by_key:
                    observe(link.a, link.b, "signal", link.kind, self._signals_ready)
        self._signals_ready = complete
        self._ready = True
        self._seen.update(present)
        if len(self._seen) > MAX_SEEN:
            self._seen = present
            self._ready = False
        new.extend(edge for edge in previous if now - edge.since < FRESH and (edge.a, edge.b, edge.kind) in present)
        self._bundle = now, tuple(active), tuple(new[:24])

    def read(self, now):
        stamp, active, new = self._bundle
        if stamp is None or not 0 <= now - stamp <= FRESH:
            return (), (), True
        return active, tuple(edge for edge in new if 0 <= now - edge.since < FRESH), False


def reading(connections, rows, current, now):
    active, additions, late = connections.read(now)
    working = [
        Edge(ACTIVITY, work.lanes.KEYS[r["lane"]], work.lanes.TITLES[r["lane"]], work.lanes._label(r)) for r in rows
    ]
    if current and current.stage:
        working.append(Edge("francis", ACTIVITY, "Code update", current.stage))
    if current and current.signals[1]:
        working.append(Edge("francis", JOURNAL, "Life journal", current.task or current.phase.capitalize()))
    return (*working, *active), additions, late


def rect(w, h, selected=False):
    # Reserve Hive, its optional briefing, and the full trace/control stack.
    top = (118 if w >= 1680 else 142 if w >= 1060 else 173) + 392 + 12
    if not selected and w >= 1440 and top + 210 <= h - 81:
        top += 222
    room = h - top - (396 if selected else 85)
    if w >= 1060 and room >= 122:
        return (30, top, 312, min(188, room))
    return None


def panel(c, ui, box, reading, stale, current):
    active, additions, late = reading
    x, y, w, h = box
    c.save()
    try:
        ui.glass(c, box, panel=True)
        c.rectangle(x + 10, y + 7, w - 20, h - 14)
        c.clip()

        def text(left, baseline, value, tone, size=12, bold=False):
            ui.label(c, x + left, y + baseline, value, size, tone, bold, limit=w - left - 14)

        text(16, 26, "Connections", ui.MIST, 15, True)
        total = len(active) + len(additions)
        text(
            w - 125,
            25,
            f"{len(active)} active   {len(additions)} new"
            if total
            else "Quiet"
            if not late and not stale
            else "Partial feed",
            ui.SILVER,
            11,
            True,
        )
        ui.ink(c, ui.SILVER, 0.21)
        c.set_line_width(1)
        ui.line(c, (x + 16, y + 38), (x + w - 16, y + 38))
        slots = (h - 77) // 39
        pairs = [(edge, False) for edge in active] + [(edge, True) for edge in additions]
        if additions and len(active) >= slots:
            pairs[slots - 1] = (additions[0], True)
        for index, (edge, new) in enumerate(pairs[:slots]):
            base = 57 + index * 39
            color = AMBER if new else SEA
            c.set_source_rgb(*color)
            c.arc(x + 20, y + base - 4, 3.2, 0, math.tau)
            c.fill()
            text(32, base, edge.title, ui.MIST, 12.5, True)
            text(32, base + 16, ("New · " if new else "") + edge.detail, color)
        if not pairs:
            text(16, 63, "Waiting for a fresh reading" if stale or late else "No active connections", ui.SILVER, 13)
            text(16, 85, "Active paths", SEA, 12, True)
            text(119, 85, "New links", AMBER, 12, True)
            if current and current.result and h >= 148:
                text(16, 113, current.result, ui.SILVER, 11)
        if current and current.installed == current.pushed and current.installed:
            revision = "Orb + main  " + current.installed
        elif current:
            revision = "  ".join(
                f"{name} {value[:7]}" for name, value in (("Orb", current.installed), ("main", current.pushed)) if value
            )
        else:
            revision = ""
        status = current and current.status
        footer = (
            status
            if status and status not in ("GitHub confirmed", "Install verified")
            else revision or status or "Select a node for details"
        )
        text(16, h - 14, footer, ui.SILVER, 11, True)
    finally:
        c.restore()


def _path(c, a, b, kind):
    x, y = a
    dx, dy = b[0] - x, b[1] - y
    c.move_to(x, y)
    if kind == "branch":
        c.line_to(*b)
        return
    length = max(1, math.hypot(dx, dy))
    if kind == "signal":
        bend = min(0.115, 37 / length)
        mx, my = x + dx / 2 - dy * bend, y + dy / 2 + dx * bend
        c.curve_to(x + dx / 6 - dy * bend * 2 / 3, y + dy / 6 + dx * bend * 2 / 3, mx - dx / 6, my - dy / 6, mx, my)
        c.curve_to(mx + dx / 6, my + dy / 6, b[0] - dx / 6 - dy * bend * 2 / 3, b[1] - dy / 6 + dx * bend * 2 / 3, *b)
    else:
        bend = min(0.16, 54 / length)
        mid = (x + dx / 2 - dy * bend, y + dy / 2 + dx * bend)
        c.curve_to(*mid, *mid, *b)


def _wire(c, a, b, kind, color, alpha):
    if not a or not b or math.dist(a, b) < 2:
        return
    for width, strength in ((5, 0.14), (1.65, 0.91)):
        c.set_source_rgba(*color, alpha * strength)
        c.set_line_width(width)
        _path(c, a, b, kind)
        c.stroke()


def draw(c, w, h, frame, shift, point, reading, selected, now):
    """Never bridge a hidden endpoint or use screen coordinates from another frame."""
    active, additions, _ = reading

    def pos(key):
        return point(frame, key, shift, w, h)

    core = pos("francis")
    c.save()
    try:
        c.rectangle(0, 120, w, max(0, h - 195))
        c.clip()
        if core:
            c.new_sub_path()
            c.rectangle(0, 0, w, h)
            c.new_sub_path()
            c.arc_negative(*core, 36, math.tau, 0)
            c.clip()
        activity, journal = pos(ACTIVITY), pos(JOURNAL)
        if core and activity and journal:
            radius = math.hypot(activity[0] - core[0], (activity[1] - core[1]) / 0.84)
            if radius > 1:
                c.save()
                c.translate(*core)
                c.scale(1, 0.84)
                c.arc(0, 0, radius, 0, math.tau)
                c.set_source_rgba(*SKY, 0.26)
                c.set_line_width(1)
                c.stroke()
                c.restore()
            for key in work.lanes.KEYS.values():
                _wire(c, activity, pos(key), "branch", SKY, 0.16)
            _wire(c, core, activity, "branch", SKY, 0.34)
            _wire(c, core, journal, "branch", MOON, 0.34)
        for edge in additions:
            a, b = pos(edge.a), pos(edge.b)
            if a and b:
                alpha = min(1, (FRESH - (now - edge.since)) * 2)
                _wire(c, a, b, edge.kind, AMBER, alpha)
                for p in (a, b):
                    c.arc(*p, 8, 0, math.tau)
                    c.set_source_rgba(*AMBER, alpha)
                    c.set_line_width(1.6)
                    c.stroke()
        for edge in active:
            a, b = pos(edge.a), pos(edge.b)
            if a and b:
                _wire(c, a, b, edge.kind, SEA, 1)
                c.arc(*b, 5, 0, math.tau)
                c.set_source_rgb(*SEA)
                c.fill()
    finally:
        c.restore()


def brief_links(c, w, h, frame, shift, point, briefs):
    a = point(frame, JOURNAL, shift, w, h)
    if not a:
        return
    c.save()
    try:
        c.rectangle(0, 120, w, max(0, h - 195))
        c.clip()
        for key, _, _, _, _ in briefs:
            b = point(frame, key, shift, w, h)
            if b:
                _wire(c, a, b, "branch", MOON, 0.56)
                c.arc(*b, 6, 0, math.tau)
                c.set_source_rgba(*MOON, 0.8)
                c.set_line_width(1)
                c.stroke()
    finally:
        c.restore()


def moons(c, w, h, frame, shift, point, active, selected):
    c.save()
    try:
        for key, color in ((ACTIVITY, SKY), (JOURNAL, MOON)):
            p = point(frame, key, shift, w, h)
            if not p or not 138 < p[1] < h - 92:
                continue
            busy = any(key in (e.a, e.b) for e in active)
            tone = SEA if busy else color
            c.arc(*p, 15 if key == selected else 13, 0, math.tau)
            c.set_source_rgb(*work.graph.INK)
            c.fill_preserve()
            c.set_source_rgba(*tone, 1 if busy or key == selected else 0.93)
            c.set_line_width(2.25 if busy else 1.3)
            c.stroke()
            if key == ACTIVITY:
                work.graph.glyph(c, None, *p, 9, tone)
            else:
                x, y = p
                c.set_line_width(1.4)
                c.rectangle(x - 5, y - 6, 10, 12)
                c.move_to(x - 2, y - 6)
                c.line_to(x - 2, y + 6)
                c.move_to(x, y - 2)
                c.line_to(x + 3, y - 2)
                c.stroke()
    finally:
        c.restore()


class Motion:
    """One small shift per observed change. Holding a phase never produces another start."""

    def __init__(self):
        self._state = {}

    def sample(self, reading, now):
        active, new, _ = reading
        state = {}
        for edge in active:
            key = edge.a, edge.b
            angle = {"jobs": math.pi, "runtime": -math.pi / 2, "atom": 0}.get(
                edge.a, 1.65 if edge.b == JOURNAL else -1.65
            )
            if edge.b in work.graph.SLOTS:
                x, y, _ = work.graph.SLOTS[edge.b]
                angle = math.atan2(y, x)
            last = self._state.get(key)
            stamp = last[1] if last and last[0] == edge.detail else now if last else None
            state[key] = (edge.detail, stamp, angle)
        self._state = state
        marks = [
            (angle, SEA, 0 if stamp is None else max(0, 1 - (now - stamp) / 0.48)) for _, stamp, angle in state.values()
        ]
        if new and now - new[0].since < 0.65:
            marks.append((math.pi, AMBER, 1 - (now - new[0].since) / 0.65))
        return marks

    def draw(self, c, w, h, reading, now):
        for angle, color, energy in self.sample(reading, now):
            c.save()
            c.translate(w / 2, h / 2)
            c.rotate(angle)
            c.set_line_width(1.8 + energy)
            c.set_source_rgba(*color, 0.85)
            c.arc(0, 0, 34 + 4 * energy, -0.23 - 0.12 * energy, 0.23 + 0.12 * energy)
            c.stroke()
            c.restore()
