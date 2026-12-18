"""A read-only journal of recorded events, proposed checks and evidence from local work."""

from dataclasses import dataclass, replace
import hashlib
import re
import textwrap
import time

import francis_delivery as delivery
import francis_growth as growth
import francis_lesson_view as lessons
import francis_life_state as state
import francis_live_panel as panel
import francis_overview as overview
import francis_synapses as synapses
import francis_work_map as work
import francis_capability_view as capview


KEY = "francis-life"
TITLE = "Life journal"
SLOT = (0.05, 0.41, -0.06)
STAGES = ("Testing", "Installing", "Verifying", "Pushing", "Checking GitHub")
READ_ERRORS = (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError)
PHASES = {
    "waiting": "Waiting",
    "paused": "Paused",
    "offline": "Offline",
    "preparing": "Preparing",
    "choosing": "Choosing",
    "reflecting": "Reflecting",
    "rehearsing": "Rehearsing",
    "checking": "Checking",
    "verifying": "Verifying",
    "writing": "Writing",
    "archiving": "Encrypting",
}
WORK_STATES = {
    "planned": "Planned",
    "checking": "Check started",
    "verified": "Evidence verified",
    "saved": "Saved privately",
    "incomplete": "Incomplete",
}


def member(node):
    return node.source is None and (
        (node.key == KEY and node.parent == "francis")
        or (
            node.parent == KEY and node.kind == "receipt" and bool(re.fullmatch("francis-brief-[a-f0-9]{24}", node.key))
        )
        or lessons.member(node)
    )


def place(world, branches):
    # The same coordinates drive graph rendering, clicks and the projected overlay.
    if KEY in world and (KEY, False) in branches.get("francis", ()):
        world[KEY] = SLOT
        lessons.place(world, branches)


class LifeRows(panel.ActivityRows):
    """A journal inspector without work tabs or their hit zones."""

    key = KEY


class _LifeStyle:
    """Retain the host's original glass, contrast and hit boxes."""

    def __init__(self, ui, reading=None, box=None):
        self.ui, self.reading, self.box = ui, reading, box

    def __getattr__(self, name):
        return getattr(self.ui, name)

    def label(self, c, x, y, text, size, color, *args, **kwargs):
        # Change the two quiet labels at paint time instead of drawing over
        # translucent text. Leave all six lane glyphs and active labels intact.
        if self.reading and text in ("QUIET", "No active work"):
            left, top, width, height = self.box
            c.save()
            try:
                c.rectangle(left + 33, top + 4, width - 33 - (154 if width >= 465 else 8), height - 8)
                c.clip()
                if text == "QUIET":
                    text, color, size = self.reading.source.upper(), work.graph.SEA, 10
                else:
                    text = self.reading.caption
                return self.ui.label(c, x, y, text, size, color, *args, **kwargs)
            finally:
                c.restore()
        if not self.reading and size == 15 and text == panel.TITLE:
            text = TITLE
        self.ui.label(c, x, y, text, size, color, *args, **kwargs)


@dataclass(frozen=True)
class Snapshot:
    phase: str = ""
    items: tuple = ()
    summary: tuple = ()
    stage: str = ""
    engine: str = ""
    installed: str = ""
    pushed: str = ""
    renderer: str = ""
    status: str = ""
    when: str = ""
    task: str = ""
    result: str = ""
    briefs: tuple = ()
    outlook: growth.Outlook = growth.Outlook()
    purpose: str = ""
    next_aim: str = ""
    next_subject: str = ""
    step: lessons.Step | None = None
    weights: tuple = ()

    @property
    def active(self):
        return bool(self.stage) or self.phase in state.PHASES

    @property
    def source(self):
        return "Update" if self.stage else "Journal" if self.phase else ""

    @property
    def caption(self):
        return self.stage or PHASES.get(self.phase, "")

    @property
    def signals(self):
        return self.stage, self.phase if self.phase in state.PHASES else ""


