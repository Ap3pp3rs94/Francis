"""Ephemeral, local comparison of one recorded choice to dated task evidence.

No arbitrary labels, decision text or suggestions are returned by this reader.
One board transaction binds the selected task's intermediate events and runs.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date
import time

import francis_decisions as decisions
import francis_recap as recap
import francis_run_trail as runs
from francis_workspace import digest


STALE = "This reading changed or expired. Refresh and reopen the decision."
_ERRORS = (ValueError, OSError, KeyError, IndexError, RuntimeError, OverflowError, TypeError, AttributeError)


def _check(ok):
    if not ok:
        raise ValueError(STALE)


@dataclass(frozen=True, slots=True)
class Event:
    stamp: int
    kind: str
    code: str
    same: bool
    earlier: bool = False
    link: str = ""
    run: int = 0


@dataclass(frozen=True, slots=True, repr=False)
class Reading:
    decided: float
    updated: float
    checked: float
    status: str
    state: str
    events: tuple
    _binding: str
    _deadline: float
    _trail: runs.Trail | None

    def validate(self, model, view, row):
        """Check the same record, its scoped history and the original evidence lease."""
        try:
            _alive(self.checked, self._deadline)
            if self._trail is not None:
                _check(self._trail.validate(model, view))
            item, binding = _source(model, view, row)
            _check(_reading(item, row, binding, self.checked, self._deadline, self._trail, view) == self)
            _alive(self.checked, self._deadline)
            return True
        except _ERRORS:
            raise ValueError(STALE) from None


def _alive(stamp, deadline):
    now = time.time()
    _check(
        0 <= now - stamp < recap.LIMIT
        and date.fromtimestamp(stamp) == date.fromtimestamp(now)
        and 0 < deadline - time.monotonic() <= recap.LIMIT
    )


def _source(model, view, row):
    _check(type(row) is dict and row["choice"] and row["scope"] == view["scope"] and row["superseded"] is False)
    fresh = recap._fresh(model, view)
    rows, history = recap._history(model, fresh)
    (saved,) = (r for r in rows if r["id"] == row["id"])
    _check(saved == row and all(type(value) is type(row[k]) for k, value in saved.items()))
    _check(0 < saved["created_at"] <= saved["decided_at"] <= saved["updated_at"] <= fresh["read_at"])
    _check(decisions.current(fresh, saved))
    case = fresh["items"][saved["case_id"]]
    _check(case["board"] == saved["scope"] and case["id"] == saved["case_id"])
    binding = digest([str(model.home), str(model.root), fresh["key"], fresh["scope"], fresh["name"], history, saved])
    return case, binding


def _events(trail, cut, coverage):
    # Hermes records integral seconds. A timestamp equal to the integer part
    # of the choice cannot establish which happened first, even at .999.
    items = []

    def add(t, kind, code, **kw):
        if t is not None and t >= cut:
            items.append(Event(t, kind, code, t == cut, **kw))

    paired = Counter()
    for index, r in enumerate(trail.rows, 1):
        add(r.start, "start", "started", run=index)
        add(r.end, "end", r.outcome, earlier=r.start < cut, link=r.link, run=index)
        for t, code in r.signals:
            add(t, "signal", code, earlier=r.start < cut, run=index)
        # Deduplicate only a positively linked end. A separate, simultaneous
        # board change or a repeated event still needs to be visible.
        if r.link == "matched":
            paired[r.end, r.terminal] += 1
    for t, code in trail.updates:
        if paired[t, code]:
            paired[t, code] -= 1
        else:
            add(t, "status", code)
    add(trail.comment, "comment", "comment")
    if coverage:
        add(coverage["recorded"], "coverage", "recorded")
    return tuple(sorted(items, key=lambda e: e.stamp, reverse=True))


def _reading(item, row, binding, checked, deadline, trail, view):
    decided = row["decided_at"]
    _check(row["updated_at"] <= checked)
    if item["local"]:
        _check(trail is None)
        state, events = "local", ()
    else:
        _check(
            trail is not None
            and trail._identity == item["source_key"]
            and trail._since == int(decided)
            and trail.status == item["status"]
        )
        state = trail.state
        if state == "current" and (trail.ambiguous or item.get("coverage_clock")):
            state = "limited"
        note = view["coverage"].get(item["id"]) if item.get("coverage_state") == "current" else None
        events = _events(trail, int(decided), note)
        _check(all(e.stamp <= checked for e in events))
    return Reading(decided, row["updated_at"], checked, item["status"], state, events, binding, deadline, trail)


def inspect(model, view, row):
    """One decision, even if Memory has grouped several identical choices."""
    try:
        deadline = time.monotonic() + recap.LIMIT
        checked = time.time()
        item, binding = _source(model, view, row)
        trail = None if item["local"] else runs.inspect(model, view, item["id"], since=int(row["decided_at"]))
        result = _reading(item, row, binding, checked, deadline, trail, view)
        result.validate(model, view, row)
        return result
    except _ERRORS:
        raise ValueError(STALE) from None
