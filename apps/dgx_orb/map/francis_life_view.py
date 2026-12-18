"""A read-only life journal that keeps recorded events separate from proposed checks."""

from dataclasses import dataclass, replace
import time

import francis_life_state as state
import francis_live_panel as panel
import francis_synapses as synapses
import francis_work_map as work


KEY = "francis-life"
TITLE = "Life journal"
SLOT = (0.05, 0.41, -0.06)
PHASES = {
    "waiting": "Waiting",
    "paused": "Paused",
    "offline": "Offline",
    "preparing": "Preparing",
    "choosing": "Choosing",
    "reflecting": "Reflecting",
}


def member(node):
    return node.key == KEY and node.parent == "francis" and node.source is None


def place(world, branches):
    # The same coordinates drive graph rendering, clicks and the projected overlay.
    if KEY in world and (KEY, False) in branches.get("francis", ()):
        world[KEY] = SLOT


class LifeRows(panel.ActivityRows):
    """A journal inspector without work tabs or their hit zones."""


class _LifeStyle:
    """Retain the host's original glass, contrast and hit boxes."""

    def __init__(self, ui, phase=None, box=None):
        self.ui, self.phase, self.box = ui, phase, box

    def __getattr__(self, name):
        return getattr(self.ui, name)

    def label(self, c, x, y, text, size, color, *args, **kwargs):
        # Change the two quiet labels at paint time instead of drawing over
        # translucent text. Leave all six lane glyphs and active labels intact.
        if self.phase and text in ("QUIET", "No active work"):
            left, top, width, height = self.box
            c.save()
            try:
                c.rectangle(left + 33, top + 4, width - 33 - (154 if width >= 465 else 8), height - 8)
                c.clip()
                if text == "QUIET":
                    text, color, size = "JOURNAL", work.graph.SEA, 10
                else:
                    text = PHASES[self.phase]
                return self.ui.label(c, x, y, text, size, color, *args, **kwargs)
            finally:
                c.restore()
        if not self.phase and size == 15 and text == panel.TITLE:
            text = TITLE
        self.ui.label(c, x, y, text, size, color, *args, **kwargs)


@dataclass(frozen=True)
class Snapshot:
    phase: str
    items: tuple
    summary: tuple

    @property
    def active(self):
        return self.phase in state.PHASES


def _entries(records):
    """Show the four most recent distinct entries, with real dates only."""
    seen = set()
    for entry in records:
        fact = entry["fact"]
        outcome = entry.get("outcome", "")
        possibility = entry.get("possibility", "")
        check = entry.get("check", "")
        details = entry["date"], fact, outcome, possibility, check
        if not fact or details in seen:
            continue
        seen.add(details)
        actual = [
            panel.Line("section", "RECORDED", entry["date"], "CYAN"),
            panel.Line("title", fact),
        ]
        if outcome:
            actual.append(panel.Line("body", "Outcome · " + outcome))
        proposed = []
        if possibility:
            proposed.extend(
                (panel.Line("section", "WHAT IF", entry.get("reviewed", "")), panel.Line("body", possibility))
            )
        if check:
            proposed.extend((panel.Line("section", "PROPOSED CHECK", "Not run"), panel.Line("body", check)))
        yield actual, proposed
        if len(seen) == 4:
            return


def _read():
    data = state.view()
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return None
    phase = data["phase"]
    label = PHASES[phase]
    if phase in state.PHASES and data.get("engine") in work.strip.ENGINES:
        label += " · " + work.strip.ENGINES[data["engine"]]
    # The accelerated clock is solely for reviews. Dates and outcomes come
    # directly from the journal, never from that clock or an inference.
    items = []
    if data.get("local_time"):
        items.append(panel.Line("headline", "Local time", data["local_time"]))
    if data.get("sim_time") and data.get("sim_day") is not None:
        items.append(panel.Line("headline", "Review clock · 7×", f"Day {data['sim_day']} · {data['sim_time']}"))
    items.append(panel.Line("hint", "Status", label, "CYAN"))
    if phase == "waiting" and data.get("next_local") is not None:
        items.append(panel.Line("hint", "Next window", data["next_local"] or "Due now", "CYAN"))
    latest = ()
    for actual, proposed in _entries(data["entries"]):
        if not latest:
            latest = actual
        items.extend(actual)
        items.extend(proposed)
    if not latest:
        latest = (panel.Line("body", "No entries recorded yet"),)
        items.extend(latest)
    heading = panel.Line("section", TITLE.upper(), label, "MINT" if phase in state.PHASES else "CYAN")
    return Snapshot(phase, tuple(items), (heading, *latest))


