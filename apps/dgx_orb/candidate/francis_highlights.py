"""Ephemeral index of changed prerequisites and a task's saved choices.

No timeline is inferred between two observations. Decision times refer to the
task itself, never to a particular edge or to the cause of a change.
"""

from dataclasses import dataclass
from datetime import date, datetime

import francis_recap as recap

PAGE = 3


def priority(delta):
    edges = delta.direct.edges
    if delta.status == "done":
        return 5, "Task marked done"
    if any(e.now == "blocked" and e.relation not in ("removed", "unmatched") for e in edges):
        return 0, "Blocked prerequisite"
    if any(e.relation == "open" for e in edges):
        return 1, "Prerequisite open again"
    if any(e.relation == "unmatched" for e in edges):
        return 2, "Check an earlier link"
    if any(e.relation in ("added", "removed", "changed") for e in edges):
        return 3, "Links or status changed"
    return 4, "Prerequisite marked done"


def rank(brief):
    if brief.baseline != "current":
        return ()
    changed = [
        d
        for d in brief.since
        if d.key and getattr(d, "direct", None) and d.direct.known and any(e.relation != "same" for e in d.direct.edges)
    ]
    return tuple(sorted(changed, key=lambda d: (priority(d)[0], d.position)))


def _when(stamp, saved):
    if int(stamp) == saved:
        return "Same second · order unknown"
    return "Before forecast" if stamp < saved else "After forecast"


def _date(stamp):
    return datetime.fromtimestamp(stamp).astimezone().strftime("%b %-d, %Y · %-I:%M:%S %p %Z")


@dataclass(frozen=True, slots=True, repr=False)
class Choice:
    event: recap.Event
    updated: float
    saved: int

    def label(self):
        return _when(self.event.stamp, self.saved) + "    /    " + _date(self.event.stamp)

    def update(self):
        if self.updated <= self.event.stamp:
            return ""
        return "Record updated    ·    " + _when(self.updated, self.saved).lower() + "\n" + _date(self.updated)


def _reading(model, view, brief):
    read = getattr(brief, "_reading", None)
    if callable(read):
        return read(model, view)
    # A controller running during an upgrade can retain the previous Brief.
    brief.validate(model, view)
    record, token = recap._baseline(model, view)
    rows, signature = recap._history(model, view)
    recap._check(token == brief.saved and signature == brief.history)
    return record, rows


def _index(model, view, brief, delta, *, parents):
    """Verify the saved task and join a whole link list to one scoped reading."""
    record, rows = _reading(model, view, brief)
    recap._check(brief.baseline == "current" and record and record[0] and record[0]["version"] == 3)
    cut = record[0]["captured_at"]
    recap._check(
        type(cut) is int
        and 0 < cut <= brief.captured
        and delta.key
        and delta in brief.since
        and delta.direct
        and delta.direct.known
    )
    recap._check(
        recap._compare(view, record, date.fromtimestamp(brief.captured)) == ("current", brief.start, brief.since)
    )
    # A newly added prerequisite or an older closed one may be outside the
    # original open cohort. Its verified direct edge establishes identity.
    if parents:
        keys = {e.key for e in delta.direct.edges if e.key and e.relation != "unmatched"}
        recap._check(delta.key not in keys)
    else:
        recap._check(delta in rank(brief))
        keys = {delta.key}
    for key in keys | {delta.key}:
        case = view["items"].get(key)
        recap._check(case and case["id"] == key and case["board"] == brief.scope)
    recap._check(len({r["id"] for r in rows}) == len(rows))
    events = {e.reference: e for e in brief.events if e.key in keys and e.kind == "decision"}
    found = {}
    for row in rows:
        key = row["case_id"]
        if key not in keys or not row["choice"] or row["superseded"] is not False or not recap.belongs(view, row):
            continue
        event = events.get(recap._reference(row))
        if not event or event.key != key or event.stamp != row["decided_at"]:
            continue
        if not 0 < row["created_at"] <= event.stamp <= row["updated_at"] <= brief.captured:
            continue
        found.setdefault(key, []).append(Choice(event, row["updated_at"], cut))
    return {k: tuple(sorted(items, key=lambda c: -c.event.stamp)) for k, items in found.items()}


def choices(model, view, brief, delta):
    """Resolve only the affected task's choices."""
    return _index(model, view, brief, delta, parents=False).get(delta.key, ())


def parent_choices(model, view, brief, delta):
    """Return dated references for verified direct prerequisites only."""
    return _index(model, view, brief, delta, parents=True)


def resolve(model, view, brief, delta, choice):
    recap._check(choice in choices(model, view, brief, delta))
    return brief.decision(model, view, choice.event)


def resolve_parent(model, view, brief, delta, edge, choice):
    found = parent_choices(model, view, brief, delta)
    recap._check(edge in delta.direct.edges and choice in found.get(edge.key, ()))
    return brief.decision(model, view, choice.event)
