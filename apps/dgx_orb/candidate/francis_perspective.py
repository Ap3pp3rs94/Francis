"""A read-only projection of one Workspace snapshot and its rehearsal.

No timers, board reads or background work. Dependencies come exclusively from
the snapshot. The rehearsal can change a marker's appearance, never a link.
"""

import math

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk, Pango, PangoCairo  # noqa: E402
from francis_horizon import MAX_CASES, MAX_LINKS  # noqa: E402
from orb_message_bubble import _human_event  # noqa: E402

STATUS = {
    "blocked": ("Blocked", (0.98, 0.70, 0.62)),
    "waiting": ("Waiting", (0.92, 0.79, 0.67)),
    "unknown": ("Unverified", (0.71, 0.79, 0.87)),
    "covered": ("Owner listed", (0.57, 0.84, 0.76)),
    "away": ("Needs you", (0.97, 0.79, 0.57)),
    "later": ("Due later", (0.72, 0.76, 0.90)),
    "restored": ("Assumed done", (0.64, 0.88, 0.83)),
    "done": ("Marked done", (0.51, 0.68, 0.78)),
}
OWNERS = {"self": "You", "delegate": "Delegate"}
MIST = (0.91, 0.94, 0.97)
META = (0.65, 0.72, 0.78)
FOOT = 38


def _ordered_groups(keys, edges, items):
    """Keep components together, starting at prerequisites. Cycles still draw."""
    along = {k: [] for k in keys}
    back = {k: [] for k in keys}
    for a, b in edges:
        along[a].append(b)
        back[b].append(a)
    seen = set()
    current, finished = [], []

    def walk(k):
        if k not in seen:
            seen.add(k)
            group.append(k)
            for other in along[k] + back[k]:
                walk(other)

    for k in sorted(keys, key=lambda k: bool(back[k])):
        if k not in seen:
            group = []
            walk(k)
            target = finished if all(items[i]["status"] == "done" for i in group) else current
            target.append(group)
    return current, finished


def _band(groups, width, top, height, history):
    """A folded reading order keeps even long dependency chains in frame."""
    keys = [(i, k) for i, group in enumerate(groups) for k in group]
    n = len(keys)
    if not n:
        return
    # Leave space for text on sparse plans and pack the finished history tighter.
    cols = max(1, int(width / (31 if history else 202)))
    if n > 2 * cols:
        cols = max(cols, math.ceil(math.sqrt(n * width / height)))
    rows = math.ceil(n / cols)
    step = height / rows
    cols = math.ceil(n / rows)
    for r in range(rows):
        line = keys[r * cols : (r + 1) * cols]
        slots = [0]
        for a, b in zip(line, line[1:]):
            slots.append(slots[-1] + (1 if a[0] == b[0] else 1.42))
        for slot, (_, k) in zip(slots, line):
            fraction = (slot + 0.5) / (slots[-1] + 1)
            x = width * (1 - fraction if r % 2 else fraction)
            bend = min(16, step * 0.115) * math.cos(math.tau * fraction) if len(line) >= 3 else 0
            y = top + step * (r + 0.5) + bend
            if n <= 6 and step > 88:
                y -= 16
            yield k, (x, y)


def _text(ctx, text, x, y, width, size, color, bold=False, center=False):
    layout = PangoCairo.create_layout(ctx)
    font = Pango.FontDescription("Ubuntu Sans")
    font.set_absolute_size(size * Pango.SCALE)
    font.set_weight(Pango.Weight.SEMIBOLD if bold else Pango.Weight.NORMAL)
    layout.set_font_description(font)
    layout.set_width(int(width * Pango.SCALE))
    layout.set_ellipsize(Pango.EllipsizeMode.END)
    layout.set_single_paragraph_mode(True)
    layout.set_text(text, -1)
    if center:
        layout.set_alignment(Pango.Alignment.CENTER)
        x -= width / 2
    # Reuse Pango's shaped glyphs for a fine shadow over crossing links.
    x, y = round(x), round(y)
    if center and size >= 13:
        ctx.set_source_rgba(0.077, 0.100, 0.129, 0.93)
        for dx, dy in ((0, 1), (1, 0), (-1, 0), (0, -1)):
            ctx.move_to(x + dx, y + dy)
            PangoCairo.show_layout(ctx, layout)
    ctx.move_to(x, y)
    ctx.set_source_rgb(*color)
    PangoCairo.show_layout(ctx, layout)
    return layout.get_pixel_size()[0]