def _delivery():
    """Only a verified running stage is live. Last results and revisions stay quiet."""
    row = delivery.read()
    if not isinstance(row, dict):
        return Snapshot()
    stage = row.get("active", "")
    if stage and stage not in STAGES:
        return Snapshot()
    status, when = row.get("status", ""), row.get("when", "")
    if not all(isinstance(s, str) and s.isprintable() and len(s) <= 48 for s in (stage, status, when)):
        return Snapshot()
    lines = []
    if label := stage or status:
        lines.append(panel.Line("headline", label))
    revisions = {}
    for name, title in (("installed", "Installed"), ("pushed", "Pushed"), ("renderer", "Renderer")):
        revision = row.get(name, "")
        pattern = "[a-f0-9]{12}" if name == "renderer" else "[a-f0-9]{7,12}"
        if isinstance(revision, str) and re.fullmatch(pattern, revision):
            revisions[name] = revision
            lines.append(panel.Line("body", title, revision))
    if not lines:
        return Snapshot()
    heading = panel.Line("section", "CODE UPDATE", when, "MINT" if stage else "CYAN")
    progress = (heading, *lines)
    return Snapshot(items=progress, summary=progress, stage=stage, status=status, when=when, **revisions)


def _work(action):
    """Only the live phase drives the HUD. A work record describes a separate, scoped step."""
    if not isinstance(action, dict):
        return (), ()

    def field(name):
        value = action.get(name)
        return value.strip() if isinstance(value, str) and value.isprintable() else ""

    status = field("status")
    if status not in WORK_STATES:
        return (), ()
    plan, when = field("plan"), field("when")
    observed = field("observed") if status != "planned" else ""
    complete = status in ("verified", "saved") and bool(observed)
    label = WORK_STATES[status]
    if status == "verified" and not observed:
        label = "No observation"
    lines = [
        panel.Line("section", "LOCAL WORK", when, "CYAN"),
        panel.Line("hint", "Plan · " + plan if plan else "Status", label, "CYAN"),
    ]
    if expected := field("expected"):
        lines.append(panel.Line("body", "Expected · " + expected))
    if observed:
        lines.append(panel.Line("title", ("Observed · " if complete else "Partial observation · ") + observed))
        if verdict := field("verdict"):
            lines.append(panel.Line("body", "Finding · " + verdict))
    if status == "saved" and (artifact := field("artifact")):
        # Never expose a private directory, URL or action target on the map.
        name = artifact.replace("\\", "/").rsplit("/", 1)[-1]
        if name and name not in (".", "..") and "://" not in artifact:
            lines.append(panel.Line("hint", "Private file · " + name, "", "CYAN"))
    if follow_up := field("next"):
        lines.append(panel.Line("hint", "Suggested next · " + follow_up))
    summary = ()
    if complete:
        summary = (
            panel.Line("section", "LOCAL RESULT", when, "CYAN"),
            panel.Line("body", textwrap.shorten(observed, width=112, placeholder="…")),
        )
    return tuple(lines), summary


def _entries(records):
    """Show the four most recent distinct entries, with real dates only."""
    seen = set()
    for entry in records:
        fact = entry["fact"]
        outcome = entry.get("outcome", "")
        possibility = entry.get("possibility", "")
        check = entry.get("check", "")
        action, summary = _work(entry.get("work"))
        details = entry["date"], fact, outcome, possibility, check, action
        if not fact or details in seen:
            continue
        seen.add(details)
        actual = [panel.Line("section", "RECORDED", entry["date"], "CYAN"), panel.Line("title", fact)]
        if outcome:
            actual.append(panel.Line("body", "Outcome · " + outcome))
        if entry.get("intent"):
            actual.append(panel.Line("body", "Purpose · " + entry["intent"]))
        proposed = []
        if possibility:
            proposed.extend(
                (panel.Line("section", "WHAT IF", entry.get("reviewed", "")), panel.Line("body", possibility))
            )
        if check:
            proposed.extend((panel.Line("section", "PROPOSED CHECK"), panel.Line("body", check)))
        yield actual, proposed, action, summary
        if len(seen) == 4:
            return


