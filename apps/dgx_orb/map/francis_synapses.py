"""Light follows a visible selection. A live transition briefly lights its own branch."""

from dataclasses import replace
import math
import sys
import time

import francis_chat_state
import francis_compact_hook as compact_hook
import francis_focus
import francis_wake
import francis_work_map as work

_AQUA = (0.29, 0.94, 1.0)
_WHITE = (0.91, 1.0, 1.0)
_SOURCES = {
    "board_task": "task",
    "hermes_skill": "skills",
    "hermes_session": "sessions",
    "scheduled_run": "schedule",
    "capability_catalog": "capabilities",
    "francis_structure": "system",
    "native_status": "system",
}


def _category(node):
    if node.kind == "stale":
        return None
    if work.graph.member(node):
        return work.lanes.lane_for(node.key) or "activity"
    if node.key in work.graph.PARENTS:
        return None
    if node.key == "jobs":
        return "board"
    if node.key in ("desktop", "runtime", "architecture"):
        return "system"
    if node.kind.startswith("cap-"):
        return "capabilities"
    ref = node.source
    if ref is None:
        return "map"
    try:
        ref.validate()
    except ValueError:
        return None
    if ref.kind == "board_task" and node.title == "Blocked":
        return "blocked"
    return _SOURCES.get(ref.kind, "map")


def _point(frame, key, shift, w, h):
    if not key or key not in frame.get("hit_keys", ()):
        return None
    pos = frame.get("xy", {}).get(key)
    if pos is not None:
        x, y = pos[0] + shift[0], pos[1] + shift[1]
        if 0 <= x < w and 0 <= y < h:
            return x, y
    return None


def selection(frame, selected, shift, w, h):
    """Do not follow the attention cursor, a pending click or a fading point."""
    key = frame.get("key")
    if not selected or not key or len(key) < 9 or key[7] or key[1:3] != (w, h):
        return None
    shown = key[4][0] if isinstance(key[4], tuple) and key[4] else key[4]
    if shown != selected or not (point := _point(frame, selected, shift, w, h)):
        return None
    matches = [node for node in frame.get("nodes", ()) if node.key == selected]
    if len(matches) == 1 and (category := _category(matches[0])):
        return category, point
    return None


class Signals:
    """At most one short discharge per lane, aged from the source event, never from a repaint."""

    def __init__(self):
        self._starts = {}

    def sample(self, rows, trail, now):
        starts, strengths = {}, {}
        for row in rows:
            lane = row["lane"]
            identity = (row["phase"], row["engine"], row.get("focus"), row.get("ref"))
            age = trail[-1]["age"] if lane == "reply" and trail else row["age"]
            if not 0 <= age <= 150:
                continue
            start = now - age
            prior = self._starts.get(lane)
            if prior and prior[0] == identity:
                # Ignore refreshes of an unchanged live slot. A repeated
                # repaint or heartbeat can never restart its fade.
                start = min(start, prior[1])
            starts[lane] = identity, start
            energy = 1 - (now - start) / 0.60
            if energy > 0:
                strengths[lane] = min(1, energy)
        self._starts = starts
        return strengths


class SourceStarts:
    """A new live turn or running job can also appear outside the six activity lanes."""

    def __init__(self):
        self.seen = None
        self.active = {}

    def points(self, frame, shift, w, h, now, wall):
        # The host samples these sources every two seconds. A new camera
        # angle, a fresh task heartbeat and reopening the map aren't starts.
        seen = set()
        for node in frame.get("nodes", ()):
            if node.kind != "live" or not node.source:
                continue
            kind = node.source.kind
            if kind not in ("hermes_session", "board_task"):
                continue
            key = (node.key, node.epoch if kind == "hermes_session" else None)
            seen.add(key)
            if self.seen is not None and key not in self.seen and 0 <= wall - node.epoch <= 3:
                self.active[key] = now
        self.seen = seen
        self.active = {k: stamp for k, stamp in self.active.items() if k in seen and 0 <= now - stamp < 0.6}
        return [
            (*point, 1 - (now - stamp) / 0.6)
            for (key, _), stamp in self.active.items()
            if (point := _point(frame, key, shift, w, h))
        ]


def _bloom(c, x, y, size, color, power):
    import cairo

    light = cairo.RadialGradient(x, y, 0, x, y, size)
    for stop, rgb, strength in ((0, _WHITE, 1), (0.12, color, 0.94), (0.39, color, 0.40), (1, color, 0)):
        light.add_color_stop_rgba(stop, *rgb, strength * power)
    c.set_source(light)
    c.arc(x, y, size, 0, math.tau)
    c.fill()


