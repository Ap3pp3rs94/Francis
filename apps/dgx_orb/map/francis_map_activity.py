"""Pinned Orb activity and a searchable history node. Drawing never reads from disk."""

import math
import threading
import time

import francis_activity as activity

KEY = "francis-activity"
TITLE = "Live activity"
LANES = {
    "reply": "Reply",
    "model": "Reflection",
    "review": "Review",
    "prediction": "Prediction",
    "business": "Business",
    "warmup": "Model preload",
}
ENGINES = {"auto": "Auto", "bolt": "Bolt", "qwen": "Qwen", "flash": "Flash"}
UNVERIFIED = ("unavailable", "discarded", "missed")
POLL = 0.25
STALE = 5.0


def _box(w, h):
    if w >= 1680:
        # Leave room for Reply, which anchors at w - 428 on expanded maps.
        return (730, 74, min(676, w - 1178), 36)
    width = min(540, w - 36)
    return ((w - width) // 2, h - 119, width, 36)


def _line(row):
    label = LANES[row["lane"]]
    if row["ref"]:
        label += f" #{row['ref']}"
    status = row["label"]
    if row["lane"] == "warmup" and row["phase"] == "complete":
        status = "Process started"
    parts = [label, status]
    if row.get("focus"):
        parts.append(activity.FOCUS[row["focus"]])
    if row["engine"]:
        parts.append(ENGINES[row["engine"]])
    return " · ".join(parts)


def _elapsed(seconds):
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    return f"{int(seconds // 3600)}h"


def _summary(rows, stale):
    if stale:
        return "STALE", "Waiting for a fresh activity reading", ""
    if not rows:
        return "QUIET", "No recent activity reported", ""
    current = rows[0]
    if current["live"]:
        others = sum(r["live"] for r in rows) - 1
        return "LIVE", _line(current), f"+{others} more" if others else _elapsed(current["age"])
    # A finished Reply often wraps a more informative outcome in the same turn.
    # Prefer that outcome over a generic completion, never over active work or a failure.
    if current["lane"] in ("reply", "model") and current["phase"] == "complete":
        current = next(
            (r for r in rows if r["lane"] in ("review", "business", "prediction") and r["age"] - current["age"] < 1),
            current,
        )
    state = "LAST"
    if current["phase"] in ("paused", "waiting"):
        state = current["phase"].upper()
    elif current["phase"] in UNVERIFIED:
        state = "CHECK"
    return state, _line(current), _elapsed(current["age"]) + " ago"


class Feed:
    """Use the background map snapshot plus a short-lived faster sampler while visible."""

    def __init__(self):
        self._sample = (None, ())
        self._publish = threading.Lock()
        self._until = 0.0
        self._worker = None

    def _refresh(self):
        started = time.monotonic()
        rows = tuple(activity.read())
        # The graph's 2 s reader can overlap the visible strip's sampler.
        with self._publish:
            previous = self._sample[0]
            if previous is None or started >= previous:
                self._sample = started, rows

    def _run(self):
        while time.monotonic() < self._until:
            self._refresh()
            time.sleep(POLL)

    def _visible(self, now):
        self._until = now + 2
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, name="orb-map-activity", daemon=True)
            try:
                self._worker.start()
            except RuntimeError:
                self._worker = None  # Background map snapshots still update the strip.

    def _view(self):
        stamp, rows = self._sample
        if stamp is None:
            return (), True
        delta = max(0.0, time.monotonic() - stamp)
        if delta > STALE:
            return (), True
        return tuple(dict(r, age=r["age"] + delta) for r in rows), False

    def nodes(self, node):
        self._refresh()
        rows, stale = self._view()
        state, label, _ = _summary(rows, stale)
        kind = "live" if state == "LIVE" else "stale" if stale else "surface"
        return [node(KEY, "desktop", TITLE, label, kind)]

    def inspect(self):
        """The shell caches this panel. Label its time explicitly, keeping the strip live."""
        self._refresh()
        rows, stale = self._view()
        now = time.time()
        lines = [time.strftime("Snapshot at %H:%M:%S", time.localtime(now)) + "  ·  The map strip updates live."]
        if stale or not rows:
            lines.append(_summary(rows, stale)[1])
        else:
            active = [r for r in rows if r["live"]]
            recent = [r for r in rows if not r["live"]]
            if active:
                lines.append("In progress")
                lines.extend(_line(r) for r in active)
            else:
                lines.append("No active steps reported.")
            if recent:
                lines.append("Recent outcomes")
                for row in recent:
                    clock = time.strftime("%H:%M:%S", time.localtime(now - row["age"]))
                    lines.append(clock + "    " + _line(row))
                ref = next((r["ref"] for r in recent if r["ref"]), 0)
                if ref:
                    lines.append(f"Open /judgment show {ref} in Reply for the evidence and proposed test.")
        return TITLE, lines

    def blocked(self, w, h):
        x, y, width, height = _box(w, h)
        return [(x - 6, y - 6, x + width + 6, y + height + 6)]

    def paint(self, c, w, h, ui):
        if w < 260 or h < 270:
            return
        now = time.monotonic()
        self._visible(now)
        state, label, age = _summary(*self._view())
        active = state == "LIVE"
        color = ui.MINT if active else ui.ROSE if state in ("STALE", "CHECK") else ui.CYAN
        box = _box(w, h)
        x, y, width, _ = box
        c.save()
        ui.glass(c, box)
        if active:
            ui.ink(c, color, 0.19 + 0.09 * math.sin(now * 4))
            c.arc(x + 18, y + 18, 8, 0, math.tau)
            c.fill()
        ui.ink(c, color, 1 if active else 0.75)
        c.arc(x + 18, y + 18, 3.5, 0, math.tau)
        c.fill()
        ui.label(c, x + 31, y + 22, state, 11, color, True)
        ui.ink(c, ui.SILVER, 0.26)
        c.set_line_width(1)
        ui.line(c, (x + 92.5, y + 9), (x + 92.5, y + 27))
        trailing = 85 if age and width >= 380 else 12
        ui.label(c, x + 106, y + 23, label, 13, ui.MIST, True, limit=width - 106 - trailing)
        if trailing > 12:
            ui.label(c, x + width - 44, y + 22, age, 12, ui.SILVER, center=True, limit=74)
        c.restore()