def _journal(update):
    data = state.view()
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return None
    phase = data["phase"]
    label = PHASES[phase]
    engine = data.get("engine", "") if phase in state.PHASES else ""
    if engine in work.strip.ENGINES:
        label += " · " + work.strip.ENGINES[engine]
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
    items.extend(update.items)
    outlook = growth.read() if phase not in ("paused", "offline") else growth.Outlook()
    weights = lessons.weight_results() if phase not in ("paused", "offline") else ()
    if weights:
        items.extend(weights[0][1])
    active = next((e for e in data["entries"] if e.get("active")), None)
    candidate = next((e for e in data["entries"] if outlook.target and e.get("source") == outlook.target), None)
    purpose = active.get("intent", "") if active and phase in state.PHASES else ""
    next_aim = next_subject = ""
    if purpose:
        items.extend(
            (
                panel.Line("section", "CURRENT PURPOSE", "", "MINT"),
                panel.Line("title", purpose),
                panel.Line("body", active["fact"]),
            )
        )
    elif candidate and phase == "waiting":
        next_aim = candidate.get("intent", "")
        next_subject = candidate["fact"]
        items.extend(
            (
                panel.Line("section", "NEXT REVIEW CANDIDATE", "", "CYAN"),
                panel.Line("title", next_aim),
                panel.Line("body", next_subject),
            )
        )
    if outlook.system:
        items.append(panel.Line("section", "SYSTEM REVIEW", "", "CYAN"))
        items.extend(panel.Line("body", line) for line in outlook.system.describe())
    if outlook.topics:
        items.append(panel.Line("section", "PRACTICE", "", "CYAN"))
        for goal in outlook.goals:
            items.append(panel.Line("title", growth.TITLES[goal.topic]))
            items.extend(panel.Line("body", line) for line in goal.describe())
        if outlook.continuous:
            items.append(panel.Line("title", growth.TITLES[outlook.continuous.topic]))
            items.extend(panel.Line("body", line) for line in outlook.continuous.describe())
        if outlook.daytime:
            items.append(panel.Line("title", growth.TITLES["capability"]))
            items.extend(panel.Line("body", line) for line in outlook.daytime.describe())
        if outlook.topic:
            practice_label = "Chosen for tonight · " if outlook.basis == "requested" else "Possible lesson · "
            items.append(panel.Line("title", practice_label + growth.TITLES[outlook.topic]))
            items.append(panel.Line("body", growth.REASONS[outlook.basis]))
        if outlook.history:
            last = outlook.history[0]
            items.append(panel.Line("hint", growth.TITLES[last.topic], last.day, "CYAN"))
            items.append(panel.Line("body", last.decision))
            items.extend(panel.Line("body", s) for s in last.results())
    latest = result = ()
    for actual, proposed, action, summary in _entries(data["entries"]):
        if not latest:
            latest = actual
        if not result and summary:
            result = summary
        items.extend(actual)
        items.extend(proposed)
        items.extend(action)
    if not latest:
        latest = (panel.Line("body", "No entries recorded yet"),)
        items.extend(latest)
    heading = panel.Line("section", TITLE.upper(), label, "MINT" if phase in state.PHASES else "CYAN")
    task = {
        "checking": "Checking evidence",
        "rehearsing": "Rehearsing the check",
        "verifying": "Verifying local records",
        "writing": "Saving a private brief",
        "archiving": "Encrypting a verified brief",
    }.get(phase, label)
    briefs = []
    for entry in data["entries"]:
        action = entry.get("work") or {}
        if not isinstance(action, dict):
            continue
        if phase == "checking" and action.get("status") == "checking" and "ATOM" in action.get("plan", ""):
            task = "Reading ATOM’s public homepage"
        name = action.get("artifact", "")
        if action.get("status") == "saved" and isinstance(name, str) and (match := state._REPORT.fullmatch(name)):
            title = {"atom-access": "ATOM access", "goal": "First experiment", "review": "Evidence review"}[
                match[0].rsplit("-", 1)[0]
            ]
            key = "francis-brief-" + hashlib.sha256(name.encode()).hexdigest()[:24]
            briefs.append((key, title, action.get("saved_at", 0), _work(action)[0], action.get("when", "")))
    briefs = tuple(sorted(briefs, key=lambda b: b[2], reverse=True)[:4])
    saved = briefs[0][1] + " saved · " + briefs[0][4] if briefs else ""
    return replace(
        update,
        phase=phase,
        engine=engine,
        items=tuple(items),
        summary=(*update.summary, heading, *latest, *result),
        task=task,
        result=saved,
        briefs=briefs,
        outlook=outlook,
        weights=weights,
        purpose=purpose,
        next_aim=next_aim,
        next_subject=next_subject,
    )


def _read():
    # Both reads are background-only. A missing source never hides the other.
    try:
        update = _delivery()
    except READ_ERRORS:
        update = Snapshot()
    try:
        journal = _journal(update)
    except READ_ERRORS:
        journal = None
    if journal or not update.items:
        return journal
    return replace(update, items=(*update.items, panel.Line("body", "Journal unavailable")))


