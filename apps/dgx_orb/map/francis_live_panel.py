"""Live details for the Orb. Only the background sampler reads the status files."""

from dataclasses import dataclass
import math
import sys
import threading
import time
import weakref

import francis_activity as activity
import francis_map_activity as strip

KEY, TITLE = strip.KEY, strip.TITLE

# These are suggested checks for a broad topic. The exact proposal (which
# may include user data) stays in Reply, even while sharing the map.
CHECKS = {
    "atom_access": (
        "Why access is restricted remains an open question.",
        "Compare the release plan with a test of the intended route.",
    ),
    "atom_conflict": ("Public access and observed use differ.", "Verify whether both groups used the same route."),
    "atom_cohort": ("One group cannot establish a trend.", "Compare the weakest step with a later group."),
    "atom_repeat": ("A first build leaves retention untested.", "See whether users return for a second build."),
    "atom_refresh": ("Recent access needs verification.", "Verify today's public notice against a test account."),
    "venture": ("Interest alone cannot establish demand.", "Compare responses from a separate group of reviewers."),
    "baseline": ("There is no clear comparison yet.", "Choose a measurable outcome and collect a baseline."),
    "reassess": ("The prior proposal needs another test.", "Isolate one assumption and compare the alternatives."),
}


def activity_rect(width, height):
    if width < 260 or height < 270:
        return None
    return strip._box(width, height)


class ActivityRows(list):
    """Typed marker. A source with the same display name remains a normal inspector."""


@dataclass(frozen=True)
class Line:
    kind: str
    text: str
    note: str = ""
    accent: str = "SILVER"


def duration(seconds):
    if seconds < 0.1:
        return "<0.1s"
    if seconds < 60:
        return f"{seconds:.1f}s"
    return f"{int(seconds // 60)}m {int(seconds % 60)}s"


def _tone(row):
    if row["live"]:
        return "MINT"
    if row["phase"] in strip.UNVERIFIED:
        return "ROSE"
    if row["phase"] in ("confirmed", "proposed", "revised", "saved"):
        return "CYAN"
    return "SILVER"


def lines(rows, trail, stale, now):
    """Construct a read-only display from trusted labels. Keep active work first."""
    if stale:
        return [Line("headline", "Waiting for a fresh reading", "", "ROSE")]
    active = [r for r in rows if r["live"]]
    recent = [r for r in rows if not r["live"]]
    result = []
    if active:
        for row in active:
            result.append(Line("headline", strip._line(row), strip._elapsed(row["age"]), "MINT"))
            result.append(Line("body", row["detail"]))
    else:
        result.append(Line("headline", "No active steps reported" if recent else "No recent activity"))
    latest = next((r for r in recent if r["lane"] == "review"), None)
    if latest and latest["phase"] == "paused":
        result.append(Line("section", "REVIEW PAUSED", "/judgment resume"))
    elif latest and latest["ref"] and latest.get("focus") in CHECKS:
        focus = latest["focus"]
        ref = latest["ref"]
        result.append(Line("section", f"REVIEW #{ref}   ·   {latest['label'].upper()}", "/judgment next", "CYAN"))
        result.append(Line("title", activity.FOCUS[focus]))
        uncertainty, check = CHECKS[focus]
        result.append(Line("body", uncertainty))
        result.append(Line("hint", "Next check · " + check, "", "CYAN"))
    if trail:
        ongoing = trail[-1]["live"]
        finished = trail[-1]["phase"] in activity.TERMINAL
        title = "REPLY IN PROGRESS" if ongoing else "LAST REPLY" if finished else "INTERRUPTED REPLY"
        span = max(0, trail[0]["age"] - (0 if ongoing else trail[-1]["age"]))
        result.append(Line("section", title, duration(span) if ongoing or finished else "Last signal"))
        for i, row in enumerate(trail):
            label = row["label"]
            if row["engine"]:
                label += "  ·  " + strip.ENGINES[row["engine"]]
            timing = ""
            if i < len(trail) - 1 or row["live"]:
                timing = duration(row["duration"])
            if i == len(trail) - 1 and not (ongoing or finished):
                label += "  ·  interrupted"
            result.append(Line("step", label, timing, _tone(row)))
    if recent:
        result.append(Line("section", "RECENT OUTCOMES", "Local time"))
        for row in recent:
            stamp = time.strftime("%H:%M:%S", time.localtime(now - row["age"]))
            result.append(Line("event", strip._line(row), stamp, _tone(row)))
    if latest and latest["ref"]:
        result.append(Line("hint", f"Evidence · /judgment show {latest['ref']}", "", "CYAN"))
    return result


