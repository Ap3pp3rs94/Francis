"""Compare a saved projection to dated task marks without recording new history.

The historical join is made by recap.window. No reconstruction of a prior
dependency graph, identity by title, automatic assignment, or delivery score.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

import francis_recap as recap

KINDS = ("blocked", "unblocked", "completed", "cancelled")
GROUPS = ("away", "blocked", "waiting", "covered", "later", "unknown")
STATUS = ("blocked", "queued", "running", "unknown", "done")
LABELS = {
    "blocked": "Marked blocked",
    "unblocked": "Block removed",
    "completed": "Marked complete",
    "cancelled": "Cancelled",
    "tie": "Conflicting marks",
    "": "No status mark",
    "uncertain": "Identity unverified",
    "missing": "No current match",
}


@dataclass(frozen=True, slots=True, repr=False)
class Finding:
    delta: recap.Delta
    last: str
    stamp: int
    partial: bool
    later: bool
    counts: tuple
    context: int


def _kind(event):
    return "completed" if event.kind == "done" else event.kind


def summarize(brief, window):
    """One result per original position. Counts use distinct seconds per kind."""
    check = recap._check
    check(
        type(brief) is recap.Brief
        and type(window) is recap.Window
        and brief.baseline == "current"
        and brief.scope == window.scope
        and brief.version == window.version
        and brief.saved == window.token
        and brief.history == window.history
        and brief.start == window.start
        and brief.captured == window.captured
        and window.until == window.start + timedelta(days=30)
        and 0 < len(brief.since) <= recap.horizon.MAX_CASES
        and window.identity_uncertain <= window.partial_keys <= window.matches
        and window.later_keys <= window.matches
    )
    if window.captured_at is not None:
        check(
            type(window.captured_at) is int
            and 0 < window.captured_at <= window.captured
            and date.fromtimestamp(window.captured_at) == window.start
        )
    records = {}
    excluded = {}
    for index, d in enumerate(brief.since, 1):
        check(
            type(d) is recap.Delta
            and type(d.position) is int
            and d.position == index
            and d.forecast in GROUPS
            and d.before in STATUS[:-1]
        )
        if d.key is None:
            check(d.status == "missing" and d.changed is None and d.projected is None)
            continue
        check(
            type(d.key) is str
            and d.key
            and d.key not in records
            and d.status in STATUS
            and type(d.changed) is bool
            and (d.projected is None if d.status == "done" else d.projected in GROUPS)
        )
        records[d.key] = set()
        excluded[d.key] = 0
    check(window.matches == records.keys())
    for event in window.events:
        check(
            type(event) is recap.Event
            and type(event.key) is str
            and event.key in records
            and event.key not in window.identity_uncertain
            and type(event.stamp) in (int, float)
            and 0 < event.stamp <= window.captured
            and window.start <= date.fromtimestamp(event.stamp) < window.until
        )
        kind = _kind(event)
        if kind not in KINDS:
            continue
        check(type(event.stamp) is int)
        if window.timing(event) != "after":
            excluded[event.key] += 1
        else:
            records[event.key].add((event.stamp, kind))
    findings = []
    for d in brief.since:
        pairs = records.get(d.key, ())
        stamp = max((t for t, _ in pairs), default=0)
        latest = [kind for t, kind in pairs if t == stamp]
        last = (
            "missing"
            if d.key is None
            else "uncertain"
            if d.key in window.identity_uncertain
            else "tie"
            if len(latest) > 1
            else latest[0]
            if latest
            else ""
        )
        counts = tuple(sum(1 for _, k in pairs if k == code) for code in KINDS)
        findings.append(
            Finding(
                d, last, stamp, d.key in window.partial_keys, d.key in window.later_keys, counts, excluded.get(d.key, 0)
            )
        )
    return tuple(findings)


def guidance(row):
    """Keep observed status, historical evidence and next questions separate."""
    d = row.delta
    if row.last == "missing":
        return "Check whether this record moved or was removed. Its outcome is unknown."
    if row.last == "uncertain":
        return "The creation date is missing or inconsistent. Confirm the original record first."
    if row.last == "tie":
        return "Different marks share the latest second. Check their order at the source."
    if row.last == "completed" and d.status != "done":
        return "There is a completion mark, but the item is open now. Check for a reopening or a change of scope."
    if d.status == "done" and row.last != "completed":
        return "It is marked done now. Check when the work finished and where delivery was confirmed."
    if d.status == "blocked":
        if row.last == "unblocked":
            return "A block was removed during these dates. Check what is blocking this item now."
        if d.forecast == "covered":
            return "A covering owner was listed. Confirm who can clear the current block and what they need."
        return "Check what would clear the current block and who can supply it."
    if d.status == "unknown" or row.partial:
        return "Check the missing evidence before relying on these dates."
    if row.last == "cancelled":
        return "Check the current scope before treating this cancellation as final."
    if row.last == "blocked":
        return "The latest block in these dates is historical. Check the current record before revisiting it."
    if d.forecast == "away" and row.last == "completed":
        return "Who covered this, and what proof of delivery could you use next time?"
    if row.last == "unblocked":
        return "Removing a block does not finish the task. Check the next step in Focus."
    if d.forecast == "covered":
        return "Check whether the named role accepted the handoff and whether delivery was confirmed."
    if d.forecast == "waiting":
        return "Check the prerequisites in Focus. The original dependency chain may have changed."
    if row.last == "completed":
        return "Confirm delivery separately before counting this work as finished."
    return "Check for a dated update. A missing mark cannot tell you whether anyone worked on this."


def _midnight(day):
    return int(datetime.combine(day, datetime.min.time()).timestamp())


def packet(model, view, key, source):
    """Re-read the exact interval and reduce one task to relative seconds.

    Each worker applies the cutoff to the original in-window status rows.
    Neither receives a choice, title, original ID, event text or the other's result.
    """
    brief, window = source
    recap._check(type(window) is recap.Window and type(brief) is recap.Brief)
    window.validate(model, view, brief)
    findings = summarize(brief, window)
    recap._check(key in window.matches and key not in window.identity_uncertain and not view["items"][key]["local"])
    row = next(r for r in findings if r.delta.key == key)
    origin = _midnight(window.start) - 1
    cut = window.captured_at
    if cut is None:
        cut = _midnight(window.start + timedelta(days=1)) - 1
    upper = _midnight(window.until)
    marks = dict(
        start=1,
        cut=cut - origin,
        until=upper - origin,
        read=min(int(window.captured), upper - 1) - origin,
        rows=[[e.stamp - origin, _kind(e)] for e in window.events if e.key == key and _kind(e) in KINDS],
    )
    expected = dict(zip(KINDS, row.counts, strict=True), last=row.last, stamp=row.stamp - origin if row.stamp else 0)
    return marks, expected, window.token


def narrate(brief, window):
    """Use aggregate task counts only. No titles, choices or event details."""
    rows = summarize(brief, window)
    n = len(rows)
    with_marks = sum(bool(r.stamp) for r in rows)
    completed = sum(bool(r.counts[2]) for r in rows)
    open_again = sum(bool(r.counts[2]) and r.delta.status in ("queued", "running", "blocked") for r in rows)
    blocked = sum(r.delta.status == "blocked" for r in rows)
    phrase = (
        f"Of {n} saved {'item' if n == 1 else 'items'}, {with_marks} had later status marks within the forecast dates. "
    )
    if completed:
        phrase += f"I found completion marks on {completed}. "
        if open_again:
            phrase += f"Of those, {open_again} {'is' if open_again == 1 else 'are'} open now. "
    phrase += f"{blocked} {'item is' if blocked == 1 else 'items are'} blocked now. "
    if any(r.partial or r.delta.key is None for r in rows):
        phrase += "Some records have gaps. "
    return phrase + "Delivery and coverage are unconfirmed."


def reader(model, view, window, binding, brief):
    import francis_briefing as voice

    class Reading(voice.Delivery):
        def reading(self):
            self.guard()
            try:
                window.validate(model, view, brief)
                text = narrate(brief, window)
            except (ValueError, KeyError, RuntimeError, OSError):
                raise voice.Refused(voice.STALE) from None
            self.guard()
            return text

    return Reading(model, dict(view, read_at=window.captured), voice.Choice("history"), binding)