def _dot(ctx, x, y, r, color, selected, changed):
    if selected or r >= 6:
        light = cairo.RadialGradient(x, y, r, x, y, r * 5)
        light.add_color_stop_rgba(0, *color, 0.31 if selected else 0.09)
        light.add_color_stop_rgba(1, *color, 0)
        ctx.set_source(light)
        ctx.arc(x, y, r * 5, 0, math.tau)
        ctx.fill()
    lens = cairo.RadialGradient(x - 0.28 * r, y - 0.43 * r, 0, x, y, r)
    lens.add_color_stop_rgb(0, *MIST)
    lens.add_color_stop_rgb(0.55, *color)
    lens.add_color_stop_rgb(0.9, *(v * 0.6 for v in color))
    lens.add_color_stop_rgb(1, *color)
    ctx.arc(x, y, r, 0, math.tau)
    ctx.set_source(lens)
    ctx.fill()
    if changed:
        ctx.set_dash([3, 3])
        ctx.arc(x, y, r + 4, 0, math.tau)
        ctx.set_line_width(1.4)
        ctx.set_source_rgb(*color)
        ctx.stroke()
        ctx.set_dash([])


def _link(ctx, source, dest, radius, highlight, dense):
    x, y = source
    a, b = dest
    length = math.hypot(a - x, b - y)
    ctx.set_source_rgba(0.69, 0.84, 0.92, 0.92 if highlight else 0.17 if dense else 0.40)
    ctx.set_line_width(1.65 if highlight else 0.78 if dense else 1.05)
    if not length:
        ctx.arc(x, y - radius, radius + 3, 0, math.tau)
    else:
        # The tip points from a recorded prerequisite to its dependent.
        h = min(27, length * 0.12)
        mid = ((x + a) / 2 + (b - y) * h / length, (y + b) / 2 - (a - x) * h / length)
        ctx.move_to(x, y)
        ctx.curve_to(*mid, *mid, a, b)
        if length > 2 * radius + 14:
            angle = math.atan2(b - mid[1], a - mid[0])
            u, v = math.cos(angle), math.sin(angle)
            tx, ty = a - u * (radius + 2), b - v * (radius + 2)
            ctx.move_to(tx - 4 * u + 2.5 * v, ty - 4 * v - 2.5 * u)
            ctx.line_to(tx, ty)
            ctx.line_to(tx - 4 * u - 2.5 * v, ty - 4 * v + 2.5 * u)
    ctx.stroke()


