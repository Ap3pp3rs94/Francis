"""Six permanent activity lanes. Only work in progress appears on the map."""

import francis_live_panel as panel
import francis_map_activity as strip

KEYS = {
    lane: "francis-activity-lane-" + lane for lane in ("reply", "warmup", "model", "review", "prediction", "business")
}
TITLES = {None: strip.TITLE, **{lane: strip.LANES[lane] for lane in KEYS}}
_QUIET = "No active work"
_STALE = "Live updates unavailable"


def lane_for(key):
    return next((lane for lane, identifier in KEYS.items() if identifier == key), None)


def current(rows, trail, stale):
    """Keep a timing breakdown only while its corresponding turn is active."""
    if stale:
        return (), (), True
    rows = tuple(row for row in rows if row["live"] and row["phase"] in panel.activity.ACTIVE)
    if trail:
        reply = next((row for row in rows if row["lane"] == "reply"), None)
        last = trail[-1]
        # The two reads may straddle a phase or engine change. Status commands
        # can also leave a completed model run in the timing file.
        if (
            not reply
            or not last["live"]
            or last["phase"] != reply["phase"]
            or last["engine"] != reply["engine"]
            or any(step["lane"] != "reply" or step["phase"] not in panel.activity.ACTIVE for step in trail)
        ):
            trail = ()
    return rows, tuple(trail), False


def _label(row):
    label = panel.activity.ACTIVE[row["phase"]][0]
    if row.get("focus"):
        label += " · " + panel.activity.FOCUS[row["focus"]]
    if row["engine"]:
        label += " · " + strip.ENGINES[row["engine"]]
    return label


def status(lane, rows, stale):
    rows, _, stale = current(rows, (), stale)
    if stale:
        return "STALE", _STALE
    if lane is None and rows:
        return "LIVE", f"{len(rows)} active lane" + ("s" if len(rows) != 1 else "")
    for row in rows:
        if row["lane"] == lane:
            return "LIVE", _label(row)
    return "QUIET", _QUIET


def nodes(node, rows, stale):
    # Only the child contributes to the map's count of live work. Keep stable
    # node details across refreshes and put changing durations in the inspector.
    kind = "stale" if stale else "surface"
    result = [node(strip.KEY, "francis", strip.TITLE, status(None, rows, stale)[1], kind)]
    for lane, key in KEYS.items():
        code, label = status(lane, rows, stale)
        result.append(node(key, strip.KEY, TITLES[lane], label, "live" if code == "LIVE" else kind))
    return result


def content(lane, rows, trail, stale, now):
    rows, trail, stale = current(rows, trail, stale)
    if stale:
        return [panel.Line("headline", _STALE, "", "ROSE")]
    result = []
    for row in rows:
        if lane is not None and lane != row["lane"]:
            continue
        label = _label(row)
        if lane is None:
            label = TITLES[row["lane"]] + " · " + label
        result.append(panel.Line("headline", label, strip._elapsed(row["age"]), "MINT"))
        result.append(panel.Line("body", panel.activity.ACTIVE[row["phase"]][1]))
    if lane in (None, "reply") and trail:
        result.append(panel.Line("section", "REPLY IN PROGRESS", panel.duration(trail[0]["age"])))
        for step in trail:
            tone = "MINT" if step["live"] else "SILVER"
            result.append(panel.Line("step", _label(step), panel.duration(step["duration"]), tone))
    return result or [panel.Line("headline", _QUIET)]
