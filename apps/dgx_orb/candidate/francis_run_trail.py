"""Short-lived, selected Hermes run evidence. Nothing here can assign work.

Profile is a label copied onto a run. Even a completed run and matching
completion event may both be synthesized by one manual update.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hashlib
import sqlite3
import time

import francis_horizon as board
import francis_recap as recap

MAX_RUNS = 128
MAX_EVENTS = 1024
STALE = "Run evidence changed or is unavailable. Refresh and open the task again."
_ERRORS = (
    ValueError,
    OSError,
    AttributeError,
    KeyError,
    TypeError,
    IndexError,
    OverflowError,
    RuntimeError,
    sqlite3.Error,
)
_TERMINAL = {
    kind: kind
    for kind in (
        "completed",
        "blocked",
        "cancelled",
        "failed",
        "crashed",
        "timed_out",
        "reclaimed",
        "review_requested",
        "changes_requested",
    )
}
_TERMINAL.update(dependency_wait="blocked", block_loop_detected="blocked")
_SIGNALS = ("claimed", "spawned", "worker_registered", "owner_admitted", "worker_bound", "worker_result", "worker_lost")
_KINDS = (*_TERMINAL, *_SIGNALS)


def _check(value):
    if not value:
        raise ValueError(STALE)


@dataclass(frozen=True, slots=True)
class Run:
    start: int
    end: int | None
    profile: str
    assignment: str
    outcome: str
    link: str
    claimed: bool
    launched: bool
    signals: tuple
    earlier: bool
    terminal: str = ""


@dataclass(frozen=True, slots=True, repr=False)
class Trail:
    state: str
    rows: tuple
    excluded: int
    _identity: str
    _view: str
    _seal: str
    _dates: tuple
    _deadline: float
    # The same board transaction supplies a date and coarse state only.
    comment: int | None
    status: str
    topic: str
    ambiguous: bool
    updates: tuple
    _since: int | None = None

    def validate(self, model, view):
        """Re-read even older linkage or role edits ignored by the board summary."""
        try:
            _check(self._view == view["key"] and 0 < self._deadline - time.monotonic() <= recap.LIMIT)
            (key,) = [k for k, c in view["items"].items() if c.get("source_key") == self._identity]
            if self._dates:
                _check(
                    self._dates[0] == recap._baseline(model, view)[1]
                    and self._dates[1] == recap._history(model, view)[1]
                )
            _check(_read(model, view, key, self._dates, self._deadline, self._since) == self)
            return True
        except _ERRORS:
            raise ValueError(STALE) from None


def _schema(db):
    # Reject an indirect or calculated source before reading run metadata.
    needed = {
        "tasks": dict(id="TEXT", assignee="TEXT"),
        "task_runs": dict(
            id="INTEGER",
            task_id="TEXT",
            status="TEXT",
            outcome="TEXT",
            started_at="INTEGER",
            ended_at="INTEGER",
            profile="TEXT",
        ),
        "task_events": dict(id="INTEGER", task_id="TEXT", kind="TEXT", created_at="INTEGER", run_id="INTEGER"),
    }
    compatible = True
    for name, fields in needed.items():
        listing = db.execute("PRAGMA main.table_list('" + name + "')").fetchall()
        _check(len(listing) == 1 and listing[0][:3] == ("main", name, "table"))
        cols = {r[1]: (r[2].upper(), r[5], r[6]) for r in db.execute("PRAGMA main.table_xinfo(" + name + ")")}
        if not fields.keys() <= cols.keys():
            compatible = False
            continue
        _check(sum(bool(pk) for _, pk, _ in cols.values()) == 1)
        _check(all(cols[k] == (v, int(k == "id"), 0) for k, v in fields.items()))
    return compatible


def _select(db, key):
    # Classify in SQLite. No name, free-form summary or event payload in results.
    runs = tuple(
        db.execute(
            """
        SELECT r.id,r.started_at,r.ended_at,r.status,r.outcome,
          CASE WHEN typeof(profile)!='text' OR trim(profile)='' THEN 'unknown'
               WHEN profile COLLATE BINARY='francis' THEN 'francis' ELSE 'other' END,
          CASE WHEN typeof(t.assignee)!='text' OR trim(t.assignee)='' THEN 'unassigned'
               WHEN typeof(r.profile)!='text' OR trim(r.profile)='' THEN 'unknown'
               WHEN r.profile COLLATE BINARY=t.assignee THEN 'same' ELSE 'different' END
        FROM main.task_runs r JOIN main.tasks t ON t.id COLLATE BINARY=r.task_id
        WHERE r.task_id COLLATE BINARY=? ORDER BY r.id LIMIT ?
        """,
            (key, MAX_RUNS + 1),
        )
    )
    _check(len(runs) <= MAX_RUNS)
    marks = tuple(
        db.execute(
            """
        SELECT id,run_id,kind,created_at FROM main.task_events
        WHERE task_id COLLATE BINARY=? AND run_id IS NOT NULL AND kind COLLATE BINARY IN ("""
            + ",".join("?" for _ in _KINDS)
            + ") ORDER BY id LIMIT ?",
            (key, *_KINDS, MAX_EVENTS + 1),
        )
    )
    _check(len(marks) <= MAX_EVENTS)
    return runs, marks


def _included(t, dates):
    if not dates:
        return True
    _, _, first, until, cut, captured = dates
    day = date.fromtimestamp(t)
    return first <= day < until and t <= captured and (t > cut if cut is not None else day > first)


def _context(db, cards, key, scope, now, dates):
    raw, state, _, _, marks = cards[key]
    born = raw[3]
    ambiguous = key in cards.uncertain or key in cards.repeats

    def valid(t):
        return type(t) is int and born <= t <= now

    latest = raw[-1]
    if raw[14] is not None and not valid(latest):
        ambiguous = True
    if dates:
        # A post-window comment can hide an earlier one from the board summary.
        # Select only a date. Use local midnights, including across DST changes.
        _, _, start, until, cut, captured = dates

        def midnight(day):
            return int(datetime.combine(day, datetime.min.time()).timestamp())

        low = cut + 1 if cut is not None else midnight(start + timedelta(days=1))
        high = min(midnight(until), int(captured) + 1)
        if valid(latest) and latest >= high:
            (latest,) = db.execute(
                """SELECT MAX(created_at) FROM main.task_comments
                WHERE task_id=? AND created_at>=? AND created_at<?""",
                (key, low, high),
            ).fetchone()
        if marks is not None:
            marks = tuple(
                db.execute(
                    """SELECT kind,NULL,MAX(created_at) FROM main.task_events
                WHERE task_id=? AND created_at>=? AND created_at<? AND kind IN ("""
                    + ",".join("?" for _ in board._MILESTONES)
                    + ") GROUP BY kind",
                    (key, low, high, *board._MILESTONES),
                )
            )
    comment = latest if valid(latest) and _included(latest, dates) else None
    # Only fixed aliases for the two known project cards. No arbitrary title.
    topic = board._TOPICS.get((scope, key), "")
    updates = []
    for kind, _, t in marks or ():
        if not valid(t):
            ambiguous = True
        elif _included(t, dates) and kind in (
            "blocked",
            "unblocked",
            "completed",
            "cancelled",
            "failed",
            "timed_out",
            "crashed",
            "dependency_wait",
        ):
            updates.append((t, kind))
    # A board state observed today is never a state at a historical cutoff.
    return comment, ("" if dates else state), topic, ambiguous, tuple(sorted(updates))


def _match(runs, marks, born, now, dates):
    def valid(t):
        return type(t) is int and born <= t <= now

    def eligible(t):
        return _included(t, dates)

    links = defaultdict(list)
    ids = {r[0] for r in runs}
    incomplete = False
    for event, num, kind, stamp in marks:
        if type(num) is not int or num not in ids or event <= 0 or not valid(stamp):
            incomplete = True
            if type(num) is int and num in ids:
                links[num].append((None, None))
            continue
        links[num].append((kind, stamp))
    result = []
    excluded = 0
    for num, start, end, status, outcome, profile, assignment in runs:
        if num <= 0 or not valid(start) or (end is not None and (not valid(end) or end < start)):
            incomplete = True
            continue
        if not eligible(end if end is not None else start):
            excluded += 1
            continue
        active = end is None and status == "running" and outcome is None
        valid_end = (
            end is not None
            and outcome in _TERMINAL.values()
            and (
                status == outcome
                or (status, outcome)
                in (
                    ("done", "completed"),
                    ("review", "review_requested"),
                    ("todo", "reclaimed"),
                    ("ready", "changes_requested"),
                    ("todo", "changes_requested"),
                )
            )
        )
        label = "running" if active else outcome if valid_end else "unknown"
        inconsistent = label == "unknown"
        terminal = []
        signals = []
        for kind, stamp in links[num]:
            if kind is None or stamp < start:
                inconsistent = True
            elif kind in _TERMINAL:
                terminal.append((kind, stamp))
            elif end is not None and stamp > end and kind not in ("worker_result", "worker_lost"):
                incomplete = True
            elif eligible(stamp):
                signals.append((stamp, kind))
        if terminal and (
            not valid_end or len(terminal) != 1 or (_TERMINAL[terminal[0][0]], terminal[0][1]) != (outcome, end)
        ):
            inconsistent = True
        incomplete |= inconsistent
        codes = {kind for _, kind in signals}
        row = Run(
            start,
            end,
            profile,
            assignment,
            label,
            "conflict" if inconsistent else "matched" if terminal else "missing",
            "claimed" in codes,
            "spawned" in codes,
            tuple(sorted(signals)),
            not eligible(start),
            terminal[0][0] if terminal and not inconsistent else "",
        )
        result.append((end if end is not None else start, num, row))
    return ("limited" if incomplete else "current", tuple(row for _, _, row in sorted(result, reverse=True)), excluded)


def _read(model, view, key, dates, deadline, since=None):
    _check(type(key) is str and board._ID.fullmatch(key) and view["live"] is True)
    current = recap._fresh(model, view)
    item = current["items"][key]
    scope = current["scope"]
    _check(
        scope in board._BOARDS
        and item["board"] == scope
        and item["id"] == key
        and item["local"] is False
        and item.get("source_key")
    )
    with board._source(model.home, scope) as (db, now, token, limit):
        _check(now >= view["read_at"] and (not dates or dates[-1] <= now))
        version = db.execute("PRAGMA data_version").fetchone()
        supported = _schema(db)
        cards, limited = board._rows(db, now)
        _check(not limited and all(p in cards for entry in cards.values() for p in entry[3]))
        _check(
            dict(board._revisions(token, scope, cards))
            == {c["id"]: c["revision"] for c in current["cases"] if not c["local"]}
        )
        born = cards[key][0][3]
        _check(type(born) is int and 0 < born <= now)
        if supported:
            runs, marks = _select(db, key)
            state, rows, excluded = _match(runs, marks, born, now, dates)
            seal = hashlib.sha256(repr((runs, marks)).encode()).hexdigest()
        else:
            state, rows, excluded, seal = "unsupported", (), 0, ""
        context = _context(db, cards, key, scope, now, dates)
        if since is not None:
            # Memory needs the intermediate transitions too, including repeated
            # blocks and events in the same second. Read these in the very same
            # transaction as the run links. No comment body or event payload.
            _check(not dates and type(since) is int and born <= since <= now)
            marks, gaps, _ = board._window_rows(db, cards, frozenset((key,)), since, int(now) + 1, now)
            comment, status, topic, ambiguous, _ = context
            updates = [(stamp, kind) for _, kind, stamp in marks]
            if status == "done":
                completed = cards[key][0][4]
                if type(completed) is not int or not born <= completed <= now:
                    ambiguous = True
                elif completed >= since and (completed, "completed") not in updates:
                    updates.append((completed, "done"))
            context = (comment, status, topic, ambiguous or bool(gaps), tuple(sorted(updates)))
        db.rollback()
        _check(version == db.execute("PRAGMA data_version").fetchone())
    _check(time.monotonic() < min(limit, deadline))
    return Trail(state, rows, excluded, item["source_key"], view["key"], seal, dates, deadline, *context, since)


def inspect(model, view, key, *, brief=None, window=None, since=None):
    """Whole task in Focus, or strictly post-cutoff evidence in saved dates."""
    try:
        _check((brief is None) == (window is None))
        dates = ()
        deadline = time.monotonic() + recap.LIMIT
        if window is not None:
            _check(
                type(window) is recap.Window
                and type(brief) is recap.Brief
                and window.validate(model, view, brief)
                and key in window.matches
                and key not in window.identity_uncertain
            )
            dates = (window.token, window.history, window.start, window.until, window.captured_at, window.captured)
            deadline = min(deadline, brief.deadline)
        result = _read(model, view, key, dates, deadline, since)
        if window is not None:
            _check(window.validate(model, view, brief))
        return result
    except _ERRORS:
        raise ValueError(STALE) from None
