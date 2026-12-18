"""Local intervention choice for one current workspace. No storage or action.

Keep independent evidence separate from proposals. Priority follows unfinished
work and its dates. A past decision can break a tie, never supply a deadline,
change the forecast, clear a blocker or authorize a change.
"""

from dataclasses import dataclass
from datetime import date
from math import isfinite

import francis_guidance as guidance
from francis_horizon import MAX_CASES, MAX_LINKS, forecast


@dataclass(frozen=True, slots=True, repr=False)
class Priority:
    key: str
    reason: str
    released: tuple[str, ...]
    downstream: tuple[str, ...]
    guidance: int
    risk: str
    trial: str


_INVALID = "Refresh this workspace. The current evidence is incomplete."
_STOPPED = "Review stopped. No changes were made."


def _check(value):
    if not value:
        raise ValueError(_INVALID)


def _active(cancel):
    if cancel is not None and cancel.is_set():
        raise ValueError(_STOPPED)


def _text(s, size=256):
    return type(s) is str and 0 < len(s) <= size and s.isprintable() and s == s.strip()


def _validate(view, history, today, cancel):
    _check(type(today) is date and (date.max - today).days >= 30)
    _check(
        type(view) is dict
        and view["state"] == "current"
        and _text(view["scope"])
        and _text(view["key"])
        and type(view["cases"]) in (tuple, list)
        and type(view["open"]) in (tuple, list)
        and type(view["items"]) is dict
        and len(view["open"]) <= len(view["cases"]) == len(view["items"]) <= MAX_CASES
    )
    items = view["items"]
    seen, pending, due = set(), set(), {}
    edges = 0
    for row in view["cases"]:
        _active(cancel)
        _check(
            type(row) is dict
            and _text(row["id"], 128)
            and row["board"] == view["scope"]
            and row["id"] not in seen
            and _text(row["revision"])
            and type(row["depends"]) in (list, tuple)
            and row["owner"] in ("", "self", "delegate")
            and row["status"] in ("queued", "running", "blocked", "done", "unknown")
            and type(row["due"]) is str
        )
        key = row["id"]
        edges += len(row["depends"])
        _check(
            edges <= MAX_LINKS
            and all(_text(p, 128) and p in items for p in row["depends"])
            and len(set(row["depends"])) == len(row["depends"])
            and items[key] == row
        )
        # Workspace blanks expired coverage. An inconsistent reading cannot
        # supply an owner or a date, including for a prerequisite.
        if row.get("coverage_state") == "stale":
            _check(not row["owner"] and not row["due"])
        if row["due"]:
            _check(len(row["due"]) == 10)
            day = date.fromisoformat(row["due"])
            _check(day.isoformat() == row["due"])
            due[key] = (day - today).days
        seen.add(key)
        if row["status"] != "done":
            pending.add(key)
    _check(len(pending) == len(view["open"]))
    for row in view["open"]:
        _check(type(row) is dict and row["id"] in pending and row == items[row["id"]])
        pending.remove(row["id"])

    _check(type(history) in (tuple, list) and len(history) <= 4096)
    guided, seen = set(), set()
    size = 0
    for i, row in enumerate(history):
        if not i % 64:
            _active(cancel)
        _check(
            type(row) is dict
            and row["scope"] == view["scope"]
            and _text(row["id"])
            and row["id"] not in seen
            and _text(row["case_id"], 512)
            and type(row["superseded"]) is bool
            and type(row["version"]) is int
            and row["version"] > 0
            and type(row["decided_at"]) in (int, float)
            and isfinite(row["decided_at"])
            and 0 <= row["decided_at"] < 1e12
        )
        seen.add(row["id"])
        for field in ("choice", "principle"):
            text = row[field]
            _check(type(text) is str and len(text) <= 2048 and text.strip() == text)
            size += len(text)
        _check(size <= 4 * 1024 * 1024)
        _check(
            bool(row["choice"]) == bool(row["decided_at"])
            and (not row["choice"] or not row["superseded"])
            and (not row["principle"] or row["choice"])
        )
        if row["principle"] and guidance.current(view, row):
            guided.add(row["case_id"])
    return due, guided


def _reason(loop, row, urgency, inherited, released, trial, linked):
    if loop:
        return "A prerequisite loop needs review before relying on any completion."
    if urgency == 0:
        return (
            "An overdue follow-up depends on this step."
            if inherited
            else "The recorded due date has passed and this item remains open."
        )
    if urgency == 1:
        return (
            "A follow-up due within a week depends on this step."
            if inherited
            else "This item is due within a week and has no open prerequisite."
        )
    if row["status"] == "blocked":
        return "This is marked blocked with no open prerequisite. Check what would clear it."
    if row["status"] == "unknown":
        return "Verify the current status before counting on this step."
    if released:
        return "This is the last open prerequisite for follow-up work."
    if trial == "backup":
        return (
            "The 30-day forecast depends on you. Check whether a backup would help."
            if row["owner"]
            else "No owner is confirmed. Compare coverage with a backup."
        )
    if linked:
        return "This step has no open prerequisite and has saved guidance to review."
    return "No prerequisite remains open. Check progress before relying on completion."


