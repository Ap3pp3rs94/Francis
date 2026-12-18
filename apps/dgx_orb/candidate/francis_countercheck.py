"""Independent local check of one unmodified 30-day absence projection.

The evaluator sees only scoped identifiers, revisions, dependencies, status,
owner and due date. It never reads or returns titles, messages or instructions.
Agreement checks consistency within the supplied reading, not real completion.
"""

from collections import defaultdict, deque
from datetime import date, datetime
import re
from typing import NamedTuple

MAX_CASES, MAX_LINKS = 256, 1024
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_OPEN = ("queued", "running")
_VERDICTS = {
    "done": "The record is marked done. The actual result still needs verification.",
    "blocked": "The item was already blocked before the absence.",
    "covered": "A delegate is listed. Their availability and delivery are unverified.",
    "away": "The work depends on you during a 30-day absence.",
    "later": "The deadline falls after the absence. Earlier preparation is possible.",
}
_REASONS = {
    "blocked": "A prerequisite is already blocked.",
    "at_risk": "A prerequisite needs you or lacks a confirmed backup.",
    "outstanding": "A prerequisite is still open. Completion time is unknown.",
    "unknown": "A prerequisite lacks enough evidence to establish coverage.",
}


class _Fact(NamedTuple):
    board: str
    key: str
    revision: str
    status: str
    owner: str
    due: str
    parents: tuple


class _Result(NamedTuple):
    expected: str
    consequence: str
    via: str | None = None


def _require(ok):
    if not ok:
        raise ValueError