class Projection:
    """Bounded, deterministic layout. Hit regions update only after paint."""

    def __init__(self, view, rows):
        cases = view["cases"]
        if len(cases) > MAX_CASES or sum(len(c["depends"]) for c in cases) > MAX_LINKS:
            raise ValueError("Too much work for one map.")
        self.items = {c["id"]: c for c in cases}
        if (
            len(self.items) != len(cases)
            or rows.keys() != self.items.keys()
            or any(
                c["board"] != view["scope"]
                or rows[k]["id"] != k
                or rows[k]["board"] != c["board"]
                or rows[k]["revision"] != c["revision"]
                for k, c in self.items.items()
            )
        ):
            raise ValueError("The map and projection need the same reading.")
        self.rows = rows
        self.links = []
        self.missing = 0
        for k, c in self.items.items():
            for p in c["depends"]:
                if p in self.items:
                    self.links.append((p, k))
                else:
                    self.missing += 1
        self.groups = _ordered_groups(self.items, self.links, self.items)
        self.order = [k for band in self.groups for group in band for k in group]
        self.xy, self.labels = {}, {}
        self.width = self.height = 0
        self.reset()

    def reset(self):
        self.scale = 1.0
        self.dx = self.dy = 0.0

    def zoom(self, x, y, factor):
        if not all(map(math.isfinite, (x, y, factor))) or factor <= 0:
            return
        scale = min(12.0, max(0.5, self.scale * factor))
        ratio = scale / self.scale
        self.dx = self.dx * ratio + (x - self.width / 2) * (1 - ratio)
        self.dy = self.dy * ratio + (y - self.height / 2) * (1 - ratio)
        self.scale = scale

    def pick(self, x, y):
        if not (0 <= x < self.width and 0 <= y < self.height):
            return None
        for k, (x1, y1, x2, y2) in self.labels.items():
            if x1 <= x <= x2 and y1 <= y <= y2:
                return k
        distance, key = min(
            (
                (math.hypot(x - a, y - b), k)
                for k, (a, b) in self.xy.items()
                if 0 <= a < self.width and 0 <= b < self.height
            ),
            default=(99, None),
        )
        return key if distance <= 12 else None

    def caption(self, key):
        c, r = self.items[key], self.rows[key]
        state = STATUS[r["state"]][0]
        if r.get("coverage_assumed"):
            return "Backup assumed" if r["state"] == "covered" else state + " · Backup assumed"
        if r.get("coverage_dependency"):
            return state + " · Backup upstream"
        if r["affected"]:
            return STATUS[r["now"]][0] + " → " + state if r["now"] != r["state"] else state + " · Path changed"
        return OWNERS[c["owner"]] + " · " + state if c["owner"] in OWNERS else state

    def describe(self, key):
        c, r = self.items[key], self.rows[key]
        return (
            c["title"]
            + " · "
            + c["status"].capitalize()
            + " · "
            + ("Scenario · " if r["affected"] else "")
            + self.caption(key)
            + "\n"
            + r["detail"]
        )

    def _layout(self, w, h):
        active, history = self.groups
        split = h * 0.60 if active and history else h if active else 0
        points = dict(_band(active, w, 0, split, False))
        points.update(_band(history, w, split, h - split, True))
        return {
            k: (w / 2 + self.dx + (x - w / 2) * self.scale, h / 2 + self.dy + (y - h / 2) * self.scale)
            for k, (x, y) in points.items()
        }

    def paint(self, ctx, w, height, selected=None, focus=False):
        # Narrow side layouts need an explicit line for each legend item.
        # Use that same map height for painting, pointer tests and zoom.
        changed = any(r["affected"] for r in self.rows.values())
        narrow = w < 552
        extra = 19 * (bool(self.missing) + changed) if narrow else 0
        h = max(1, height - FOOT - extra)
        w = max(1, w)
        pts = self._layout(w, h)
        near = {b if a == selected else a for a, b in self.links if selected in (a, b)}
        labels = {}
        ctx.save()
        ctx.new_sub_path()
        for i, (x, y) in enumerate(((w - 14, 14), (w - 14, height - 14), (14, height - 14), (14, 14))):
            ctx.arc(x, y, 13, (i - 1) * math.pi / 2, i * math.pi / 2)
        ctx.close_path()
        ctx.set_source_rgb(*((0.61, 0.76, 0.84) if focus else (0.19, 0.24, 0.29)))
        ctx.set_line_width(2)
        ctx.stroke_preserve()
        ctx.clip()
        bg = cairo.LinearGradient(0, 0, w * 0.25, height)
        bg.add_color_stop_rgb(0, 0.114, 0.157, 0.196)
        bg.add_color_stop_rgb(0.65, 0.081, 0.106, 0.136)
        bg.add_color_stop_rgb(1, 0.074, 0.093, 0.116)
        ctx.set_source(bg)
        ctx.paint()
        ctx.save()
        ctx.rectangle(0, 0, w, h)
        ctx.clip()
        if not pts:
            _text(ctx, "No records in this reading", w / 2, h / 2 - 10, w - 24, 15, META, center=True)
        dense = len(pts) > 60 and self.scale < 2
        sizes = {
            k: (9 if k == selected else 3 if dense else 4 if self.rows[k]["state"] == "done" else 6.5) for k in pts
        }
        for a, b in sorted(self.links, key=lambda pair: selected in pair):
            _link(ctx, pts[a], pts[b], sizes[b], selected in (a, b), dense)
        visible = {k: pos for k, pos in pts.items() if 0 <= pos[0] < w and 0 <= pos[1] < h}
        for k, (x, y) in visible.items():
            r = self.rows[k]
            _dot(ctx, x, y, sizes[k], STATUS[r["state"]][1], k == selected, r["affected"])
        priorities = sorted(
            visible,
            key=lambda k: (k != selected, k not in near, not self.rows[k]["affected"], self.rows[k]["state"] == "done"),
        )
        for k in priorities[:32]:
            if len(labels) >= 12:
                break
            if k != selected and self.rows[k]["state"] == "done" and len(visible) > 8:
                continue
            x, y = pts[k]
            width = max(1, min(204, w - 16))
            mid = max(8 + width / 2, min(w - 8 - width / 2, x))
            x1, x2 = mid - width / 2, mid + width / 2
            for t in (y + 17, y - 54):
                if (
                    t < 4
                    or t + 38 > h
                    or any(x1 - 12 < a < x2 + 12 and t - 12 < b < t + 50 for a, b in visible.values())
                    or any(x1 < c + 4 and x2 + 4 > a and t < d + 2 and t + 40 > b for a, b, c, d in labels.values())
                ):
                    continue
                title = _text(ctx, self.items[k]["title"], mid, t, width, 14, MIST, k == selected, True)
                info = _text(
                    ctx, self.caption(k), mid, t + 19, width, 13, STATUS[self.rows[k]["state"]][1], center=True
                )
                half = max(title, info) / 2 + 3
                labels[k] = (mid - half, t, mid + half, t + 38)
                break
        ctx.restore()
        ctx.set_source_rgba(0.52, 0.63, 0.72, 0.18)
        ctx.rectangle(17, h + 0.5, w - 34, 1)
        ctx.fill()
        info = f"{len(pts)} record{'s' if len(pts) != 1 else ''}"
        info += f"    ·    {len(self.links)} link{'s' if len(self.links) != 1 else ''}"
        if narrow:
            info = info.replace("    ·    ", " · ")
            y = h + 10
            if self.missing:
                y += 19
                _text(ctx, f"{self.missing} unresolved", 18, y, max(1, w - 36), 13, META)
            if changed:
                _text(ctx, "Dashed rim · scenario change", 18, y + 19, max(1, w - 36), 13, META)
        else:
            if self.missing:
                info += f"    ·    {self.missing} unresolved"
            if changed:
                info += "      /      Dashed rim   ·   scenario change"
            if selected in visible and selected not in labels:
                info += "      /      " + self.items[selected]["title"] + "  ·  " + self.caption(selected)
        _text(ctx, info, 18, h + 10, max(1, w - (82 if narrow else 99)), 13, META)
        _text(ctx, f"{self.scale:.0%}", w - 42, h + 11, 64, 12, META, center=True)
        ctx.restore()
        self.xy, self.labels = pts, labels
        self.width, self.height = w, h


