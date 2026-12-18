"""Live activity branch and focused inspectors for the Linux Orb."""

from dataclasses import dataclass
import math
import time

import francis_activity_graph as graph
import francis_lanes as lanes
import francis_live_panel as panel
import francis_map_activity as strip

KEY = strip.KEY
activity_rect = panel.activity_rect
TABS = {
    "reply": "Reply",
    "warmup": "Load",
    "model": "Reflect",
    "review": "Review",
    "prediction": "Predict",
    "business": "Business",
}
_STAGE_COLORS = {
    "reading": graph.DUSK,
    "choosing": graph.DUSK,
    "preparing": graph.SKY,
    "answering": (0.78, 0.73, 1.0),
    "using_tool": graph.AMBER,
}


class Rows(panel.ActivityRows):
    """Only the activity inspector owns the navigation region."""

    def __init__(self, lane, items):
        super().__init__((item.text + "  " + item.note).strip() for item in items)
        self.lane = lane


@dataclass(frozen=True)
class View:
    lane: str | None
    codes: tuple
    items: tuple
    stages: tuple


def _top(h):
    return 102 if h >= 185 else 45


def tabs(rect):
    x, y, w, h = rect
    if h < 185:
        return {}
    edges = [x + 12 + round((w - 24) * i / len(TABS)) for i in range(len(TABS) + 1)]
    return {lane: (edges[i], y + 41, edges[i + 1] - edges[i], 50) for i, lane in enumerate(TABS)}


def target(rect, detail, x, y):
    if not detail or len(detail) < 2 or not isinstance(detail[1], Rows):
        return None
    for lane, (a, b, w, h) in tabs(rect).items():
        if a <= x < a + w and b <= y < b + h:
            return KEY if lane == detail[1].lane else lanes.KEYS[lane]
    a, b, w, _ = rect
    if detail[1].lane and a + 12 <= x < a + 65 and b + 7 <= y < b + 36:
        return KEY
    return None


def _head(c, ui, rect, view, active):
    x, y, w, h = rect
    if view.lane:
        ui.rect(c, (x + 12, y + 7, 53, 29), 8)
        ui.ink(c, graph.SKY, 0.10)
        c.fill()
        ui.label(c, x + 38, y + 26, "‹  All", 13, graph.SKY, True, True)
        left = x + 76
    else:
        graph.glyph(c, None, x + 26, y + 22, 11, graph.SEA if active else graph.SKY)
        left = x + 46
    ui.label(c, left, y + 27, lanes.TITLES[view.lane], 15, ui.MIST, True, limit=x + w - left - 46)
    ui.label(c, x + w - 24, y + 28, "×", 18, ui.SILVER, center=True)
    for (lane, (a, b, tw, th)), code in zip(tabs(rect).items(), view.codes):
        selected = lane == view.lane
        color = graph.tint(code)
        if selected:
            ui.rect(c, (a + 1, b, tw - 2, th), 9)
            ui.ink(c, color, 0.13)
            c.fill()
        mid = a + tw / 2
        graph.glyph(c, lane, mid, b + 16, 10.5, color)
        if code in ("LIVE", "STALE"):
            graph._light(c, (mid + 11, b + 9), color, 3.1, 1.0)
        ui.label(
            c,
            mid,
            b + 39,
            TABS[lane],
            10.5 if w >= 330 else 9,
            ui.MIST if selected else ui.SILVER,
            selected,
            True,
            limit=tw - 2,
        )
    ui.ink(c, ui.SILVER, 0.18)
    c.set_line_width(1)
    ui.line(c, (x + 16, y + _top(h) - 5.5), (x + w - 16, y + _top(h) - 5.5))


def _layout(c, ui, width, view):
    layout, total = panel._layout(c, ui, width, view.items)
    lines = []
    offset = 0
    stage = 0
    for top, text, item, size, bold, pad, limit, first in layout:
        if item.kind == "step" and first:
            if not stage and view.stages:
                offset = 14
            stage += 1
        lines.append((top + offset, text, item, size, bold, pad, limit, first, stage - 1))
    return lines, total + offset


def _chart(c, ui, x, y, w, stages):
    """Time proportional widths. A zero-duration event has no segment."""
    total = sum(duration for _, duration in stages)
    if total <= 0:
        return
    c.save()
    ui.rect(c, (x, y, w, 6), 3)
    c.clip()
    for phase, duration in stages:
        amount = w * duration / total
        if amount > 0:
            ui.ink(c, _STAGE_COLORS.get(phase, graph.SEA))
            c.rectangle(x, y, amount, 6)
            c.fill()
            x += amount
    c.restore()