class Feed(synapses.Feed):
    def __init__(self):
        super().__init__()
        self._life = None, None, None
        self._life_areas = ()
        self._life_lit = False
        self._life_phase = None
        self.connections = overview.Connections()
        self.motion = overview.Motion()
        self._shown = None
        self._damage = None
        self._selected = False
        self._catalog = (None, {})
        self._calls = (None, ())
        self.capability_caption = None
        self.watch = (state.ROOT, delivery.ROOT)

    def observe(self, nodes, relationships):
        now = time.monotonic()
        self.connections.observe(nodes, relationships, now)
        self._catalog = now, capview.index(nodes)

    def _cap_edges(self, now, rows, current):
        stamp, registry = self._catalog
        if stamp is None or not 0 <= now - stamp <= overview.FRESH:
            return ()
        seen, keys = self._calls
        if seen is None or not 0 <= now - seen <= 1:
            keys = ()
        calls = capview.active(registry, keys, rows, current)
        if not current:
            return calls
        practice = lessons.active(current.outlook, keys, current.step if keys else None)
        return (*practice, *calls)

    def _paths(self, now, reading=None):
        current, _ = reading or self._reading()
        rows, _, stale = self._current()
        active, new, late = overview.reading(self.connections, rows, current, now)
        edges = self._cap_edges(now, rows, current)
        # A foreground turn always leads, even as a practice batch yields.
        paths = sorted((*edges, *active), key=lambda edge: work.lanes.KEYS["reply"] not in (edge.a, edge.b))
        return (tuple(paths), new, late), stale, current

    def compact(self, c, width, height):
        super().compact(c, width, height)
        now = time.monotonic()
        self.motion.draw(c, width, height, self._paths(now)[0], now)

    def blocked(self, w, h):
        items = super().blocked(w, h)
        for selected in (False, True):
            if box := overview.rect(w, h, selected):
                x, y, width, height = box
                items.append((x - 5, y - 5, x + width + 5, y + height + 5))
        return items

    def enable(self):
        # Older renderers keep the same-user channel cached across hot reloads.
        import francis_focus

        francis_focus.TOPICS = francis_focus.TOPICS | {"life", *("lesson." + t for t in growth.TITLES)}
        super().enable()

    def _refresh(self):
        super()._refresh()
        started = time.monotonic()
        calls = capview.calls.read()
        current = _read()
        if current and (step := lessons.live_step(calls)):
            current = replace(current, step=step)
        with self._publish:
            stamp, previous, onset = self._life
            if stamp is not None and started < stamp:
                return
            # Completion of an update must not replay an ongoing journal review.
            if not current or not current.active or stamp is None or started - stamp > work.strip.STALE:
                onset = None
            elif current.stage and (not previous or current.stage != previous.stage):
                onset = started
            elif previous and previous.phase and current.phase in state.PHASES and current.phase != previous.phase:
                onset = started
            elif not previous or current.signals != previous.signals:
                onset = None
            self._calls = started, calls
            self._life = started, current, onset

    def _reading(self):
        stamp, current, onset = self._life
        now = time.monotonic()
        if stamp is None or not 0 <= now - stamp <= work.strip.STALE:
            return None, 0
        if current and current.step and now - stamp > 1:
            current = replace(current, step=None)
        power = 1 - (now - onset) / 0.65 if onset is not None else 0
        return current, max(0, min(1, power))

    def nodes(self, node):
        # Practice and brief nodes follow retained evidence, never a timer.
        nodes = [
            *super().nodes(node),
            *capview.local_nodes(node),
            node(KEY, "francis", TITLE, "Recorded events, plans and results", "surface"),
        ]
        current, _ = self._reading()
        if current:
            nodes.extend(lessons.nodes(node, current.outlook))
            for key, title, stamp, _, _ in current.briefs:
                nodes.append(node(key, KEY, title, "Private brief", "receipt", stamp, None))
        return nodes

    def paint(self, c, w, h, ui):
        main = self._presented
        style = ui
        current, _ = self._reading()
        box = work.activity_rect(w, h)
        if box and current and current.active:
            ui = _LifeStyle(ui, current, box)
        super().paint(c, w, h, ui)
        if main and self._shown and (w, h) == self._shown[:2] and (area := overview.rect(w, h, self._selected)):
            overview.panel(c, style, area, *self._shown[2:], quiet=lessons.idle)

    def _details(self, lane):
        view, active = super()._details(lane)
        if lane is None:
            edges = self._cap_edges(time.monotonic(), self._current()[0], self._reading()[0])
            if edges:
                items = (panel.Line("section", "ACTIVE CAPABILITIES", "", "MINT"),)
                for edge in edges:
                    items += (panel.Line("headline", edge.title, "", "MINT"), panel.Line("body", edge.detail))
                view = replace(view, items=(*items, *(view.items if active else ())))
                active = True
        if lane is None and (current := self._reading()[0]):
            items = view.items if active or not current.active else ()
            if current.step and current.step.phase == "waiting" and not active:
                items = (panel.Line("headline", current.step.detail),)
            if current.purpose:
                items = (
                    *items,
                    panel.Line("section", "CURRENT PURPOSE", "", "MINT"),
                    panel.Line("body", current.purpose),
                )
            view = replace(view, items=(*items, *current.summary))
            active = active or current.active
        if lane == "model" and (current := self._reading()[0]) and current.step:
            step = current.step
            active = step.phase != "waiting"
            items = (
                panel.Line("headline", growth.TITLES[step.topic]),
                panel.Line("body", step.detail, "", "MINT" if active else "SILVER"),
            )
            view = replace(view, items=items)
        return view, active

    def _life_content(self, key=KEY):
        current, _ = self._reading()
        if not current:
            return (panel.Line("headline", "Journal unavailable"),), False
        if key != KEY and not lessons.topic(key):
            for ident, title, _, lines, _ in current.briefs:
                if key == ident:
                    return (panel.Line("headline", title), *lines), False
            return (panel.Line("headline", "Brief no longer verified"),), False
        topic = lessons.topic(key)
        items = lessons.lines(current.outlook, topic, key) if topic else current.items
        if topic and key == lessons.PREFIX + topic and (result := dict(current.weights).get(topic)):
            items = (items[0], *result, *items[1:])
        step = current.step
        if step and (not topic or step.topic == topic):
            running = step.phase != "waiting"
            head = panel.Line("section", "LIVE PRACTICE" if running else "WAITING", "", "MINT" if running else "CYAN")
            return (
                head,
                panel.Line("headline", growth.TITLES[step.topic]),
                panel.Line("body", step.detail),
                *items,
            ), running
        return items, current.active if not topic else False

    def _content(self):
        return (
            self._life_content(self._lane)
            if self._lane == KEY or str(self._lane).startswith("francis-brief-") or lessons.topic(self._lane)
            else super()._content()
        )

    def inspect(self, key=work.KEY):
        if key != KEY and not key.startswith("francis-brief-") and not lessons.topic(key):
            return super().inspect(key)
        items, _ = self._life_content(key)
        rows = LifeRows((row.text + "  " + row.note).strip() for row in items)
        rows.key = key
        return TITLE, rows

    def inspector(self, c, rect, detail, ui):
        if not isinstance(detail[1], LifeRows):
            return super().inspector(c, rect, detail, ui)
        self._lane = detail[1].key
        return panel.Feed.inspector(self, c, rect, detail, _LifeStyle(ui))

    def limit(self, rect, detail, cairo, ui):
        if not isinstance(detail[1], LifeRows):
            return super().limit(rect, detail, cairo, ui)
        c = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        _, total = panel._layout(c, ui, rect[2] - 44, self._life_content(detail[1].key)[0])
        return max(0, total - max(1, rect[3] - 58))

    def _repaint(self):
        if self._lane == KEY or str(self._lane).startswith("francis-brief-") or lessons.topic(self._lane):
            return panel.Feed._repaint(self)
        return super()._repaint()

    def present(self, c, w, h, frame, shift, selected, ui, node):
        now = time.monotonic()
        reading = self._reading()
        current, power = reading
        self._shown = (w, h, *self._paths(now, reading))
        paths, stale = self._shown[2:4]
        active = current and current.active
        step = current and current.step

        def factory(key, parent, title, detail, kind):
            if active and key == work.KEY and detail == "No active work":
                detail = current.source + " · " + current.caption
            if step and step.phase.startswith("case") and key == work.lanes.KEYS["model"] and kind == "live":
                detail = step.engine.title() + " · Case " + step.phase[-1] + "/6"
            return node(key, parent, title, detail, kind)

        caps = tuple(edge for edge in paths[0] if edge.kind == "capability")
        self.capability_caption = capview.caption(caps, frame.get("cap_focus") and not paths[0] and not stale)
        if paths[0] and work.lanes.KEYS["reply"] in (paths[0][0].a, paths[0][0].b):
            lead = paths[0][0]
            label = lead.title + " · " + lead.detail.removeprefix("Local · ")
            self.capability_caption = "LIVE", label, ""
        elif current and current.step and (current.step.phase != "waiting" or not paths[0]):
            self.capability_caption = current.step.caption
        elif practice := next((e for e in paths[0] if e.kind == "practice"), None):
            self.capability_caption = (
                "LIVE",
                ("Practicing" if lessons.topic(practice.b) else "Applying") + " · " + practice.title,
                "",
            )
        elif paths[0] and not caps and not active:
            lead = paths[0][0]
            self.capability_caption = "LIVE", lead.title + " · " + lead.detail, ""
        self._selected = bool(selected)
        if self._damage is None:
            self._damage = self._shown[2:]
        self.motion.sample(self._shown[2], now)
        overview.draw(c, w, h, frame, shift, synapses._point, self._shown[2], selected, now)
        self.motion.project(c, w, h, frame, shift, synapses._point, self._shown[2], now)
        self.motion.watch()
        self._cap_boxes = capview.draw(c, ui, w, h, frame, shift, selected, caps, self.blocked(w, h)) or ()
        if current:
            boxes = lessons.draw(
                c,
                w,
                h,
                frame,
                shift,
                selected,
                current.outlook,
                paths[0],
                ui,
                (*self.blocked(w, h), *self._cap_boxes),
                current.step,
            )
            self._cap_boxes = (*self._cap_boxes, *boxes)
            overview.brief_links(c, w, h, frame, shift, synapses._point, current.briefs)
        super().present(c, w, h, frame, shift, selected, ui, factory)
        if (
            current
            and self.focus[1] == "map"
            and lessons.available(current.outlook, selected)
            and any(n.key == selected and lessons.member(n) for n in frame.get("nodes", ()))
        ):
            self.focus = self.focus[0], "lesson." + lessons.topic(selected)
        if current and self.focus[1] == "map" and any(selected == b[0] for b in current.briefs):
            self.focus = self.focus[0], synapses.francis_focus.brief(selected, self.focus[0])
        overview.moons(c, w, h, frame, shift, synapses._point, self._shown[2][0], selected)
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
                if position in shown and current.signals[1]:
                    work.graph._light(c, position, work.graph.SEA, 4.25, 0.95)
                if power:
                    for point in shown:
                        if current.stage and point == position:
                            continue
                        work.graph._light(c, point, work.graph.SEA, 13, 0.85 * power, False, 1.75)
            finally:
                c.restore()
            self._life_lit = bool(power)

    def _leave(self):
        super()._leave()
        self.motion.clear_view()
        self.capability_caption = None
        self._shown = None
        self._damage = None
        self._life_areas = ()
        self._life_lit = False
        self._life_phase = None

    def _pulse(self, window):
        if not super()._pulse(window):
            return False
        current, power = self._reading()
        if self._shown and self._damage:
            w, h = self._shown[:2]
            old, stale, before = self._damage
            paths, late, _ = self._paths(time.monotonic())
            if (old, stale, before) != (paths, late, current):
                self._damage = paths, late, current
                if area := overview.rect(w, h, self._selected):
                    window.queue_draw_area(*area)
                if (
                    old[:2] != paths[:2]
                    or getattr(before, "outlook", None) != getattr(current, "outlook", None)
                    or getattr(before, "step", None) != getattr(current, "step", None)
                ):
                    if box := work.activity_rect(w, h):
                        window.queue_draw_area(*box)
                    window.queue_draw_area(0, 120, w, max(1, h - 195))
        phase = current.signals if current and current.active else None
        changed = phase != self._life_phase
        if changed:
            self._life_phase = phase
            window.queue_draw_area(*work.activity_rect(*self._window_size))
        if self._life_lit or power or changed:
            for area in self._life_areas:
                window.queue_draw_area(*area)
        return True
