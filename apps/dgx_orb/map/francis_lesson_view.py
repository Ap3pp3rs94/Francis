"""Practice threads on the Life journal moon. Only current calls get live edges."""

from dataclasses import dataclass
import re

import francis_growth as growth
import francis_skill_record as records
import francis_live_panel as panel
import francis_overview as overview
import francis_work_map as work
import francis_synapses as synapses

PREFIX, RESULT, GOAL = CHAIN = (overview.LESSON, overview.RESULT, overview.GOAL)
ACTIVE = "cap-@local."
AIM = (1.0, 0.88, 0.62)
_RUN = re.compile(
    r"lesson\.run\.(continuous|nightly|daytime)\.([a-z]+)\.(qwen|bolt)\.([a-z]+)\.(waiting|loading|case[1-6])"
)
_STEPS = {
    "base": "Baseline",
    "scope": "First alternative",
    "source": "Second alternative",
    "check": "Fresh baseline",
    "transfer": "Fresh comparison",
}
_WEIGHTS = {
    "weight_load": "Preparing Bolt",
    "weight_examples": "Studying requests",
    "weight_fit": "Training weights",
    "weight_test": "Testing weights",
    "weight_store": "Saving training record",
    "weight_replay": "Reviewing prior examples",
    "weight_apply": "Using learned check",
}


def weight_results():
    """Only dated counts and decisions leave the private skill record."""
    try:
        data = records.read()
        if not data or not data["enabled"]:
            return ()
        results = {}
        for row in reversed(data["history"]):
            name = row["topic"]
            if name in results:
                continue
            before, after = (bits.count("1") for bits in row["scores"][-2:])
            decision = "New weights kept" if records.won(row["scores"]) else "Previous approach kept"
            results[name] = (
                panel.Line("section", "BOLT TRAINING · " + row["day"], "", "CYAN"),
                panel.Line(
                    "body",
                    f"{growth.TITLES[name]} · {decision}. On 24 held-out requests, Bolt chose the intended check {before} times before training and {after} after.",
                ),
            )
        return tuple(results.items())
    except (OSError, ValueError, OverflowError, TypeError, KeyError, RecursionError):
        return ()


@dataclass(frozen=True)
class Step:
    mode: str
    topic: str
    engine: str
    step: str
    phase: str

    @property
    def detail(self):
        if self.mode in _WEIGHTS:
            return "Bolt · " + _WEIGHTS[self.mode] + (" · " + self.phase if self.phase else "")
        if self.phase == "waiting":
            return self.engine.title() + " · Waiting for Reply to stay idle"
        if self.phase == "loading":
            return "Preparing " + self.engine.title() + " · " + _STEPS[self.step]
        return f"{self.engine.title()} · {_STEPS[self.step]} · Case {self.phase[-1]}/6"

    @property
    def caption(self):
        title = growth.TITLES[self.topic]
        if self.mode in _WEIGHTS:
            return "LIVE", _WEIGHTS[self.mode] + " · " + title, self.phase
        if self.phase == "waiting":
            return "WAIT", "Waiting for idle · " + title, self.engine.title()
        if self.phase == "loading":
            return "LIVE", "Preparing " + self.engine.title() + " · " + title, ""
        return "LIVE", f"{self.engine.title()} · {title} · {_STEPS[self.step]}", f"Case {self.phase[-1]}/6"


def live_step(keys):
    """Only show an unambiguous, process-bound worker marker from this sample."""
    markers = [key for key in keys if key.startswith("lesson.run.")]
    topics = [key.removeprefix("lesson.weights.") for key in keys if key.startswith("lesson.weights.")]
    if not markers and len(topics) == 1 and topics[0] in growth.TITLES:
        phases = [m for m in _WEIGHTS if "local." + m in keys]
        if len(phases) != 1:
            return None
        mode = phases[0]
        detail = ""
        if mode in ("weight_examples", "weight_test"):
            part, total = ("study", 48) if mode == "weight_examples" else ("test", 24)
            samples = [key for key in keys if key.startswith("lesson.sample.")]
            if len(samples) == 1 and (match := re.fullmatch(rf"lesson\.sample\.{part}\.n([1-9][0-9]?)", samples[0])):
                if int(match[1]) <= total:
                    detail = f"Case {match[1]}/{total}"
        return Step(mode, topics[0], "bolt", "", detail)
    if len(markers) != 1 or not (match := _RUN.fullmatch(markers[0])):
        return None
    step = Step(*match.groups())
    if step.topic not in growth.TITLES or step.step not in _STEPS:
        return None
    if step.mode == "daytime" and step.topic != "capability":
        return None
    if step.phase.startswith("case") and not {"lesson.study." + step.topic, "local." + step.mode}.issubset(keys):
        return None
    return step