def _layout(c, ui, width, items):
    """Use the same measured line breaks for scrolling and painting."""
    result = []
    top = 0
    for item in items:
        kind = item.kind
        step = kind in ("step", "event")
        pad = 16 if step else 0
        size = {"section": 10, "headline": 13, "title": 13}.get(kind, 12)
        bold = kind in ("section", "headline", "title")
        limit = width - pad
        if item.note:
            c.select_font_face(ui.FACE, 0, 0)
            c.set_font_size(11)
            limit -= c.text_extents(item.note).x_advance + 10
        c.select_font_face(ui.FACE, 0, int(bold))
        c.set_font_size(size)
        if kind == "section":
            top += 12
        line = ""
        first = True
        for word in item.text.split():
            next_line = (line + " " + word).strip()
            if line and c.text_extents(next_line).x_advance > limit:
                result.append((top, line, item, size, bold, pad, limit, first))
                first = False
                top += 16
                line = word
            else:
                line = next_line
        result.append((top, line, item, size, bold, pad, limit, first))
        top += 21 if step else 20
    return result, top


def _raster(c, ui, rect, items, scroll, active):
    x, y, w, h = rect
    width, height = w - 44, max(1, h - 58)
    c.save()
    try:
        layout, total = _layout(c, ui, width, items)
        extent = max(0, total - height)
        offset = min(max(0, scroll), extent)
        ui.glass(c, rect, panel=True)
        tint = ui.MINT if active else ui.CYAN
        ui.ink(c, tint, 0.15)
        c.arc(x + 24, y + 23, 7, 0, math.tau)
        c.fill()
        ui.ink(c, tint)
        c.arc(x + 24, y + 23, 3.2, 0, math.tau)
        c.fill()
        ui.label(c, x + 40, y + 28, TITLE, 15, ui.MIST, True)
        ui.label(c, x + w - 24, y + 28, "×", 18, ui.SILVER, center=True)
        ui.ink(c, ui.SILVER, 0.18)
        c.set_line_width(1)
        ui.line(c, (x + 18, y + 41.5), (x + w - 18, y + 41.5))
        if extent:
            thumb = max(16, height * height / total)
            start = y + 48 + (height - thumb) * offset / extent
            ui.ink(c, ui.CYAN, 0.5)
            c.set_line_width(2)
            ui.line(c, (x + w - 10, start), (x + w - 10, start + thumb))
        c.rectangle(x + 18, y + 48, w - 36, height)
        c.clip()
        for top, text, item, size, bold, pad, limit, first in layout:
            baseline = y + 62 + top - offset
            if baseline < y + 48 or baseline > y + 46 + height:
                continue
            accent = getattr(ui, item.accent)
            if pad and first:
                ui.ink(c, accent)
                c.arc(x + 25, baseline - 4, 2.7, 0, math.tau)
                c.fill()
            ink = accent if item.kind in ("section", "hint", "body") else ui.MIST
            ui.label(c, x + 21 + pad, baseline, text, size, ink, bold, limit=limit)
            if first and item.note:
                c.select_font_face(ui.FACE, 0, 0)
                c.set_font_size(11)
                right = x + w - 23 - c.text_extents(item.note).x_advance
                ui.label(c, right, baseline, item.note, 11, ui.SILVER)
        return extent
    finally:
        c.restore()


