"""One capability layer on the committed map. Membership, past use and execution stay distinct."""

import math

import francis_capabilities as calls
import francis_overview as overview
import francis_synapses as synapses
import francis_work_map as work

# The local namespace cannot collide with catalog IDs or domain names.
_GROUPS = {
    "local": "Local intelligence",
    "desktop": "Desktop tools",
    "web": "Web tools",
    "work": "Private work",
}
if calls.EXTENSIONS:
    _GROUPS["extensions"] = "Optional tools"
# These four names are never offered to the local model.
_EXCLUDED = {"local.orb_" + verb for verb in ("post_message", "ask_owner", "start_takeover", "end_takeover")}
_PHASES = {
    ("reply", "choosing"): ("routing", "Choose a model"),
    ("reply", "preparing"): ("loading", "Prepare a model"),
    ("reply", "planning"): ("goal", "Plan a goal"),
    ("reply", "rethinking"): ("revision", "Revise a goal"),
    ("reply", "challenging"): ("challenge", "Challenge a decision"),
    ("reply", "drafting"): ("offer", "Draft an offer"),
    ("reply", "simulating"): ("simulation", "Paper portfolio"),
    ("warmup", "preparing"): ("preload", "Preload model"),
    ("review", "comparing"): ("review", "Compare evidence"),
    ("prediction", "evaluating"): ("forecast", "Check a prediction"),
    ("business", "simulating"): ("simulation", "Paper portfolio"),
    ("business", "drafting"): ("draft", "Private draft"),
}
_JOURNAL = {
    "preparing": "Prepare review",
    "choosing": "Choose evidence",
    "reflecting": "Reflect on evidence",
    "rehearsing": "Plan a private check",
    "checking": "Check evidence",
    "verifying": "Verify local records",
    "writing": "Write a private brief",
    "archiving": "Encrypt a brief",
}
_TITLES = {k: v for k, v in calls.LOCAL.items() if k not in _EXCLUDED}
_TITLES.update({"local." + key: label for key, label in _PHASES.values()})
_TITLES.update({"local.journal_" + key: label for key, label in _JOURNAL.items()})


def _group(key):
    if key in calls.EXTENSIONS:
        return "extensions"
    if "browser" in key or key in ("local.public_lookup", "local.orb_navigate", "local.orb_click_chrome_icon"):
        return "web"
    if key.startswith("local.orb_"):
        return "desktop"
    if key.startswith("local.journal_") or key in (
        "local.draft",
        "local.offer",
        "local.simulation",
        "local.forecast",
        "local.review",
    ):
        return "work"
    return "local"


def local_nodes(node):
    for group, title in _GROUPS.items():
        parent = "capdomain-@" + group
        yield node(
            parent, "francis", title, "Local capabilities · select this group with Capabilities on", "cap-domain"
        )
        for key, label in _TITLES.items():
            if _group(key) == group:
                yield node("cap-@" + key, parent, label, "Local capability · " + title + " · " + key, "cap-listed")


def index(nodes):
    """Match exact typed records only. No tag, name or historical timestamp can start a call."""
    if len({node.key for node in nodes}) != len(nodes):
        return {}
    result = {}
    for node in nodes:
        if node.kind not in ("cap-listed", "cap-seen"):
            continue
        ref = getattr(node, "source", None)
        key = node.key.removeprefix("cap-@")
        if ref is None and key in _TITLES and node.key == "cap-@" + key and node.parent == "capdomain-@" + _group(key):
            result[key] = node
        elif (
            getattr(ref, "kind", None) == "capability_catalog"
            and isinstance(getattr(ref, "record_id", None), str)
            and not ref.record_id.startswith("local.")
            and node.key == "cap-" + ref.record_id
            and (node.parent or "").startswith("capdomain-")
            and not node.detail.startswith("Stale catalog")
        ):
            result[ref.record_id] = node
    return result


def active(registry, keys, rows, current):
    """Each edge corresponds to an open invocation or a specific live worker phase."""
    rows = {row["lane"]: row for row in rows if row["live"] and row["phase"] in calls.activity.ACTIVE}
    found = {}

    def add(key, lane=None):
        node = registry.get(key)
        if not node or key in found:
            return
        local = key in _TITLES
        row = rows.get(lane)
        parent = work.lanes.KEYS[lane] if row else overview.JOURNAL if lane == "journal" else node.parent
        detail = "Local" if local else "Catalog"
        if row:
            detail += " · " + work.lanes._label(row)
        elif local:
            detail += " · " + _GROUPS[_group(key)]
        else:
            detail += " · " + key
        found[key] = overview.Edge(parent, node.key, node.title, detail, "capability")

    for key in keys:
        if key == "local.continuous":
            cycle = getattr(getattr(current, "outlook", None), "continuous", None)
            if not cycle or not cycle.active(keys):
                continue
        if key in calls.LOCAL:
            add(
                key,
                "model"
                if key in ("local.nightly", "local.daytime", "local.continuous")
                or key.startswith(("local.timing_", "local.weight_"))
                else None
                if key in ("local.post_report", "local.system_review")
                else "reply",
            )
        elif not key.startswith(("local.", "lesson.")):
            add(key)
    for lane, row in rows.items():
        if pair := _PHASES.get((lane, row["phase"])):
            add("local." + pair[0], lane)
    if current and current.phase in _JOURNAL:
        add("local.journal_" + current.phase, "journal")
    return tuple(found.values())