def _draw(c, ui, rect, view, scroll, active):
    x, y, w, h = rect
    c.save()
    try:
        ui.glass(c, rect, panel=True)
        _head(c, ui, rect, view, active)
        y0 = y + _top(h)
        height = max(1, h - _top(h) - 10)
        lines, total = _layout(c, ui, w - 44, view)
        extent = max(0, total - height)
        offset = max(0, min(extent, scroll))
        if extent:
            thumb = max(16, height * height / total)
            start = y0 + (height - thumb) * offset / extent
            ui.ink(c, graph.SKY, 0.55)
            c.set_line_width(2)
            ui.line(c, (x + w - 10, start), (x + w - 10, start + thumb))
        c.rectangle(x + 16, y0, w - 32, height)
        c.clip()
        for top, text, item, size, bold, pad, limit, first, stage in lines:
            baseline = y0 + 14 + top - offset
            if first and item.kind == "step" and stage == 0:
                _chart(c, ui, x + 21, baseline - 24, w - 44, view.stages)
            if baseline < y0 or baseline > y0 + height - 2:
                continue
            accent = getattr(ui, item.accent)
            if pad and first:
                if item.kind == "step" and stage < len(view.stages) and view.stages[stage][1] > 0:
                    accent = _STAGE_COLORS.get(view.stages[stage][0], graph.SEA)
                graph._light(c, (x + 25, baseline - 4), accent, 2.7, 1.0)
            ink = accent if item.kind in ("section", "body", "hint") else ui.MIST
            ui.label(c, x + 21 + pad, baseline, text, size, ink, bold, limit=limit)
            if first and item.note:
                c.select_font_face(ui.FACE, 0, 0)
                c.set_font_size(11)
                right = x + w - 23 - c.text_extents(item.note).x_advance
                ui.label(c, right, baseline, item.note, 11, ui.SILVER)
    finally:
        c.restore()