def topic(key):
    if isinstance(key, str) and key.startswith(CHAIN):
        name = key.split("-", 2)[2]
        if name in growth.TITLES:
            return name
    return ""


def member(node):
    name = topic(node.key)
    if not name or node.kind != "receipt" or node.source is not None:
        return False
    parents = {PREFIX + name: overview.JOURNAL, RESULT + name: PREFIX + name, GOAL + name: RESULT + name}
    return node.parent == parents.get(node.key)


def place(world, branches):
    for index, name in enumerate(growth.TITLES):
        bearing = (index - (len(growth.TITLES) - 1) / 2) * 0.51
        parent = overview.JOURNAL
        for step, prefix in enumerate(CHAIN):
            key = prefix + name
            if (key, False) not in branches.get(parent, ()):
                break
            world[key] = overview.PracticePoint(bearing, step)
            parent = key


def available(outlook, key):
    name = topic(key)
    return name in outlook.topics and (key == PREFIX + name or any(g.topic == name for g in outlook.goals))


def _baseline(goal):
    return f"{goal.first + goal.second}/{goal.models * 12} missed"


def nodes(node, outlook):
    for name in outlook.topics:
        yield node(
            PREFIX + name, overview.JOURNAL, growth.TITLES[name], "Practice · open for results", "receipt", 0, None
        )
    for goal in outlook.goals:
        name = goal.topic
        skill = growth.TITLES[name]
        state = "Goal met" if goal.phase == "resolved" else "Next goal"
        yield node(RESULT + name, PREFIX + name, "Baseline · " + _baseline(goal), skill, "receipt", 0, None)
        yield node(GOAL + name, RESULT + name, goal.title, state + " · " + skill, "receipt", 0, None)


def lines(outlook, name, key=None):
    if not available(outlook, key or PREFIX + name):
        return (panel.Line("headline", "Practice record unavailable"),)
    if key and key.startswith((RESULT, GOAL)):
        goal = next(g for g in outlook.goals if g.topic == name)
        state = "GOAL MET" if goal.phase == "resolved" else "NEXT GOAL"
        result = (panel.Line("section", "OBSERVED RESULT", "", "CYAN"), panel.Line("body", goal.evidence))
        aim = (
            panel.Line("section", state, "", "CYAN"),
            panel.Line("title", goal.title),
            panel.Line("body", goal.detail),
        )
        summary = (*result, *aim) if key.startswith(RESULT) else (*aim, *result)
        return (
            panel.Line("headline", growth.TITLES[name]),
            *summary,
            *(panel.Line("body", line) for line in tuple(goal.describe())[2:]),
        )
    result = [panel.Line("headline", growth.TITLES[name])]
    if (
        outlook.latest(name)
        or name == "capability"
        and outlook.daytime
        and outlook.daytime.scores
        or outlook.continuous
        and outlook.continuous.topic == name
        and outlook.continuous.scores
    ):
        result.append(
            panel.Line("body", "Each comparison shows details correct before and after a change on fresh exercises.")
        )
    for detail in outlook.describe(name):
        heading = detail.startswith(("Possible practice", "Chosen for tonight", "20"))
        result.append(panel.Line("section" if heading else "body", detail, "", "CYAN" if heading else "SILVER"))
    return tuple(result)


def active(outlook, keys, step=None):
    edges = []
    cycle = outlook.continuous
    if step and step.phase != "waiting":
        source = overview.JOURNAL if step.phase == "loading" else ACTIVE + step.mode
        edges.append(overview.Edge(source, PREFIX + step.topic, growth.TITLES[step.topic], step.detail, "practice"))
    elif cycle and cycle.active(keys):
        edges.append(
            overview.Edge(
                ACTIVE + "continuous", PREFIX + cycle.topic, growth.TITLES[cycle.topic], cycle.progress, "practice"
            )
        )
    for name in outlook.topics:
        title = growth.TITLES[name]
        node = PREFIX + name
        if not step and "lesson.study." + name in keys and "local.nightly" in keys:
            edges.append(overview.Edge(ACTIVE + "nightly", node, title, "Testing a method", "practice"))
        if (
            not step
            and name == "capability"
            and outlook.daytime
            and {"lesson.study.capability", "local.daytime"}.issubset(keys)
        ):
            edges.append(overview.Edge(ACTIVE + "daytime", node, title, outlook.daytime.progress, "practice"))
        if "lesson.apply." + name in keys and "local.inference" in keys:
            edges.append(overview.Edge(node, ACTIVE + "inference", title, "Using a tested method", "practice"))
    return tuple(edges)