class Perspective(Gtk.DrawingArea):
    """App-local inspection only. Selection uses the same gate as Home."""

    def __init__(self, view, rows, selected, choose):
        super().__init__()
        self.projection = Projection(view, rows)
        self.choose = choose
        self.press = None
        self.set_can_focus(True)
        self.set_size_request(240, 275)
        self.set_hexpand(True)
        self.set_has_tooltip(True)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.BUTTON1_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
        )
        self.connect("draw", self._draw)
        self.connect("button-press-event", self._down)
        self.connect("motion-notify-event", self._move)
        self.connect("button-release-event", self._up)
        self.connect("scroll-event", self._scroll)
        self.connect("key-press-event", self._key)
        self.connect("query-tooltip", self._tip)
        self.connect("notify::has-focus", self._focus)
        self.get_accessible().set_description(
            "Arrows inspect records. Enter selects. Plus and minus zoom. Home fits all. "
            "Arrows on the map point from prerequisites to dependents. Dashed rims show scenario changes."
        )
        self.set_selected(selected)

    def reset_view(self):
        self.press = None
        self.projection.reset()
        self.queue_draw()

    def set_selected(self, key):
        self.selected = key if key in self.projection.items else None
        self.cursor = self.selected
        self._announce()
        self.queue_draw()

    def _announce(self):
        title = "Dependency map"
        if self.cursor:
            title += " · " + self.projection.describe(self.cursor)
        self.get_accessible().set_name(title)

    def _focus(self, *_):
        if not self.has_focus():
            self.press = None
            self.cursor = self.selected
            self._announce()
        self.queue_draw()

    def _draw(self, widget, cr):
        self.projection.paint(
            cr, self.get_allocated_width(), self.get_allocated_height(), self.cursor or self.selected, self.has_focus()
        )
        return False

    def _tip(self, widget, x, y, keyboard, tooltip):
        key = self.cursor if keyboard else self.projection.pick(x, y)
        if key:
            tooltip.set_text(self.projection.describe(key))
            return True
        return False

    def _down(self, widget, event):
        if event.button != 1 or event.y >= self.projection.height:
            return False
        self.grab_focus()
        self.press = (event.x, event.y, self.projection.dx, self.projection.dy, self.projection.pick(event.x, event.y))
        return True

    def _move(self, widget, event):
        if self.press is None:
            return False
        x, y, dx, dy, key = self.press
        if key is None or math.hypot(event.x - x, event.y - y) > 4:
            self.press = x, y, dx, dy, None
            self.projection.dx, self.projection.dy = dx + event.x - x, dy + event.y - y
            self.queue_draw()
        return True

    def _up(self, widget, event):
        if event.button != 1 or self.press is None:
            return False
        self._move(widget, event)
        key = self.press[-1]
        self.press = None
        if key and self.projection.pick(event.x, event.y) == key and _human_event():
            self.set_selected(key)
            self.choose(key)
        return True

    def _scroll(self, widget, event):
        if event.y >= self.projection.height:
            return False
        if event.direction == Gdk.ScrollDirection.SMOOTH:
            delta = -event.get_scroll_deltas()[2]
        else:
            delta = {Gdk.ScrollDirection.UP: 1, Gdk.ScrollDirection.DOWN: -1}.get(event.direction, 0)
        if not delta or not math.isfinite(delta):
            return False
        self.press = None
        self.projection.zoom(event.x, event.y, 1.18 ** max(-5, min(5, delta)))
        self.queue_draw()
        return True

    def _key(self, widget, event):
        if not _human_event():
            return False
        key = Gdk.keyval_name(event.keyval)
        m = self.projection
        if key in ("Home", "0", "KP_0"):
            self.reset_view()
        elif key in ("plus", "equal", "KP_Add", "minus", "KP_Subtract"):
            x, y = m.xy.get(self.cursor, (m.width / 2, m.height / 2))
            m.zoom(x, y, 1 / 1.25 if key in ("minus", "KP_Subtract") else 1.25)
        elif key in ("Left", "Up", "Right", "Down") and m.order:
            step = -1 if key in ("Left", "Up") else 1
            index = m.order.index(self.cursor) + step if self.cursor else 0
            self.cursor = m.order[index % len(m.order)]
            self._announce()
            if self.cursor in m.xy:
                x, y = m.xy[self.cursor]
                if not (16 <= x <= m.width - 16 and 16 <= y <= m.height - 16):
                    m.dx += m.width / 2 - x
                    m.dy += m.height / 2 - y
        elif key in ("Return", "KP_Enter", "space") and self.cursor:
            self.set_selected(self.cursor)
            self.choose(self.cursor)
            return True
        else:
            return False
        self.queue_draw()
        return True