def _crescent(c, radius, span, color, power):
    """A tapered reflection in the folds, with a bright inner edge."""
    x, y = radius * math.cos(span), radius * math.sin(span)
    bow = (radius - x) * 4 / 3 + x
    c.move_to(x, -y)
    c.curve_to(bow + 1.7, -0.39 * y, bow + 1.7, 0.39 * y, x, y)
    c.curve_to(bow - 1.7, 0.39 * y, bow - 1.7, -0.39 * y, x, -y)
    c.set_source_rgba(*color, power)
    c.fill()


def _wire(c, a, b, power, cut=0):
    length = math.dist(a, b)
    if length <= cut + 10:
        return
    dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    for width, color, opacity in ((7, work.graph.SEA, 0.30), (2.75, _WHITE, 0.96)):
        c.set_line_width(width)
        c.set_source_rgba(*color, opacity * power)
        c.move_to(a[0] + cut * dx, a[1] + cut * dy)
        c.line_to(b[0] - 8 * dx, b[1] - 8 * dy)
        c.stroke()


def _spark(c, x, y, power):
    _bloom(c, x, y, 16, work.graph.SEA, power * 0.90)
    _bloom(c, x, y, 6, _WHITE, power)


def _chat_mark(c, x, y, working):
    """The same speech bubble in compact and Map views. Only a verified step is green."""
    color = work.graph.SEA if working else work.graph.SKY
    c.save()
    try:
        work.graph._light(c, (x, y), work.graph.INK, 11.5, 0.98)
        work.graph._light(c, (x, y), color, 11.5, 0.82, False, 1)
        work.graph.glyph(c, "reply", x, y, 8, color)
    finally:
        c.restore()


def fire(c, frame, shift, w, h, strengths):
    """All points on a membership link respond together. No implied direction or flow."""
    points = []
    if not strengths:
        return points
    hub = _point(frame, work.KEY, shift, w, h)
    if not hub:
        return points
    c.save()
    try:
        c.rectangle(0, 120, w, max(0, h - 195))
        c.clip()
        for lane, power in strengths.items():
            endpoint = _point(frame, work.lanes.KEYS[lane], shift, w, h)
            if endpoint:
                _wire(c, hub, endpoint, power)
                points.append((*endpoint, power))
        if points:
            power = max(p[2] for p in points)
            points.append((*hub, power))
            center = _point(frame, "francis", shift, w, h)
            if center and math.dist(center, hub) > 45:
                _wire(c, center, hub, power, 32)
                factor = 32 / math.dist(center, hub)
                points.append(
                    (center[0] + (hub[0] - center[0]) * factor, center[1] + (hub[1] - center[1]) * factor, power)
                )
    finally:
        c.restore()
    return points


class Gaze:
    angle = None
    last = None

    def draw(self, c, center, point, now):
        if not center or not point or math.dist(center, point) < 43:
            self.angle = None
            return
        angle = math.atan2(point[1] - center[1], point[0] - center[0])
        if self.angle is None or now - self.last > 0.65:
            self.angle = angle
        else:
            # Shortest arc, including across the -pi/pi seam.
            self.angle += math.remainder(angle - self.angle, math.tau) * (1 - math.exp(-16 * (now - self.last)))
        self.last = now
        c.save()
        try:
            c.translate(*center)
            c.rotate(self.angle)
            _bloom(c, 22, 0, 14, _AQUA, 0.52)
            _bloom(c, 32, 0, 9, work.graph.SKY, 0.84)
            _crescent(c, 32, 0.54, _AQUA, 0.87)
            _bloom(c, 32, 0, 4, _WHITE, 0.92)
        finally:
            c.restore()