def _branch(c, goal, points, busy, chosen):
    """A diamond for the observation, an open target or a check for its goal."""
    graph = work.graph
    root, result, aim = (points.get(prefix + goal.topic) for prefix in CHAIN)
    met = goal.phase == "resolved"
    accent = overview.MOON if met else AIM
    for a, b, tone in ((root, result, overview.SKY), (result, aim, accent)):
        if a and b:
            graph._line(c, a, b, graph.INK, 4, 0.86)
            graph._line(
                c,
                a,
                b,
                overview.SEA if busy else tone,
                2.2 if busy or chosen else 1.5,
                0.97 if busy or chosen else 0.79,
            )
    if result:
        x, y = result
        graph._light(c, result, graph.INK, 8, 1)
        c.move_to(x, y - 6)
        c.line_to(x + 6, y)
        c.line_to(x, y + 6)
        c.line_to(x - 6, y)
        c.close_path()
        c.set_source_rgb(*overview.SKY)
        c.fill()
    if aim:
        x, y = aim
        graph._light(c, aim, graph.INK, 9, 1)
        graph._light(c, aim, accent, 7, 1, False, 1.8)
        if met:
            c.move_to(x - 3.5, y)
            c.line_to(x - 1, y + 2.5)
            c.line_to(x + 3.5, y - 3)
            c.set_source_rgb(*accent)
            c.set_line_width(1.8)
            c.stroke()
        else:
            graph._light(c, aim, accent, 2.2, 1)
    if busy or chosen:
        for pos in (result, aim):
            if pos:
                graph._light(c, pos, overview.SEA if busy else overview.MOON, 10, 0.9, False, 1.35)


def _labels(c, ui, w, h, points, barriers, goals, selected, live, step):
    """Give at most two branches a caption, with the rest available in the inspector."""
    chosen = topic(selected)
    ranked = sorted(goals, key=lambda g: (g.topic != chosen, g.topic not in live, -g.cycle))
    shown = {PREFIX + name: None for name in sorted(live) if PREFIX + name in points}
    for goal in ranked:
        if (live and goal.topic != chosen) or len(shown) >= 2:
            continue
        key = selected if selected == RESULT + goal.topic else GOAL + goal.topic
        if key in points:
            shown[key] = goal
    blocked = [(0, 0, w, 120), (0, h - 82, w, h), *barriers]
    for key, (x, y) in points.items():
        if key not in shown:
            r = 58 if key == "francis" else 21 if key in overview.MOONS else 10
            blocked.append((x - r, y - r, x + r, y + r))
    anchors = {key: (*points[key], 1) for key in shown}
    boxes = work.graph._boxes(w, h, anchors, next(iter(shown), None), blocked, anchors)
    for key, box in boxes.items():
        x, y, width, height = box
        goal = shown[key]
        result = key.startswith(RESULT)
        if goal:
            tone = overview.SKY if result else overview.MOON if goal.phase == "resolved" else AIM
            header = "Baseline · " + _baseline(goal)
            label = growth.TITLES[goal.topic] if result else goal.title
        else:
            tone = overview.SEA
            label = growth.TITLES[topic(key)]
            header = "LIVE"
            if step and step.topic == topic(key) and step.phase != "waiting":
                if step.mode in _WEIGHTS:
                    part = step.phase or _WEIGHTS[step.mode]
                else:
                    part = "Preparing" if step.phase == "loading" else "Case " + step.phase[-1] + "/6"
                header += " · " + step.engine.title() + " · " + part
        work.graph._line(c, points[key], (x + width / 2, y + height / 2), tone, 1.1, 0.76)
        ui.rect(c, box, 10)
        c.set_source_rgba(*work.graph.INK, 0.96)
        c.fill_preserve()
        c.set_source_rgba(*tone, 0.68)
        c.set_line_width(1)
        c.stroke()
        ui.label(c, x + 10, y + 17, header, 10.5, tone, True, limit=width - 18)
        ui.label(
            c,
            x + 10,
            y + 34,
            label,
            11.5,
            ui.MIST,
            True,
            limit=width - 18,
        )
    return tuple((x, y, x + width, y + height) for x, y, width, height in boxes.values())