def caption(edges, focus):
    if edges:
        top = edges[0]
        model = top.detail.split(" · ")[-1]
        label = top.title + (" · " + model if model in work.strip.ENGINES.values() else "")
        return "LIVE", label, (f"+{len(edges) - 1} more" if len(edges) > 1 else "")
    if focus:
        return "MAP", "Select a capability group", ""
    return None


def draw(c, ui, w, h, frame, shift, selected, edges, barriers):
    """Use the same hit positions as the host, including pan, zoom and partially drawn scenes."""
    focus = bool(frame.get("cap_focus"))
    if not edges and not focus:
        return
    point = synapses._point
    live = {edge.b: edge for edge in edges}
    groups = {}
    leaves = {}
    for node in frame.get("nodes", ()):
        if node.kind == "cap-domain":
            groups[node.key] = node
        elif node.kind in ("cap-seen", "cap-listed"):
            leaves[node.key] = node
    chosen = leaves[selected].parent if selected in leaves else selected
    positions = {}
    c.save()
    try:
        c.rectangle(0, 120, w, max(0, h - 195))
        c.clip()
        core = point(frame, "francis", shift, w, h)
        if core:
            c.new_sub_path()
            c.rectangle(0, 0, w, h)
            c.new_sub_path()
            c.arc_negative(*core, 36, math.tau, 0)
            c.clip()
        for key, node in leaves.items():
            if key not in live and not focus:
                continue
            pos = point(frame, key, shift, w, h)
            if not pos or node.parent not in groups:
                continue
            origin = point(frame, node.parent, shift, w, h)
            on = key in live
            color = work.graph.SEA if on else work.graph.SKY
            if origin and (not on or live[key].a != node.parent):
                work.graph._line(
                    c, origin, pos, color, 1.7 if on else 0.85, 0.90 if on else 0.56 if node.parent == chosen else 0.24
                )
            if on:
                work.graph._light(c, pos, color, 9, 1, False, 2)
                work.graph._light(c, pos, color, 13, 0.32, False, 1)
                positions[key] = (*pos, 1)
            elif focus:
                work.graph._light(c, pos, color, 3.1, 0.90 if node.parent == chosen else 0.62)
        if focus:
            for key in groups:
                if pos := point(frame, key, shift, w, h):
                    work.graph._light(c, pos, work.graph.SKY, 10, 0.96 if key == chosen else 0.63, False, 1.55)
        if not positions:
            return
        reserved = [(0, 0, w, 120), (0, h - 82, w, h), *barriers]
        if core:
            x, y = core
            reserved.append((x - 58, y - 58, x + 58, y + 58))
        if w >= 1560:
            reserved.append((w - 428, 120, w, h - 80))
        for key in (*overview.MOONS, *work.lanes.KEYS.values()):
            if p := point(frame, key, shift, w, h):
                x, y = p
                reserved.append((x - 22, y - 19, x + 22, y + 19))
        boxes = work.graph._boxes(w, h, positions, selected, reserved, positions)
        for key, box in boxes.items():
            x, y, width, height = box
            edge = live[key]
            work.graph._line(c, positions[key], (x + width / 2, y + height / 2), work.graph.SEA, 1.1, 0.82)
            ui.rect(c, box, 10)
            c.set_source_rgba(*work.graph.INK, 0.97)
            c.fill_preserve()
            c.set_source_rgba(*work.graph.SEA, 0.75)
            c.set_line_width(1)
            c.stroke()
            ui.label(
                c,
                x + 12,
                y + 17,
                "LIVE  ·  " + edge.detail.split(" · ")[0].upper(),
                10,
                ui.MINT,
                True,
                limit=width - 22,
            )
            ui.label(c, x + 12, y + 34, edge.title, 12, ui.MIST, True, limit=width - 22)
        return [(x, y, x + width, y + height) for x, y, width, height in boxes.values()]
    finally:
        c.restore()