class Feed(panel.Feed):
    _lane = None
    overlay = False
    _area = None
    _signature = None

    def _current(self):
        return lanes.current(*super()._current())

    def paint(self, c, w, h, ui):
        box = activity_rect(w, h)
        if not box:
            return
        now = time.monotonic()
        self._visible(now)
        rows, stale = self._view()
        code, label = lanes.status(None, rows, stale)
        note = ""
        if rows:
            label = strip._line(rows[0])
            note = strip._elapsed(rows[0]["age"]) if len(rows) == 1 else f"{len(rows)} active"
        if caption := getattr(self, "capability_caption", None):
            code, label, note = caption
        x, y, width, _ = box
        color = graph.tint(code)
        c.save()
        try:
            ui.glass(c, box)
            graph.glyph(c, None, x + 20, y + 18, 10, color)
            ui.label(c, x + 38, y + 22, code, 11, color, True)
            ui.ink(c, ui.SILVER, 0.26)
            c.set_line_width(1)
            ui.line(c, (x + 94.5, y + 9), (x + 94.5, y + 27))
            trailing = 78 if width >= 380 and note else 10
            # Keep room for the operation and live case number at laptop widths.
            if width >= 465 and (not caption or width >= 650):
                active = {r["lane"] for r in rows}
                for i, lane in enumerate(TABS):
                    graph.glyph(
                        c,
                        lane,
                        x + width - 142 + 24 * i,
                        y + 18,
                        9,
                        graph.SEA if lane in active else graph.DUSK,
                        1 if lane in active else 0.58,
                    )
                trailing += 154
            ui.label(c, x + 107, y + 23, label, 13, ui.MIST, True, limit=width - 107 - trailing)
            if note and width >= 380:
                ui.label(c, x + width - trailing + 33, y + 22, note, 12, ui.SILVER, center=True)
        finally:
            c.restore()
        if self._cache and (self._bundle[0] != self._last_paint or now - self._last_frame >= 0.25):
            self._last_paint = self._bundle[0]
            self._last_frame = now
            self._repaint()
        self._clock_for_map(w, h)

    def nodes(self, node):
        self._refresh()
        if self.overlay:
            # Keep host search and GPU buffers stable. The GTK paint pass
            # places current activity at the actual presented coordinates.
            return [
                node(k, parent, lanes.TITLES[lanes.lane_for(k)], "Open for live updates", "surface")
                for k, parent in graph.PARENTS.items()
            ]
        return lanes.nodes(node, *self._view())

    def scene(self, c, w, h, ordered, xy, selected, alpha, blocked, ui):
        if not self.overlay:
            return graph.draw(c, w, h, ordered, xy, selected, alpha, blocked, ui)
        if selected in graph.PARENTS and selected in xy and KEY in xy:
            graph.shade(c, w, h, xy)
            return True
        return False

    def present(self, c, w, h, frame, shift, selected, ui, node):
        """Use the committed, shifted frame even if a new camera frame is pending."""
        source = frame.get("xy", {})
        hits = frame.get("hit_keys", ())
        if KEY not in source or KEY not in hits:
            self._area = None
            return
        dx, dy = shift
        xy = {
            k: (source[k][0] + dx, source[k][1] + dy, source[k][2])
            for k in (*graph.PARENTS, "francis")
            if k in source and (k == "francis" or k in hits)
        }
        key = frame.get("key")
        if key and len(key) > 4:
            selected = key[4]
            if isinstance(selected, tuple):
                selected = selected[0]
        cx, cy = xy.get("francis", (w / 2, h / 2))[:2]
        blocked = [(cx - 43, cy - 44, cx + 43, cy + 61), (0, 0, w, 120), (0, h - 75, w, h), *self.blocked(w, h)]
        blocked.extend(getattr(self, "_cap_boxes", ()))
        if w >= 1560:
            blocked.extend(((0, 132, 354, h - 92), (w - 428, 128, w, h - 92)))
        points = list(xy.values())
        x0 = max(0, math.floor(min(p[0] for p in points)) - 210)
        y0 = max(0, math.floor(min(p[1] for p in points)) - 190)
        x1 = min(w, math.ceil(max(p[0] for p in points)) + 210)
        y1 = min(h, math.ceil(max(p[1] for p in points)) + 190)
        self._area = (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None
        if self._area is None:
            return
        rows, stale = self._view()
        graph.draw(c, w, h, lanes.nodes(node, rows, stale), xy, selected, {}, blocked, ui, overlay=True)

    def _pulse(self, window):
        if not super()._pulse(window):
            self._area = self._signature = None
            return False
        rows, stale = self._view()
        signature = stale, tuple((r["lane"], r["engine"], r["phase"], r.get("focus")) for r in rows)
        if signature != self._signature:
            self._signature = signature
            if self.overlay and self._area:
                window.queue_draw_area(*self._area)
            window.queue_draw_area(*activity_rect(*self._window_size))
        return True

    def _details(self, lane):
        rows, trail, stale = self._current()
        codes = tuple(lanes.status(name, rows, stale)[0] for name in TABS)
        items = lanes.content(lane, rows, trail, stale, time.time())
        stages = ()
        if lane in (None, "reply") and any(i.kind == "step" for i in items):
            stages = tuple((r["phase"], round(r["duration"], 3)) for r in trail)
        return View(lane, codes, tuple(items), stages), "LIVE" in codes

    def _content(self):
        return self._details(self._lane)

    def inspect(self, key=KEY):
        # A worker may complete after another selection. Bind the visible lane
        # only when GTK actually accepts and draws that worker's result.
        self._refresh()
        lane = lanes.lane_for(key)
        view, _ = self._details(lane)
        return lanes.TITLES[lane], Rows(lane, view.items)

    def limit(self, rect, detail, cairo, ui):
        if not isinstance(detail[1], Rows):
            return None
        _, _, w, h = rect
        c = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        _, total = _layout(c, ui, w - 44, self._details(detail[1].lane)[0])
        return max(0, total - max(1, h - _top(h) - 10))

    def inspector(self, c, rect, detail, ui):
        self._cache = None
        if not isinstance(detail[1], Rows):
            return False
        self._lane = detail[1].lane
        scroll = detail[2] if len(detail) > 2 else 0
        view, active = self._content()
        _draw(c, ui, rect, view, scroll, active)
        x, y, w, h = rect
        tile = c.get_target()
        if (
            getattr(tile, "get_width", lambda: 0)() == math.ceil(w) + 5
            and tile.get_height() == math.ceil(h) + 5
            and c.user_to_device(x, y) == (2, 2)
        ):
            self._cache = (c, rect, scroll, ui, view, active)
        return True

    def _repaint(self):
        if self._cache is None:
            return
        c, rect, scroll, ui, previous, was_active = self._cache
        view, active = self._content()
        if (view, active) == (previous, was_active):
            return
        c.save()
        c.set_operator(0)
        c.paint()
        c.restore()
        _draw(c, ui, rect, view, scroll, active)
        self._cache = (c, rect, scroll, ui, view, active)
