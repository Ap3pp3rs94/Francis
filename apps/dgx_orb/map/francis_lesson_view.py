"""Practice threads on the Life journal moon. Only current calls get live edges."""

import francis_growth as growth
import francis_live_panel as panel
import francis_overview as overview
import francis_work_map as work
import francis_synapses as synapses

PREFIX = "francis-lesson-"
ACTIVE = "cap-@local."


def topic(key):
    if isinstance(key, str) and key.startswith(PREFIX):
        name = key[len(PREFIX) :]
        if name in growth.TITLES:
            return name
    return ""


def nodes(node, outlook):
    for name in outlook.topics:
        yield node(
            PREFIX + name, overview.JOURNAL, growth.TITLES[name], "Practice · open for results", "receipt", 0, None
        )


def lines(outlook, name):
    if name not in outlook.topics:
        return (panel.Line("headline", "Practice record unavailable"),)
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


def active(outlook, keys):
    edges = []
    cycle = outlook.continuous
    if cycle and cycle.active(keys):
        edges.append(
            overview.Edge(
                ACTIVE + "continuous", PREFIX + cycle.topic, growth.TITLES[cycle.topic], cycle.progress, "practice"
            )
        )
    for name in outlook.topics:
        title = growth.TITLES[name]
        node = PREFIX + name
        if "lesson.study." + name in keys and "local.nightly" in keys:
            edges.append(overview.Edge(ACTIVE + "nightly", node, title, "Testing a method", "practice"))
        if name == "capability" and outlook.daytime and {"lesson.study.capability", "local.daytime"}.issubset(keys):
            edges.append(overview.Edge(ACTIVE + "daytime", node, title, outlook.daytime.progress, "practice"))
        if "lesson.apply." + name in keys and "local.inference" in keys:
            edges.append(overview.Edge(node, ACTIVE + "inference", title, "Using a tested method", "practice"))
    return tuple(edges)


def draw(c, w, h, frame, shift, selected, outlook, edges):
    anchor = synapses._point(frame, overview.JOURNAL, shift, w, h)
    if not anchor or not outlook.topics:
        return
    c.save()
    try:
        c.rectangle(0, 120, w, max(0, h - 195))
        c.clip()
        core = synapses._point(frame, "francis", shift, w, h)
        if core:
            c.rectangle(0, 0, w, h)
            c.new_sub_path()
            c.arc_negative(*core, 38, 6.283185307179586, 0)
            c.clip()
        for name in outlook.topics:
            key = PREFIX + name
            pos = synapses._point(frame, key, shift, w, h)
            if not pos:
                continue
            busy = any(e.kind == "practice" and key in (e.a, e.b) for e in edges)
            retained = any(r.changed for r in outlook.history if r.topic == name)
            if outlook.continuous and name == outlook.continuous.topic:
                retained = retained or any(score[3] for score in outlook.continuous.scores)
            if name == "capability" and outlook.daytime:
                retained = retained or any(score[3] for score in outlook.daytime.scores)
            color = overview.SEA if busy else overview.MOON
            bold = busy or retained or selected == key
            c.save()
            if not bold:
                c.set_dash([3, 4])
            work.graph._line(c, anchor, pos, color, 1.9 if bold else 1.15, 0.88 if bold else 0.58)
            c.restore()
            work.graph._light(c, pos, color, 8 if bold else 6, 0.94, False, 1.8 if bold else 1.2)
            if name == outlook.topic and not busy:
                work.graph._light(c, pos, overview.MOON, 2.6, 1)
    finally:
        c.restore()


def idle(c, ui, box, current):
    """Use the quiet Connections space, without drawing over a live path or a new branch."""
    x, y, w, h = box
    view = current.outlook
    latest = view.history[0] if view.history else None
    if cycle := view.continuous:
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