def draw(c, w, h, frame, shift, selected, outlook, edges, ui=None, barriers=(), step=None):
    anchor = synapses._point(frame, overview.JOURNAL, shift, w, h)
    if not outlook.topics:
        return ()
    points, live = {}, set()
    for key in ("francis", *overview.MOONS, *work.lanes.KEYS.values()):
        if pos := synapses._point(frame, key, shift, w, h):
            points[key] = pos
    c.save()
    try:
        c.rectangle(0, 120, w, max(0, h - 195))
        c.clip()
        core = points.get("francis")
        if core:
            c.rectangle(0, 0, w, h)
            c.new_sub_path()
            c.arc_negative(*core, 38, 6.283185307179586, 0)
            c.clip()
        for name in outlook.topics:
            for prefix in CHAIN:
                if pos := synapses._point(frame, prefix + name, shift, w, h):
                    points[prefix + name] = pos
        for edge in edges:
            if edge.kind == "practice":
                live.add(topic(edge.a) or topic(edge.b))
        chosen = topic(selected)
        for goal in outlook.goals:
            _branch(c, goal, points, goal.topic in live, chosen == goal.topic)
        for name in outlook.topics:
            key = PREFIX + name
            pos = points.get(key)
            if not pos:
                continue
            busy = name in live
            retained = any(r.changed for r in outlook.history if r.topic == name)
            if outlook.continuous and name == outlook.continuous.topic:
                retained = retained or any(score[3] for score in outlook.continuous.scores)
            if name == "capability" and outlook.daytime:
                retained = retained or any(score[3] for score in outlook.daytime.scores)
            color = overview.SEA if busy else overview.MOON
            bold = busy or retained or chosen == name
            c.save()
            if not bold:
                c.set_dash([3, 4])
            if anchor:
                work.graph._line(c, anchor, pos, color, 1.9 if bold else 1.15, 0.88 if bold else 0.58)
            c.restore()
            work.graph._light(c, pos, work.graph.INK, 8 if bold else 6, 0.97)
            work.graph._light(c, pos, color, 8 if bold else 6, 0.94, False, 1.8 if bold else 1.2)
            if name == outlook.topic and not busy:
                work.graph._light(c, pos, overview.MOON, 2.6, 1)
        if ui and (outlook.goals or live) and (live or not frame.get("cap_focus")):
            return _labels(c, ui, w, h, points, barriers, outlook.goals, selected, live, step)
        return ()
    finally:
        c.restore()


def idle(c, ui, box, current):
    """Use the quiet Connections space, without drawing over a live path or a new branch."""
    x, y, w, h = box
    view = current.outlook
    latest = view.history[0] if view.history else None
    if current.step and current.step.phase == "waiting":
        label = "Waiting for idle"
        title = growth.TITLES[current.step.topic]
        note = "Reply takes priority"
        detail = current.step.engine.title() + " · " + _STEPS[current.step.step]
    elif cycle := view.continuous:
        label = cycle.progress
        title = growth.TITLES[cycle.topic]
        note = "Open the lesson for round details"
        detail = cycle.day + f" · Qwen {cycle.rounds[0]}/5 · Bolt {cycle.rounds[1]}/5"
        if view.topic:
            note = ("Tonight · " if view.basis == "requested" else "Possible tonight · ") + growth.TITLES[view.topic]
            if h < 139:
                label, title = title + f" · {sum(cycle.rounds)}/10 rounds", note
        latest = None
    elif view.daytime and view.daytime.day == growth.date.today().isoformat():
        label = view.daytime.progress
        title = growth.TITLES["capability"]
        note = "Report in Reply" if view.daytime.posted else "Open the lesson for round details"
        detail = ""
        if view.topic:
            detail = ("Tonight · " if view.basis == "requested" else "Possible · ") + growth.TITLES[view.topic]
        latest = None
    elif view.topic:
        label = "Chosen for tonight" if view.basis == "requested" else "Possible practice tonight"
        title = growth.TITLES[view.topic]
        note = growth.REASONS[view.basis]
        detail = f"{view.count} signal" + ("s" if view.count != 1 else "") + " today"
        if view.basis == "requested":
            detail = "Waiting for overnight practice"
        if view.days > 1:
            detail += f" · Seen on {view.days} of 7 days"
    elif current.next_aim:
        label = "Next review candidate"
        title = current.next_aim
        note = current.next_subject
        detail = "Open Life journal for the evidence"
    elif latest:
        label = "Practice · " + latest.day
        title = growth.TITLES[latest.topic]
        note = latest.decision
        detail = ""
    else:
        return False

    def text(dx, dy, value, size, tone, bold=False):
        if dy <= h - 38:
            ui.label(c, x + dx, y + dy, value, size, tone, bold, limit=w - dx - 13)

    color = overview.MOON
    text(16, 59, label, 11, color, True)
    text(16, 80, title, 14, ui.MIST, True)
    text(16, 101, note, 12, ui.SILVER)
    if detail:
        text(16, 122, detail, 12, ui.SILVER)
    elif latest:
        for i, (model, a, b, changed) in enumerate(latest.scores):
            dy = 122 + i * 19
            text(16, dy, model.title(), 12, ui.MIST, True)
            text(84, dy, f"{a}/12  to  {b}/12", 12, ui.MIST)
            text(201, dy, "Adopted" if changed else "Kept prior", 11, color)
    return True
