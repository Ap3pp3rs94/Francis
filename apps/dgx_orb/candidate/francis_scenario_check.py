"""Independent, read-only check of all three views of a scoped rehearsal.

Only the recorded facts and dependencies are evidence. Agreement about a
missing owner or deadline confirms uncertainty, never coverage. This checks
the supplied snapshot, not its freshness or the wording of a description.
"""

from datetime import date
from graphlib import TopologicalSorter

from francis_countercheck import MAX_CASES, MAX_LINKS, _fact, _key, _period, _resolve


def _require(ok):
    if not ok:
        raise ValueError


def _record(row):
    _require(type(row) is dict and all(k in row for k in ("status", "owner", "due")))
    fact = _fact(row)
    coverage = row.get("coverage_state", "none")
    _require(coverage in ("none", "current", "stale") and (coverage != "stale" or not (fact.owner or fact.due)))
    return fact


def _index(view):
    _require(
        type(view) is dict
        and view["state"] == "current"
        and _key(view["scope"])
        and type(view["cases"]) in (list, tuple)
        and 0 < len(view["cases"]) <= MAX_CASES
    )
    index, count = {}, 0
    for row in view["cases"]:
        item = _record(row)
        count += len(item.parents)
        _require(item.board == view["scope"] and item.key not in index and count <= MAX_LINKS)
        index[item.key] = item
    for item in index.values():
        _require(all(p in index for p in item.parents))
        if item.status == "done":
            _require(all(index[p].status == "done" for p in item.parents))
    # A compact view may omit the derived indexes. When present, check just
    # the decision inputs, without reading any names, instructions or notes.
    if "items" in view:
        items = view["items"]
        _require(
            type(items) is dict
            and items.keys() == index.keys()
            and all(_record(items[k]) == fact for k, fact in index.items())
        )
    if "open" in view:
        rows = view["open"]
        pending = {k for k, item in index.items() if item.status != "done"}
        _require(type(rows) in (tuple, list) and len(rows) == len(pending))
        for row in rows:
            item = _record(row)
            _require(item.key in pending and index[item.key] == item)
            pending.remove(item.key)
    return index


def _assumptions(keys, index):
    _require(type(keys) in (tuple, list, set, frozenset) and len(keys) <= len(index))
    _require(all(_key(k) and k in index and index[k].status != "done" for k in keys))
    result = frozenset(keys)
    _require(len(result) == len(keys))
    return result


def _solve(index, order, today, *, days=30, present=False, completed=(), covering=()):
    # Work forward from prerequisites, never from the path asserted by the
    # trial. With the owner present, "self" behaves like a listed delegate.
    solved, paths = {}, {}
    for key in order:
        item = index[key]
        if key in completed:
            item = item._replace(status="restored")
        elif key in covering or (present and item.owner == "self"):
            item = item._replace(owner="delegate")
        result = solved[key] = _resolve(item, solved, today, days)
        paths[key] = (key,) + (paths[result.via] if result.via else ())
    return {k: result.expected for k, result in solved.items()}, paths


def _check(view, trial, today, completed, covering, days, absent):
    _require(type(days) is int and days in (7, 30, 90) and type(absent) is bool)
    _require(type(today) is date and (date.max - today).days >= days)
    index = _index(view)
    _require(type(trial) is dict and trial.keys() == index.keys())
    done = _assumptions(completed, index)
    backups = _assumptions(covering, index)
    _require(backups.isdisjoint(done) and all(index[k].owner != "delegate" for k in backups))
    order = tuple(TopologicalSorter({k: f.parents for k, f in index.items()}).static_order())
    now, current_paths = _solve(index, order, today, days=days, present=True)
    away, away_paths = _solve(index, order, today, days=days, present=not absent)
    expected, paths = _solve(index, order, today, days=days, present=not absent, completed=done, covering=backups)

    # Track *all* upstream backups, including branches other than the one
    # that determined the forecast. A completion cuts propagation here.
    upstream = {}
    for key in order:
        item, row = index[key], trial[key]
        _require(type(row) is dict)
        sources = upstream[key] = set()
        if expected[key] not in ("done", "restored"):
            for parent in item.parents:
                sources.update(upstream[parent])
                if parent in backups:
                    sources.add(parent)
        affected = (
            key in backups
            or bool(sources)
            or paths[key] != current_paths[key]
            or paths[key] != away_paths[key]
            or any(not now[p] == away[p] == expected[p] for p in paths[key])
        )
        fields = dict(
            id=key,
            board=item.board,
            revision=item.revision,
            due=item.due,
            period=_period(item.due, today, days),
            now=now[key],
            without_assumptions=away[key],
            state=expected[key],
        )
        _require(all(type(row[name]) is str and row[name] == value for name, value in fields.items()))
        _require(
            type(row["path"]) in (tuple, list)
            and len(row["path"]) == len(paths[key])
            and tuple(row["path"]) == paths[key]
            and row["affected"] is affected
            and row["coverage_assumed"] is (key in backups)
            and row["coverage_dependency"] is bool(sources)
            and type(row["upstream_backups"]) is tuple
            and row["upstream_backups"] == tuple(sorted(sources))
        )
    # A different path or backup reach alone is not a changed outlook.
    return tuple(sorted(k for k in index if k not in done and k not in backups and expected[k] != away[k]))


def verify(view, trial, today, *, completed=(), covering=(), days=30, away=True):
    """Return other changed IDs only after checking every scoped forecast row."""
    try:
        return _check(view, trial, today, completed, covering, days, away)
    except (KeyError, TypeError, ValueError, OverflowError, RuntimeError):
        if type(days) is int and days == 30 and away is True:
            raise ValueError("Incomplete or inconsistent 30-day scenario.") from None
        raise ValueError("Incomplete or inconsistent scenario.") from None