def _independent_loop(key, items, children, reached, skipped):
    """Only diagnose a source component once, never its dependent tail.

    All open ancestors must be reachable back from this member. An outside
    prerequisite (even an already inspected one) keeps the component waiting.
    A shared downstream task does not merge otherwise independent components.
    """
    if not any(p in reached for p in items[key]["depends"]):
        return False
    seen, pending = set(), [key]
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        if node in skipped or node not in reached:
            return False
        seen.add(node)
        pending.extend(p for p in items[node]["depends"] if p in children)
    return True


def _choose(view, history, today, cancel, exclude):
    _active(cancel)
    due, guided = _validate(view, history, today, cancel)
    _active(cancel)
    if not view["open"]:
        return None
    items = view["items"]
    # A recorded completion cuts the path. No deadline or release travels
    # through a closed item, even if its earlier prerequisites remain open.
    children = {r["id"]: [] for r in view["open"]}
    releases = {k: [] for k in children}
    roots = []
    for k in children:
        parents = [p for p in items[k]["depends"] if p in children]
        if not parents:
            roots.append(k)
        for p in parents:
            children[p].append(k)
        if len(parents) == 1 and parents[0] != k and items[k]["status"] in ("queued", "running"):
            releases[parents[0]].append(k)

    # Prefer ordinary roots. Once exhausted, check each independent loop
    # even in a mixed plan. At most two bounded walks per candidate.
    skipped = frozenset()
    if exclude is not None:
        # Skip reviewed candidates, never their edges or their forecasts.
        # Finishing all independent roots does not make a dependent eligible.
        skipped = frozenset((exclude,)) if type(exclude) is str else exclude
        _check(type(skipped) is frozenset and 0 < len(skipped) <= len(children) and skipped.issubset(children))
        roots = [k for k in roots if k not in skipped]
        if len(skipped) == len(children):
            return None
    baseline = {r["id"]: r["state"] for r in forecast(view["cases"], days=30, absent=True, today=today)}
    _active(cancel)
    loop = not roots
    best = None
    for key in roots or children:
        _active(cancel)
        if key in skipped:
            continue
        reached, todo = set(), [key]
        while todo:
            current = todo.pop()
            if current not in reached:
                reached.add(current)
                todo.extend(children[current])
        if loop and not _independent_loop(key, items, children, reached, skipped):
            continue
        row = items[key]
        downstream = reached - {key}
        nearest = min((due[k] for k in reached if k in due), default=10**9)
        urgency = 0 if nearest < 0 else 1 if nearest <= 7 else 2
        inherited = due.get(key) != nearest
        release = releases[key]
        risk = baseline[key]
        # Only a ready, known task can change to covered under an assumed
        # delegate. Prefer testing completion if it clears a direct dependency.
        backup = (
            not loop
            and not release
            and row["status"] in ("queued", "running")
            and row["owner"] in ("self", "")
            and risk in ("away", "unknown")
        )
        trial = "backup" if backup else "completion"
        linked = bool(guided and not guided.isdisjoint(guidance._distances(view, key)))
        # Urgent dates propagate from downstream. Then prefer observed
        # blockers and direct changes over the total size of the branch.
        rank = (
            urgency,
            row["status"] != "blocked",
            nearest if urgency < 2 else 0,
            -len(release),
            nearest >= 30,
            risk not in ("away", "unknown"),
            -len(downstream),
            nearest,
            not linked,
            key,
        )
        if best is None or rank < best[0]:
            reason = _reason(loop, row, urgency, inherited, release, trial, linked)
            best = (rank, key, reason, tuple(sorted(release)), tuple(sorted(downstream)), risk, trial)
    _active(cancel)
    if best is None and skipped:
        return None
    _check(best is not None)
    _, key, reason, release, downstream, risk, trial = best
    count = guidance.index(view, key, history).linked_count
    _active(cancel)
    return Priority(key, reason, release, downstream, count, risk, trial)


def choose(view, history, today=None, cancel=None, *, exclude=None):
    """Return a reversible trial suggestion. Never use partial or mixed data."""
    try:
        return _choose(view, history, date.today() if today is None else today, cancel, exclude)
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError, RuntimeError):
        _active(cancel)
        raise ValueError(_INVALID) from None