class Feed(synapses.Feed):
    def __init__(self):
        super().__init__()
        self._life = None, None, None
        self._life_areas = ()
        self._life_lit = False
        self._life_phase = None

    def enable(self):
        # Older renderers keep the same-user channel cached across hot reloads.
        import francis_focus

        if "life" not in francis_focus.TOPICS:
            francis_focus.TOPICS = francis_focus.TOPICS | {"life"}
        super().enable()

    def _refresh(self):
        super()._refresh()
        started = time.monotonic()
        try:
            current = _read()
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            current = None
        with self._publish:
            stamp, previous, onset = self._life
            if stamp is not None and started < stamp:
                return
            # Opening the map, reconnecting and polling the same phase are not new reviews.
            if not current or not current.active or not previous or started - stamp > work.strip.STALE:
                onset = None
            elif current.phase != previous.phase:
                onset = started
            self._life = started, current, onset

    def _reading(self):
        stamp, current, onset = self._life
        now = time.monotonic()
        if stamp is None or not 0 <= now - stamp <= work.strip.STALE:
            return None, 0
        power = 1 - (now - onset) / 0.65 if onset is not None else 0
        return current, max(0, min(1, power))

    def nodes(self, node):
        # Keep GPU buffers and search stable. No entry text enters the graph.
        return [*super().nodes(node), node(KEY, "francis", TITLE, "Recorded events and proposed checks", "surface")]

    def paint(self, c, w, h, ui):
        current, _ = self._reading()
        box = work.activity_rect(w, h)
        if box and current and current.active:
            ui = _LifeStyle(ui, current.phase, box)
        super().paint(c, w, h, ui)

    def _details(self, lane):
        view, active = super()._details(lane)
        if lane is None and (current := self._reading()[0]):
            items = view.items if active or not current.active else ()
            view = replace(view, items=(*items, *current.summary))
            active = active or current.active
        return view, active

    def _life_content(self):
        current, _ = self._reading()
        if not current:
            return (panel.Line("headline", "Journal unavailable"),), False
        return current.items, current.active

    def _content(self):
        return self._life_content() if self._lane == KEY else super()._content()

    def inspect(self, key=work.KEY):
        if key != KEY:
            return super().inspect(key)
        items, _ = self._life_content()
        return TITLE, LifeRows((row.text + "  " + row.note).strip() for row in items)

    def inspector(self, c, rect, detail, ui):
        if not isinstance(detail[1], LifeRows):
            return super().inspector(c, rect, detail, ui)
        self._lane = KEY
        return panel.Feed.inspector(self, c, rect, detail, _LifeStyle(ui))

    def limit(self, rect, detail, cairo, ui):
        if not isinstance(detail[1], LifeRows):
            return super().limit(rect, detail, cairo, ui)
        c = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        _, total = panel._layout(c, ui, rect[2] - 44, self._life_content()[0])
        return max(0, total - max(1, rect[3] - 58))

    def _repaint(self):
        if self._lane == KEY:
            return panel.Feed._repaint(self)
        return super()._repaint()

    def present(self, c, w, h, frame, shift, selected, ui, node):
        current, power = self._reading()
        active = current and current.active
        factory = node
        if active:
            # The selected activity hub also has its own status caption.
            # All six work lanes keep their actual captions and colors.
            def factory(key, parent, title, detail, kind):
                if key == work.KEY and detail == "No active work":
                    detail = "Journal · " + PHASES[current.phase]
                return node(key, parent, title, detail, kind)

        super().present(c, w, h, frame, shift, selected, ui, factory)
        self._life_areas = ()
        self._life_lit = False
        position = synapses._point(frame, KEY, shift, w, h)
        if not position:
            return
        if (active or selected == KEY) and not any(member(n) for n in frame.get("nodes", ())):
            return
        if selected == KEY and self.focus[1] == "map":
            self.focus = self.focus[0], "life"
        points = (position, synapses._point(frame, work.KEY, shift, w, h))
        shown = [p for p in points if p and 136 <= p[1] < h - 91]
        self._life_areas = tuple((int(x) - 16, int(y) - 16, 33, 33) for x, y in shown)
        if active:
            c.save()
            try:
                if position in shown:
                    work.graph._light(c, position, work.graph.SEA, 4.25, 0.95)
                if power:
                    for point in shown:
                        work.graph._light(c, point, work.graph.SEA, 13, 0.85 * power, False, 1.75)
            finally:
                c.restore()
            self._life_lit = bool(power)

    def _leave(self):
        super()._leave()
        self._life_areas = ()
        self._life_lit = False
        self._life_phase = None

    def _pulse(self, window):
        if not super()._pulse(window):
            return False
        current, power = self._reading()
        phase = current.phase if current and current.active else None
        changed = phase != self._life_phase
        if changed:
            self._life_phase = phase
            window.queue_draw_area(*work.activity_rect(*self._window_size))
        if self._life_lit or power or changed:
            for area in self._life_areas:
                window.queue_draw_area(*area)
        return True
