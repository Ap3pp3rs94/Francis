"""Adaptive Home rows. Measure only the paired surfaces, never the pointer."""

import time
from gi.repository import Gtk, GLib
import francis_placement


def vertical(widget, value):
    widget.set_orientation(Gtk.Orientation.VERTICAL if value else Gtk.Orientation.HORIZONTAL)


def stack_lines(panel, stack):
    """One level of action rows owned by the existing feature builders."""
    for line in panel.get_children():
        if isinstance(line, Gtk.Box):
            vertical(line, stack)


def place(parent, child, grow=False):
    previous = child.get_parent()
    if previous is not None:
        if previous == parent:
            return
        previous.remove(child)
    parent.pack_start(child, grow, grow, 0)


class Columns:
    """A single reading in the ordinary layout, split only for a compact pair."""

    def __init__(self, parent, *, inset=0, gap=9, reverse=False):
        from francis_home_view import box

        self.band = box(parent, True, gap)
        self.inset, self.gap, self.reverse = inset, gap, reverse
        self.left = box(self.band, True, gap)
        self.left.set_hexpand(False)
        self.right = box(self.band, True, gap, True)

    def fit(self, space):
        width, first, last, _ = space or (0, 0, 0, 0)
        split = bool(first and last)
        vertical(self.band, not split)
        self.band.reorder_child(self.left, 1 if not split and self.reverse else 0)
        self.band.set_spacing(width - first - last if split else self.gap)
        self.band.set_margin_start(width - last if space and not first else 0)
        self.band.set_margin_end(width - first if space and not last else 0)
        self.left.set_size_request(first - self.inset if split else -1, -1)


def begin(home):
    """The visible page owns its callbacks. A navigation drops all old rows."""
    home._fits = []
    home._space = None
    if home.tab in ("focus", "council", "perspective") and home.center:
        home._space = getattr(francis_placement, "page_space", lambda h: None)(home)


def layout(home, apply):
    callbacks = getattr(home, "_fits", None)
    if callbacks is not None:
        callbacks.append(apply)
    apply(getattr(home, "_space", None))


def _resting(home, status):
    """A placement hint for the paired renderer, never a movement receipt."""
    c = home.center
    if (
        not isinstance(status, dict)
        or status.get("galaxy_open") is not False
        or type(status.get("pid")) is not int
        or status["pid"] != c.story_owner
        or c.closed
        or c.stopping
        or c.home is not home
        or home.closed
        or home.dialog
        or not home._fits
        or not home.window.get_mapped()
        or not home.body.get_mapped()
        or getattr(home.chart, "press", None) is not None
        or c.bubble._flight is not None
    ):
        return None
    place = status.get("compact_position")
    g = status.get("glide")
    if not isinstance(place, dict) or not isinstance(g, dict):
        return None
    point = place.get("center")
    seen = place.get("observed_monotonic")
    if (
        place.get("source") != "gtk_window_origin"
        or place.get("size") != 108
        or type(seen) not in (int, float)
        or not 0 <= time.monotonic() - seen <= 0.75
        or type(point) is not list
        or len(point) != 2
        or not all(type(n) is int for n in point)
        or g.get("version") != 1
        or g.get("visual_only") is not True
        or g.get("state") != "resting"
        or g.get("moving") is not False
        or g.get("center") != point
    ):
        return None
    toggle = c.bubble.toggle.get_mapped()
    if toggle == c.bubble.window.get_mapped():
        return None
    return c.story_owner, c.overlay, tuple(point), toggle


def watch(home):
    """Settle the initial WM location, Home changes and verified arrivals.

    No redraw/reload of the data, polling or motion hooks. Keep in-flight
    controls, selection and scroll adjustments alive between allocations.
    """
    pending = 0

    def fit(current):
        if home._space == current:
            return
        home._space = current
        for apply in tuple(home._fits):
            if home.closed or apply not in home._fits:
                break
            apply(current)

    last = observed = None

    def settle(status):
        nonlocal last, observed
        try:
            key = _resting(home, status)
            if key is None:
                last = observed = None
                return
            if key == last:
                observed = None
                return
            # Reply may still be anchoring when the first status arrives.
            # Confirm once on the next ordinary reading, then skip at rest.
            seen = status["compact_position"]["observed_monotonic"]
            if observed is None or observed[0] != key:
                observed = (key, seen)
                return
            if seen <= observed[1]:
                return
            body = francis_placement._paired_body(home)
            if not body:
                return
            area, obstacles = body
            x, y, _, _ = obstacles[0]
            if len(obstacles) != 2 or (x + 54, y + 54) != key[2]:
                return
            fit(francis_placement.reading_page(area, obstacles))
            last = key
            observed = None
        except (AttributeError, RuntimeError, TypeError, ValueError, OverflowError):
            # An older controller or a window going away cannot block its tick.
            last = observed = None

    home._settle_reading = settle

    def resize():
        nonlocal pending, last, observed
        pending = 0
        if (
            home.closed
            or home.dialog
            or not home._fits
            or not home.window.get_mapped()
            or not home.body.get_mapped()
            or getattr(home.chart, "press", None) is not None
            or getattr(home.center.bubble, "_flight", None) is not None
        ):
            last = observed = None
            return False
        fit(getattr(francis_placement, "page_space", lambda h: None)(home))
        return False

    def queue(*_):
        nonlocal pending
        if not pending and not home.closed:
            pending = GLib.idle_add(resize)
        return False

    # Reply can expand from “Reply” to “Reply · Needs you” in place.
    # A position change never triggers this path.
    toggle = home.center.bubble.toggle
    dimensions = None

    def badge(_, rect):
        nonlocal dimensions
        size = rect.width, rect.height
        if size != dimensions:
            dimensions = size
            queue()

    token = toggle.connect("size-allocate", badge)

    def stop(*_):
        nonlocal pending
        home._settle_reading = None
        if toggle.handler_is_connected(token):
            toggle.disconnect(token)
        if pending:
            GLib.source_remove(pending)
        pending = 0

    home.window.connect("map-event", queue)
    home.window.connect("configure-event", queue)
    home.window.connect("destroy", stop)