class Feed(work.Feed):
    def __init__(self):
        super().__init__()
        self.focus = (None, None)
        self.gaze = Gaze()
        self.signals = Signals()
        self.sources = SourceStarts()
        self._spots = ()
        self.sampler = francis_wake.Sampler()
        self._presented = self._lit = False
        self._chat = "quiet"

    def enable(self):
        self.overlay = True
        compact_hook.enable(self)
        self.sampler.enable(self)
        francis_chat_state.observe(self)
        if glib := sys.modules.get("gi.repository.GLib"):
            francis_focus.channel.attach(self, glib)

    def _visible(self, now):
        if self.overlay:
            self.sampler.visible(self, now)
        else:
            super()._visible(now)

    def changed(self):
        # A paused scene still gets damage for real activity changes.
        if self._timer and (gtk := sys.modules.get("gi.repository.Gtk")):
            for window in gtk.Window.list_toplevels():
                if window.get_title() == "Francis Orb — Linux Overlay" and window.get_mapped():
                    self._pulse(window)
                    break
        return False

    def chat_state(self, state):
        if state not in ("focused", "sending"):
            state = "quiet"
        if state == self._chat:
            return
        self._chat = state
        if gtk := sys.modules.get("gi.repository.Gtk"):
            for window in gtk.Window.list_toplevels():
                if window.get_title() == "Francis Orb — Linux Overlay" and window.get_mapped():
                    if window.get_allocated_width() == window.get_allocated_height() == 108:
                        window.queue_draw()
                    elif self._timer and self._area:
                        window.queue_draw_area(*self._area)
                        self._pulse(window)
                    break

    def _signals(self):
        rows, trail, _ = self._current()
        return rows, self.signals.sample(rows, trail, time.monotonic())

    def compact(self, cr, width, height):
        if self.focus[1] or self.sources.seen is not None:
            self._leave()
        rows, strengths = self._signals()
        replying = any(row["lane"] == "reply" for row in rows)
        if self._chat != "quiet" or replying:
            _chat_mark(cr, width / 2 + 24, height / 2 + 25, replying)
        for row in rows:
            lane = row["lane"]
            x, y, _ = work.graph.SLOTS[work.lanes.KEYS[lane]]
            radius = 25 / math.hypot(x, y)
            pos = width / 2 + x * radius, height / 2 + y * radius
            _bloom(cr, *pos, 5, work.graph.SEA, 0.95)
            if lane in strengths:
                _spark(cr, *pos, strengths[lane])

    def present(self, c, w, h, frame, shift, selected, ui, node):
        self._presented = True
        aim = selection(frame, selected, shift, w, h)
        self.focus = (frame["key"][0], aim[0]) if aim else (None, None)
        rows, strengths = self._signals()
        points = fire(c, frame, shift, w, h, strengths)
        self._lit = bool(points)
        starts = self.sources.points(frame, shift, w, h, time.monotonic(), time.time())
        self._spots = [(int(x) - 17, int(y) - 17, 35, 35) for x, y, _ in starts]
        points.extend(starts)
        super().present(c, w, h, frame, shift, selected, ui, node)
        # Keep the transient wire below text and only brighten existing junctions.
        if points:
            c.save()
            try:
                c.rectangle(0, 120, w, max(0, h - 195))
                c.clip()
                for x, y, power in points:
                    _spark(c, x, y, power)
            finally:
                c.restore()
        center = _point(frame, "francis", shift, w, h)
        chat = None
        if self._chat != "quiet":
            chat = _point(frame, work.lanes.KEYS["reply"], shift, w, h)
            if chat and 145 < chat[1] < h - 95 and not any(row["lane"] == "reply" for row in rows):
                _chat_mark(c, *chat, False)
        self.gaze.draw(c, center, aim[1] if aim else chat, time.monotonic())

    def paint(self, c, w, h, ui):
        # The host skips present on other surfaces but still paints the HUD.
        if not self._presented:
            self._leave()
        self._presented = False
        super().paint(c, w, h, ui)

    def _leave(self):
        self.focus = (None, None)
        self.gaze.angle = None
        self.sources = SourceStarts()
        self._spots = ()
        self._lit = False

    def _pulse(self, window):
        visible = super()._pulse(window)
        if not visible:
            self._leave()
        else:
            # One last paint erases a fading junction even on a paused map.
            if self._lit and self._area:
                window.queue_draw_area(*self._area)
            for area in self._spots:
                window.queue_draw_area(*area)
        return visible

    def _details(self, lane):
        view, active = super()._details(lane)
        if lane == "reply" and view.codes[0] == "QUIET" and self._chat != "quiet":
            body = "Your message is in transit." if self._chat == "sending" else "The conversation window has focus."
            view = replace(view, items=(*view.items, work.panel.Line("body", body)))
        if active and lane == "reply" and len(view.stages) > 1:
            before, current = view.stages[-2:]
            if before[0] == "using_tool" and current[0] == "thinking":
                items = list(view.items)
                items[1] = replace(items[1], text="I’m picking up your question after the tool call.")
                view = replace(view, items=tuple(items))
        return view, active