def _reader():
    if hasattr(activity, "trail"):
        return activity
    # A still-running v1 shell can have the old feed module cached. Load the
    # matching owner-installed sibling separately, leaving that module intact.
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().with_name("francis_activity.py")
    spec = importlib.util.spec_from_file_location("orb_panel_events", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sample(ref):
    # The timer renews visibility even on a paused map. Release the feed
    # between samples so a renderer reload can retire both worker and timer.
    while (feed := ref()) is not None and time.monotonic() < feed._until:
        feed._refresh()
        del feed
        time.sleep(strip.POLL)


class Feed(strip.Feed):
    def __init__(self):
        super().__init__()
        self.reader = _reader()
        self._bundle = None, (), ()
        self._cache = None
        self._timer = False
        self._clock = None
        self._window_size = None
        self._last_paint = 0.0
        self._last_frame = 0.0

    def _visible(self, now):
        self._until = now + 2
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(
                target=_sample, args=(weakref.ref(self),), name="orb-map-activity", daemon=True
            )
            try:
                self._worker.start()
            except RuntimeError:
                self._worker = None

    def _refresh(self):
        started = time.monotonic()
        rows = tuple(self.reader.read())
        trail = tuple(self.reader.trail())
        with self._publish:
            previous = self._bundle[0]
            if previous is None or started >= previous:
                self._bundle = started, rows, trail

    def _current(self):
        stamp, rows, trail = self._bundle
        delta = time.monotonic() - stamp if stamp is not None else strip.STALE + 1
        if not 0 <= delta <= strip.STALE:
            return (), (), True
        rows = tuple(dict(r, age=r["age"] + delta) for r in rows)
        if trail:
            # A writer can cross the two short reads. Never show incompatible
            # live phases for the same Reply.
            current = next((row for row in rows if row["live"] and row["lane"] == "reply"), None)
            last = trail[-1]
            if last["live"] != bool(current) or (
                current and (current["phase"] != last["phase"] or current["engine"] != last["engine"])
            ):
                trail = ()
            else:
                trail = tuple(
                    dict(step, age=step["age"] + delta, duration=step["duration"] + (delta if step["live"] else 0.0))
                    for step in trail
                )
        return rows, trail, False

    def _view(self):
        rows, _, stale = self._current()
        return rows, stale

    def _content(self):
        rows, trail, stale = self._current()
        return lines(rows, trail, stale, time.time()), any(r["live"] for r in rows)

    def inspect(self):
        self._refresh()
        items, _ = self._content()
        return TITLE, ActivityRows((item.text + "  " + item.note).strip() for item in items)

    def limit(self, rect, detail, cairo, ui):
        if not isinstance(detail[1], ActivityRows):
            return None
        _, _, w, h = rect
        c = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        _, total = _layout(c, ui, w - 44, self._content()[0])
        return max(0, total - max(1, h - 58))

    def inspector(self, c, rect, detail, ui):
        self._cache = None
        if not isinstance(detail[1], ActivityRows):
            return False
        scroll = detail[2] if len(detail) > 2 else 0
        items, active = self._content()
        _raster(c, ui, rect, items, scroll, active)
        # Retain only the dedicated offscreen inspector tile, never a whole
        # map surface. The host composites this tile after drawing the strip.
        x, y, w, h = rect
        surface = c.get_target()
        if (
            getattr(surface, "get_width", lambda: 0)() == math.ceil(w) + 5
            and surface.get_height() == math.ceil(h) + 5
            and c.user_to_device(x, y) == (2, 2)
        ):
            self._cache = (c, rect, scroll, ui, items, active)
        return True

    def _repaint(self):
        if self._cache is None:
            return
        c, rect, scroll, ui, previous, previous_active = self._cache
        items, active = self._content()
        if (items, active) == (previous, previous_active):
            return
        c.save()
        c.set_operator(0)  # cairo.OPERATOR_CLEAR on the private tile
        c.paint()
        c.restore()
        _raster(c, ui, rect, items, scroll, active)
        self._cache = (c, rect, scroll, ui, items, active)

    def _pulse(self, window):
        # A paused map may receive no graph damage at all. Request only
        # changed HUD rectangles, without waking the whole animation.
        w, h = window.get_allocated_width(), window.get_allocated_height()
        box = activity_rect(w, h)
        if not window.get_mapped() or not box or (w, h) != self._window_size:
            self._timer = False
            self._clock = None
            self._cache = None
            return False
        self._visible(time.monotonic())
        status = strip._summary(*self._view())
        if status != self._clock:
            self._clock = status
            window.queue_draw_area(*box)
        if self._cache:
            _, rect, _, _, items, live = self._cache
            if self._content() != (items, live):
                window.queue_draw_area(*rect)
        return True

    def _clock_for_map(self, w, h):
        # Resolve only this GTK process's own overlay. No global screen
        # capture, pointer observation or second event loop.
        self._window_size = w, h
        if self._timer or threading.current_thread() is not threading.main_thread():
            return
        gtk = sys.modules.get("gi.repository.Gtk")
        glib = sys.modules.get("gi.repository.GLib")
        if not gtk or not glib or not activity_rect(w, h):
            return
        for window in gtk.Window.list_toplevels():
            if window.get_title() != "Francis Orb — Linux Overlay" or not window.get_mapped():
                continue
            if (window.get_allocated_width(), window.get_allocated_height()) != (w, h):
                continue
            # A renderer replacement must not keep the old feed alive.
            ref = weakref.ref(self)

            def pulse():
                feed = ref()
                return feed is not None and feed._pulse(window)

            self._timer = bool(glib.timeout_add(250, pulse))
            break

    def paint(self, c, w, h, ui):
        super().paint(c, w, h, ui)
        now = time.monotonic()
        if self._cache and (self._bundle[0] != self._last_paint or now - self._last_frame >= 0.25):
            self._last_paint = self._bundle[0]
            self._last_frame = now
            self._repaint()
        self._clock_for_map(w, h)
