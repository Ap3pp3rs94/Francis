"""Review earlier deadlines on a verified workspace graph, without changing dates.

The caller owns source freshness. This checks one current structural snapshot.
Count unique open descendants, even when several routes reach the same item.
A deadline is evidence to review timing, never a promised completion date.
"""

from collections import deque
from dataclasses import dataclass
from datetime import date, timedelta
from graphlib import TopologicalSorter

from francis_scenario_check import MAX_CASES, _assumptions, _index, _key


@dataclass(frozen=True, slots=True, repr=False)
class Deadline:
    due: str
    key: str
    path: tuple[str, ...]
    count: int
    overdue: bool


def _require(ok):
    if not ok:
        raise ValueError


def _forward(index, done, end):
    """Breadth-first search from prerequisites, with canonical shortest routes."""
    children = {k: [] for k in index if k not in done}
    for key in sorted(children):
        for parent in index[key].parents:
            if parent in children:
                children[parent].append(key)
    result = {}
    for root in children:
        due = index[root].due
        queue = deque([root])
        paths = {root: ()}
        matches = {}
        while queue:
            key = queue.popleft()
            for child in children[key]:
                if child in paths:
                    continue
                paths[child] = route = paths[key] + (child,)
                queue.append(child)
                stamp = index[child].due
                # Later or undated intermediate nodes still carry dependencies.
                if stamp and stamp < end and (not due or stamp < due):
                    matches[child] = (stamp, len(route))
        if matches:
            first = min(matches, key=lambda k: (*matches[k], k))
            result[root] = (matches, (root,) + paths[first])
    return result


def _reverse(index, done, order, today, days):
    """Send dated evidence upstream. Never consult the forward answer."""
    # Keep a single shortest next hop per target. Ties use the smaller ID.
    routes = {}
    result = {}
    for key in reversed(order):
        if key in done:
            continue
        row = index[key]
        rollup = routes.setdefault(key, {})
        cutoff = days
        if row.due:
            offset = (date.fromisoformat(row.due) - today).days
            cutoff = min(cutoff, offset)
            if offset < days:
                rollup[key] = (0, key, offset)
        for parent in row.parents:
            if parent in done:
                continue
            table = routes.setdefault(parent, {})
            for target, (steps, _, delta) in rollup.items():
                via = (steps + 1, key, delta)
                if target not in table or via < table[target]:
                    table[target] = via
        matches = {k: (index[k].due, n) for k, (n, _, delta) in rollup.items() if n and delta < cutoff}
        if matches:
            target = min(matches, key=lambda k: (rollup[k][2], rollup[k][0], k))
            path = [key]
            for _ in range(rollup[target][0]):
                path.append(routes[path[-1]][target][1])
            _require(path[-1] == target)
            result[key] = (matches, tuple(path))
    return result


def windows(view, today, days=30, completed=()):
    """Return earlier follow-up dates within [today, today+days) or overdue."""
    try:
        _require(type(today) is date and type(days) is int and days in (7, 30, 90))
        end = (today + timedelta(days=days)).isoformat()
        _require(type(view) is dict and view["state"] == "current" and _key(view["scope"]))
        if "key" in view:
            _require(_key(view["key"]))
        if type(view["cases"]) in (list, tuple) and not view["cases"]:
            _require(view.get("items", {}) == {} and view.get("open", ()) in ([], ()))
            _assumptions(completed, {})
            return {}
        index = _index(view)
        for group in (view["cases"], view.get("items", {}).values(), view.get("open", ())):
            for row in group:
                _require(not row.get("unverified_parent"))
                if row.get("coverage_clock"):
                    _require(not row["due"] and not row["owner"])
        # Validate the entire graph before cutting assumed completions.
        order = tuple(TopologicalSorter({k: row.parents for k, row in index.items()}).static_order())
        done = _assumptions(completed, index) | {k for k in index if index[k].status == "done"}
        evidence = _forward(index, done, end)
        # Verify every qualifying identity, date and distance, and the
        # winning path. An equal count or earliest date alone isn't enough.
        _require(evidence == _reverse(index, done, order, today, days))
        return {
            key: Deadline(index[path[-1]].due, path[-1], path, len(matches), index[path[-1]].due < today.isoformat())
            for key, (matches, path) in evidence.items()
        }
    except (AttributeError, KeyError, IndexError, OverflowError, TypeError, ValueError):
        raise ValueError("Unable to verify linked dates. Check the current plan.") from None


def describe(deadline):
    """No names, record keys or user text enter the displayed finding."""
    if not (
        type(deadline) is Deadline
        and type(deadline.due) is str
        and len(deadline.due) == 10
        and date.fromisoformat(deadline.due).isoformat() == deadline.due
        and type(deadline.path) is tuple
        and 2 <= len(deadline.path) <= MAX_CASES
        and all(_key(k) for k in deadline.path)
        and len(set(deadline.path)) == len(deadline.path)
        and _key(deadline.key)
        and deadline.key == deadline.path[-1]
        and type(deadline.count) is int
        and 0 < deadline.count < MAX_CASES
        and type(deadline.overdue) is bool
    ):
        raise ValueError("Check the linked deadline again.")
    n = len(deadline.path) - 1
    steps = "1 step" if n == 1 else f"{n} steps"
    tense = "was" if deadline.overdue else "is"
    if deadline.count == 1:
        return f"Review timing. A follow-up {steps} away {tense} due {deadline.due}."
    return f"Review timing for {deadline.count} follow-ups. The earliest {tense} due {deadline.due}, {steps} away."


def notice(view, key, today, days=30, completed=()):
    """Plain text for local reviews. Never treat an unavailable check as clear."""
    try:
        found = windows(view, today, days, completed).get(key)
        return describe(found) if found else ""
    except ValueError:
        return "Linked dates could not be verified."