def _key(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _date(value):
    if type(value) is datetime:
        return value.date()
    if type(value) is date:
        return value
    _require(type(value) is str and len(value) == 10)
    stamp = date.fromisoformat(value)
    _require(stamp.isoformat() == value)
    return stamp


def _fact(raw):
    _require(type(raw) is dict and all(_key(raw.get(k)) for k in ("board", "id", "revision")))
    status, owner, due = raw.get("status", "unknown"), raw.get("owner", ""), raw.get("due", "")
    _require(type(status) is str and status in (*_OPEN, "blocked", "done", "unknown"))
    _require(type(owner) is str and owner in ("", "self", "delegate"))
    _require(type(due) is str)
    if due:
        _date(due)
    parents = raw.get("depends")
    _require(
        type(parents) in (list, tuple)
        and len(parents) <= MAX_LINKS
        and all(_key(p) for p in parents)
        and len(set(parents)) == len(parents)
    )
    return _Fact(raw["board"], raw["id"], raw["revision"], status, owner, due, tuple(parents))


def _index(selected, cases):
    _require(type(cases) in (list, tuple) and 0 < len(cases) <= MAX_CASES)
    index, count = {}, 0
    for raw in cases:
        fact = _fact(raw)
        count += len(fact.parents)
        _require(fact.board == selected.board and fact.key not in index and count <= MAX_LINKS)
        index[fact.key] = fact
    _require(index.get(selected.key) == selected)
    return index


def _period(due, start, horizon=30):
    if not due:
        return "unknown"
    days = (_date(due) - start).days
    return "overdue" if days < 0 else "within" if days < horizon else "later"


def _resolve(fact, solved, start, horizon=30):
    if fact.status not in _OPEN:
        return _Result(fact.status, fact.status)
    # An established impediment wins over a gap. A gap prevents relying on
    # a merely assigned prerequisite. Preserve source order on ties.
    for tier, outlook in (
        (("blocked", "away", "waiting"), "waiting"),
        (("unknown",), "unknown"),
        (("later", "covered"), "waiting"),
    ):
        for parent in fact.parents:
            if solved[parent].expected in tier:
                return _Result(outlook, solved[parent].consequence, parent)
    if fact.owner == "delegate":
        return _Result("covered", "outstanding")
    if not fact.owner:
        return _Result("unknown", "at_risk")
    if _period(fact.due, start, horizon) == "later":
        return _Result("later", "outstanding")
    return _Result("away", "at_risk")


def _derive(key, index, start):
    """Fold leaves upward without reading a forecast or trusting its path."""
    consumers = defaultdict(list)
    pending, solved, missing = {}, {}, set()
    stack = [key]
    while stack:
        child = stack.pop()
        if child in pending:
            continue
        row = index[child]
        pending[child] = 0
        if row.status in _OPEN:
            for parent in row.parents:
                if parent not in index:
                    missing.add(parent)
                    solved[parent] = _Result("unknown", "unknown")
                else:
                    consumers[parent].append(child)
                    pending[child] += 1
                    stack.append(parent)
    ready = deque(k for k, n in pending.items() if n == 0)
    while ready:
        item = ready.popleft()
        solved[item] = _resolve(index[item], solved, start)
        for child in consumers[item]:
            pending[child] -= 1
            if not pending[child]:
                ready.append(child)
    return solved, missing


def _projection(forecast, index):
    """Require the same snapshot. A what-if completion is outside this check."""
    _require(type(forecast) in (list, tuple, dict) and len(forecast) == len(index))
    keyed = type(forecast) is dict
    rows = {}
    for row in forecast.values() if keyed else forecast:
        _require(type(row) is dict and _key(row.get("id")))
        key = row["id"]
        _require(key in index and key not in rows and (not keyed or forecast.get(key) is row))
        fact = index[key]
        for field, value in (("revision", fact.revision), ("board", fact.board), ("due", fact.due)):
            _require(type(row.get(field)) is str and row[field] == value)
        _require(type(row.get("state")) is str and row["state"] in (*_VERDICTS, "waiting", "unknown"))
        _require(type(row.get("period")) is str and row["period"] in ("within", "overdue", "later", "unknown"))
        _require(type(row.get("path")) in (list, tuple) and 1 <= len(row["path"]) <= MAX_CASES + 1)
        rows[key] = row
    return rows


def _compare(index, solved, missing, rows, start):
    """Check timing and each decisive chain for the selected work only."""
    for key, result in solved.items():
        if key in missing:
            continue
        row = rows[key]
        if row["state"] != result.expected:
            return "A projected status disagrees with the recorded work or its prerequisites."
        if row["period"] != _period(index[key].due, start):
            return "The forecast uses a different deadline window."
        step = key
        for reported in row["path"]:
            if type(reported) is not str or reported != step:
                return "The forecast traces a different dependency path."
            step = solved[step].via
        if step is not None:
            return "The forecast stops before the decisive prerequisite."
    return ""


def _check(code, state, finding):
    return dict(code=code, state=state, finding=finding)


def _report(state, summary, checks, result=None):
    return dict(
        state=state,
        summary=summary,
        checks=checks,
        consequence=result.consequence if result else "unknown",
        expected=result.expected if result else None,
    )


def countercheck(case, cases, forecast, *, today=None):
    """Check a raw forecast list or an equivalent rehearsal keyed by ID.

    Supply a 30-day absence without assumed completions. The upstream rows
    lack explicit scenario parameters, so identical outputs for other windows
    cannot be distinguished. 'agree' means consistent, never authorized.
    A mismatch indicates different conclusions, not which source is right.
    """
    try:
        start = date.today() if today is None else _date(today)
        selected = _fact(case)
        index = _index(selected, cases)
    except ValueError:
        msg = "Select a current record from one complete, bounded workspace reading."
        return _report("unavailable", msg, [_check("source", "unavailable", msg)])

    solved, missing = _derive(selected.key, index, start)
    try:
        rows = _projection(forecast, index)
    except ValueError:
        msg = "Use a matching 30-day absence forecast with no assumed completions."
        return _report("unavailable", msg, [_check("forecast", "unavailable", msg)])
    if selected.key not in solved:
        msg = "A dependency loop prevents an independent coverage check."
        return _report("uncertain", msg, [_check("cycle", "uncertain", msg)])

    result = solved[selected.key]
    checks = []
    if missing:
        checks.append(_check("missing", "uncertain", "Some prerequisites are outside this reading."))
    if any(
        verdict.expected == "done" and any(p not in index or index[p].status != "done" for p in index[key].parents)
        for key, verdict in solved.items()
    ):
        checks.append(_check("completion", "uncertain", "A done mark has unconfirmed prerequisites."))
    if result.expected == "unknown":
        if result.via:
            msg = _REASONS[result.consequence]
        elif selected.status == "unknown":
            msg = "The current status is unverified."
        else:
            msg = "No confirmed owner is recorded. Coverage is unknown."
        checks.append(_check("coverage", "uncertain", msg))
    elif result.expected in ("away", "covered") and not selected.due:
        msg = (
            "This needs you if due during the absence. No date is recorded."
            if result.expected == "away"
            else "A delegate is listed. No date confirms when the work is due."
        )
        checks.append(_check("date", "uncertain", msg))
    else:
        msg = _REASONS[result.consequence] if result.via else _VERDICTS[result.expected]
        checks.append(_check("consequence", "agree", msg))

    difference = _compare(index, solved, missing, rows, start)
    if difference:
        checks.append(_check("comparison", "mismatch", difference))
        return _report("mismatch", difference, checks, result)
    checks.append(_check("comparison", "agree", "The 30-day forecast matches the independent reading."))
    state = "uncertain" if any(c["state"] == "uncertain" for c in checks) else "agree"
    return _report(state, checks[0]["finding"], checks, result)


def _preview_order(index):
    """Check every recorded edge before an assumption can hide it."""
    consumers = defaultdict(list)
    pending = {}
    for key, item in index.items():
        _require(item.board == "selected" and item.revision == key)
        pending[key] = len(item.parents)
        for parent in item.parents:
            _require(parent in index)
            _require(item.status != "done" or index[parent].status == "done")
            consumers[parent].append(key)
    ready = deque(k for k, n in pending.items() if not n)
    order = []
    while ready:
        key = ready.popleft()
        order.append(key)
        for child in consumers[key]:
            pending[child] -= 1
            if not pending[child]:
                ready.append(child)
    _require(len(order) == len(index))
    return order


def preview_check(rows, selected, today, choice):
    """Review the anonymous selection without seeing a specialist's projection.

    Fold the same evidence four ways, including each assumption family alone.
    Keep the decisive path for the combined preview only. Nothing is assigned.
    """
    _require(type(choice) is dict and choice.keys() == {"days", "away", "done", "backups"})
    days, away = choice["days"], choice["away"]
    _require(type(days) is int and days in (7, 30, 90) and type(away) is bool)
    _require(type(today) is date and (date.max - today).days >= days)
    _require(type(rows) in (list, tuple) and 0 < len(rows) <= MAX_CASES)
    fields = {"id", "board", "revision", "status", "owner", "due", "depends"}
    _require(all(type(row) is dict and row.keys() == fields for row in rows))
    index = _index(_fact(rows[0]), rows)
    _require(_key(selected) and selected in index)
    _require(index.keys() == {"n" + str(i) for i in range(len(index))})
    order = _preview_order(index)

    def assumptions(keys):
        _require(type(keys) is list and len(keys) <= len(index))
        _require(all(_key(k) and k in index and index[k].status != "done" for k in keys))
        unique = frozenset(keys)
        _require(len(unique) == len(keys))
        return unique

    done = assumptions(choice["done"])
    backups = assumptions(choice["backups"])
    _require(done.isdisjoint(backups) and all(index[k].owner != "delegate" for k in backups))

    def solve(completed, covering):
        solved = {}
        for key in order:
            fact = index[key]
            if key in completed:
                fact = fact._replace(status="restored")
            elif key in covering or (not away and fact.owner == "self"):
                fact = fact._replace(owner="delegate")
            solved[key] = _resolve(fact, solved, today, days)
        return solved

    trial = solve(done, backups)
    path = [selected]
    while trial[path[-1]].via is not None:
        path.append(trial[path[-1]].via)
    prior = solve((), ())[selected].expected
    return dict(
        state=trial[selected].expected,
        period=_period(index[selected].due, today, days),
        path=path,
        prior=prior,
        no_backups=solve(done, ())[selected].expected if done else prior,
        no_completions=solve((), backups)[selected].expected if backups else prior,
    )


def check_marks(marks):
    """Independently scan ordered (second, category) pairs, counting each run once."""
    fields = ("start", "cut", "until", "read", "rows")
    _require(
        type(marks) is dict
        and len(marks) == len(fields)
        and all(type(field) is str and field in fields for field in marks)
    )
    for field in fields[:-1]:
        value = marks[field]
        _require(type(value) is int and 1 <= value < 253402300800)
    _require(marks["cut"] >= marks["start"] and marks["until"] > marks["cut"] and marks["read"] >= marks["start"])
    events = marks["rows"]
    _require(type(events) is list and len(events) < 4098)
    through = min(marks["read"], marks["until"] - 1)
    counts = dict(blocked=0, unblocked=0, completed=0, cancelled=0)
    for pair in events:
        _require(
            type(pair) is list
            and len(pair) == 2
            and type(pair[0]) is int
            and marks["start"] <= pair[0] <= through
            and type(pair[1]) is str
            and pair[1] in counts
        )

    previous = None
    last, stamp = "", 0
    for pair in sorted(events, reverse=True):
        second, code = pair
        if second <= marks["cut"]:
            break
        if pair == previous:
            continue
        if previous is None:
            last, stamp = code, second
        elif second == stamp:
            last = "tie"
        counts[code] += 1
        previous = pair
    return dict(counts, last=last, stamp=stamp)


def unlock_check(facts, selected, done):
    """Reviewer. Count outgoing edges after subtracting completed parents.

    The specialist's choices, releases, forecast, and scores are never inputs.
    """
    open_ids = {r["id"] for r in facts if r["status"] != "done"}
    outstanding = open_ids.difference(done, {selected})
    live = {r["id"]: outstanding.intersection(r["depends"]) for r in facts}
    eligible = {
        r["id"]
        for r in facts
        if selected in open_ids
        and selected != r["id"]
        and r["status"] in ("running", "queued")
        and selected in r["depends"]
    }
    delta = eligible.intersection(outstanding)
    by_parent = defaultdict(set)
    for k in delta:
        for parent in live[k].difference({k}):
            by_parent[parent].add(k)
    gains = {k: sorted(t for t in dependents if len(live[t]) == 1) for k, dependents in by_parent.items()}
    moved = set().union(*gains.values())
    buckets = defaultdict(list)
    for p, group in gains.items():
        if group:
            buckets[len(group)].append(p)
    return dict(
        baseline=sorted(k for k in delta if not live[k]),
        assumed=sorted(eligible.difference(delta)),
        multiple=sorted(k for k in delta if len(live[k]) > 1 and k not in live[k]),
        self_links=sorted(k for k in delta if k in live[k]),
        gains=gains,
        leaders=sorted(buckets[max(buckets)]) if buckets else [],
        unknown=sorted(r["id"] for r in facts if r["status"] == "unknown" and r["id"] in by_parent),
        blocked=sorted(r["id"] for r in facts if r["status"] == "blocked" and r["id"] in by_parent),
        upstream=sorted(p for p in by_parent if live[p]),
        unowned=sorted(r["id"] for r in facts if r["id"] in moved and r["owner"] == ""),
        undated=sorted(r["id"] for r in facts if r["id"] in moved and r["due"] == ""),
    )
