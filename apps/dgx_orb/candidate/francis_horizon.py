"""One read-only Hermes board and a bounded, side-effect-free absence scenario.

The board projection intentionally excludes free text, chat and project paths.
A Hermes worker assignment is not proof that someone can cover the user. A
scheduled release time is not a due date. Only a local plan can supply either.
"""

from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

MAX_CASES = 256
MAX_LINKS = 1024
_BOARDS = {"default": "kanban.db", "artcraft-repairs": "kanban/boards/artcraft-repairs/kanban.db"}
# Same trusted (board, card) aliases as the Orb map. Never copy a task title.
_TOPICS = {}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_QUEUE = ("ready", "todo", "triage", "scheduled", "review")
_RUNS = {
    "blocked": "Last run blocked.",
    "failed": "Last run failed.",
    "timed_out": "Last run timed out.",
    "crashed": "Last run crashed.",
}
# Only these event classes have a meaning here. Never select an event payload.
_MILESTONES = (
    "assigned",
    "attached",
    "blocked",
    "cancelled",
    "completed",
    "crashed",
    "dependency_wait",
    "failed",
    "promoted",
    "timed_out",
    "unblocked",
)


def _check(value):
    if not value:
        raise ValueError("Incomplete or ambiguous scenario evidence.")


def _file(path):
    info = path.lstat()
    _check(
        stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1 and not info.st_mode & 0o002
    )
    return info


def _identity(path, board):
    _check(path.resolve(strict=True) == path)
    info = _file(path)
    # A redirect in any SQLite sidecar invalidates the observation too.
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            _file(path.with_name(path.name + suffix))
        except FileNotFoundError:
            pass
    marker = b""
    if board != "default":
        meta = path.with_name("board.json")
        _check(_file(meta).st_size <= 65536)
        marker = meta.read_bytes()
        data = json.loads(marker.decode("utf-8-sig"))
        _check(isinstance(data, dict) and data.get("slug") == board and not data.get("archived"))
    return info.st_dev, info.st_ino, hashlib.sha256(marker).hexdigest()


def _status(raw, block_kind, outcome, active):
    if raw == "blocked":
        note = "Input requested." if block_kind == "needs_input" else "Review the board card."
        return "blocked", _RUNS.get(outcome, "Marked blocked.") + " " + note
    if raw == "done":
        return "done", "Marked done on the board."
    if raw in _QUEUE:
        return "queued", {
            "review": "Awaiting review.",
            "scheduled": "Scheduled. Due date unknown.",
            "triage": "Awaiting triage.",
        }.get(raw, "Queued on the board.")
    if raw == "running":
        return (
            ("running", "Recent heartbeat and active claim.")
            if active
            else ("unknown", "Marked running. Activity unconfirmed.")
        )
    return "unknown", "Unrecognized board state."


class _Cards(dict):
    """Internal revision details, never sent to the UI or a reviewer."""

    def __init__(self):
        super().__init__()
        self.backfills = {}
        self.repeats = set()
        self.uncertain = set()

    def gap(self, key, detail):
        # Retain the latest actual row for history, but never interpret an
        # out-of-order or undated source as proof of a new request.
        self.uncertain.add(key)
        self.backfills.setdefault(key, []).append(detail)


def _pairs(db, cards):
    # For one event and one run with exactly the same timestamp, a late
    # counterpart may complete the pair. A second event OR a second run
    # at that time is distinct. Bind that distinction to the same read.
    pairs = []
    for key, (row, state, _, _, marks) in cards.items():
        if (
            state != "blocked"
            or row[2] != "needs_input"
            or row[10:12] != ("blocked", "blocked")
            or type(row[12]) is not int
        ):
            continue
        for kind, number, stamp in marks or ():
            if kind == "blocked" and stamp == row[12]:
                pairs.append((key, stamp, number, row[9]))
    for i in range(0, len(pairs), 128):
        batch = pairs[i : i + 128]
        query = """SELECT column1 FROM (VALUES %s) AS pairs WHERE
            EXISTS (SELECT 1 FROM task_events WHERE task_id=pairs.column1 AND kind='blocked'
                    AND created_at=pairs.column2 AND id<>pairs.column3)
            OR EXISTS (SELECT 1 FROM task_runs WHERE task_id=pairs.column1 AND outcome='blocked'
                       AND ended_at=pairs.column2 AND id<>pairs.column4)
        """ % ",".join("(?,?,?,?)" for x in batch)
        for (k,) in db.execute(query, tuple(v for pair in batch for v in pair)):
            _check(k in cards)
            cards.repeats.add(k)


def _rows(db, now):
    # Keep the version tied to the same snapshot as the dependencies. New
    # comments and events invalidate a recommendation without exporting text.
    # Older boards lack some or all of the dates. Keep reading the projection
    # and mark the missing dates in the trace rather than substituting read time.
    def columns(table):
        return {c[1] for c in db.execute("PRAGMA table_info(" + table + ")")}

    start = "r.started_at" if "started_at" in columns("task_runs") else "NULL"
    comment = (
        "(SELECT created_at FROM task_comments WHERE task_id=t.id ORDER BY id DESC LIMIT 1)"
        if "created_at" in columns("task_comments")
        else "NULL"
    )
    last_comment = "(SELECT MAX(created_at) FROM task_comments WHERE task_id=t.id)" if comment != "NULL" else "NULL"
    undated = (
        "EXISTS (SELECT 1 FROM task_comments WHERE task_id=t.id AND (created_at IS NULL OR created_at<t.created_at))"
        if comment != "NULL"
        else "0"
    )
    dated = {"kind", "created_at"} <= columns("task_events")
    rows = db.execute(
        f"""
      SELECT t.id,t.status,t.block_kind,t.created_at,t.completed_at,t.assignee,
             t.current_run_id,t.claim_expires,t.last_heartbeat_at,
             r.id,r.status,r.outcome,r.ended_at,
             (SELECT MAX(id) FROM task_events WHERE task_id=t.id),
             (SELECT MAX(id) FROM task_comments WHERE task_id=t.id), {start}, {comment}, {last_comment},
             {undated}, (SELECT MAX(ended_at) FROM task_runs WHERE task_id=t.id)
      FROM tasks t LEFT JOIN task_runs r ON r.task_id=t.id AND
            r.id=(SELECT MAX(id) FROM task_runs WHERE task_id=t.id)
      WHERE t.status != 'archived'
      ORDER BY CASE t.status WHEN 'blocked' THEN 0 WHEN 'review' THEN 1
             WHEN 'running' THEN 2 WHEN 'done' THEN 4 ELSE 3 END,
             COALESCE(t.completed_at,t.created_at) DESC,t.id LIMIT ?
    """,
        (MAX_CASES + 1,),
    ).fetchall()
    limited = len(rows) > MAX_CASES
    cards = _Cards()
    for record in rows[:MAX_CASES]:
        row, newest, missing, last_end = record[:-3], *record[-3:]
        # The most recently indexed comment may be a backfill. Bind its
        # own date as well as the newest observed date. Invalid latest dates
        # stay gaps instead of becoming a positive signal.
        if newest != row[-1]:
            cards.backfills[row[0]] = [("comment", row[-1], newest)]
            if type(row[-1]) is int and type(row[3]) is int and row[3] <= row[-1] <= now:
                row = (*row[:-1], newest)
        key, raw, kind, _, _, _, current, expires, hb, run, status, outcome, ended = row[:13]
        _check(_ID.fullmatch(key) and key not in cards)
        if missing:
            cards.gap(key, ("undated comment",))
        if ended is not None and last_end != ended:
            cards.gap(key, ("run", ended, last_end))
        active = (
            current is not None
            and current == run
            and status == "running"
            and ended is None
            and isinstance(expires, (int, float))
            and expires > now
            and isinstance(hb, (int, float))
            and 0 <= now - hb <= 300
        )
        state, note = _status(raw, kind, outcome or status, active)
        cards[key] = (row, state, note, [], [] if dated else None)
    # Never truncate a prerequisite list into a false clear path.
    if cards:
        query = (
            "SELECT child_id,parent_id FROM task_links WHERE child_id IN ("
            + (",".join("?" for _ in cards))
            + ") ORDER BY child_id,parent_id LIMIT ?"
        )
        for i, (child, parent) in enumerate(db.execute(query, (*cards, MAX_LINKS + 1))):
            _check(i < MAX_LINKS and _ID.fullmatch(parent) and parent not in cards[child][3])
            cards[child][3].append(parent)
        if dated:
            # Bind the displayed dates and kinds to the revision, even for a
            # correction that doesn't advance the latest event ID. One record
            # per kind and card keeps a long heartbeat history out of memory.
            query = """
              SELECT e.task_id,e.kind,e.id,e.created_at,g.newest,g.missing FROM task_events e
              JOIN (SELECT MAX(m.id) AS n, MAX(m.created_at) AS newest,
                           MAX(CASE WHEN m.created_at IS NULL OR m.created_at<t.created_at
                                    THEN 1 ELSE 0 END) AS missing
                    FROM task_events m JOIN tasks t ON t.id=m.task_id
                    WHERE m.task_id IN (%s) AND m.kind IN (%s) GROUP BY m.task_id,m.kind) g
              ON e.id=g.n ORDER BY e.task_id,e.id LIMIT ?
            """ % (",".join("?" for _ in cards), ",".join("?" for _ in _MILESTONES))
            cap = len(cards) * len(_MILESTONES)
            for i, (key, kind, number, stamp, newest, missing) in enumerate(
                db.execute(query, (*cards, *_MILESTONES, cap + 1))
            ):
                _check(i < cap and key in cards and kind in _MILESTONES)
                if missing:
                    cards.gap(key, ("undated event", kind))
                # A block is a specific request occurrence, tied to its
                # actual row and expiry. Never transplant a timestamp onto
                # its identifier. Other milestones describe dated activity.
                if kind != "blocked" and stamp != newest:
                    cards.backfills.setdefault(key, []).append((kind, stamp, newest))
                    birth = cards[key][0][3]
                    if type(stamp) is int and type(birth) is int and birth <= stamp <= now:
                        stamp = newest
                cards[key][4].append((kind, number, stamp))
            _pairs(db, cards)
    return cards, limited


def _revisions(token, board, cards):
    # A changed upstream fact invalidates a derived decision even when this
    # card and its direct parents have not changed. Keep unrelated rows stable.
    base = {
        key: hashlib.sha256(repr((token, board, key, _TOPICS.get((board, key)), entry)).encode()).digest()
        for key, entry in cards.items()
    }
    # Keep ordinary board revisions compatible with saved forecasts and
    # coverage. Corrected dates and ambiguous source pairs require a recheck.
    if isinstance(cards, _Cards):
        for key in cards.repeats | cards.backfills.keys():
            extra = (cards.backfills.get(key), key in cards.repeats)
            base[key] = hashlib.sha256(base[key] + repr(extra).encode()).digest()
    for key in cards:
        visited, pending = set(), [key]
        while pending:
            item = pending.pop()
            if item in visited or item not in cards:
                continue
            visited.add(item)
            pending.extend(cards[item][3])
        digest = hashlib.sha256(base[key])
        for parent in sorted(visited - {key}):
            digest.update(base[parent])
        yield key, digest.hexdigest()


def _closed_wal(path):
    # SQLite can create -shm and -wal even for mode=ro. An idle, checkpointed
    # WAL database with neither file can be read without locking only while
    # its main file and both sidecar absences stay stable. Never ignore a WAL.
    with path.open("rb") as source:
        if source.read(20)[18:] != b"\x02\x02":
            return None
        info = os.fstat(source.fileno())
    wal, shm = (path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-shm"))
    _check(wal == shm)
    if not wal:
        return info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _source(home, board):
    """Bind every query in a batch to one trusted read transaction and deadline."""
    path = Path(home) / ".hermes" / _BOARDS[board]
    token = _identity(path, board)
    closed = _closed_wal(path)
    uri = path.as_uri() + "?mode=ro" + ("&immutable=1" if closed else "")
    now = time.time()
    limit = time.monotonic() + 0.20
    with closing(sqlite3.connect(uri, uri=True, timeout=0.05)) as db:
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
        db.set_progress_handler(lambda: int(time.monotonic() > limit), 2000)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        yield db, now, token, limit
        _check(token == _identity(path, board))
        _check(closed == _closed_wal(path))


def _snapshot(home, board):
    """Projection and dated evidence share one trusted read transaction."""
    with _source(home, board) as (db, now, token, _):
        cards, limited = _rows(db, now)
    return now, token, cards, limited


_WINDOW_LIMIT = 4096


def _window_rows(db, cards, keys, first, end, now):
    if any(cards[key][4] is None for key in keys):
        return (), keys, frozenset()
    missing = {key for key in keys if type(cards[key][0][3]) is not int or not 0 < cards[key][0][3] <= now}
    # Invalid dates cannot reliably be assigned to any window. Only project
    # their affected keys. A valid date outside the window costs no row budget.
    source = """
      FROM task_events e JOIN tasks t ON t.id=e.task_id
      WHERE e.task_id IN (%s) AND e.kind IN (%s)
    """ % (",".join("?" for _ in keys), ",".join("?" for _ in _MILESTONES))
    params = (*sorted(keys), *_MILESTONES, now)
    valid = """typeof(e.created_at)='integer' AND typeof(t.created_at)='integer'
               AND t.created_at>0 AND e.created_at>=t.created_at AND e.created_at<=?"""
    for (key,) in db.execute("SELECT DISTINCT e.task_id " + source + " AND NOT (" + valid + ")", params):
        _check(key in keys)
        missing.add(key)
    # Event IDs order writes, not dates. A correction to an older row may
    # be the only evidence for this task after the 30-day window.
    later = frozenset()
    if end <= now:
        query = "SELECT DISTINCT e.task_id " + source + " AND " + valid + " AND e.created_at>=?"
        later = frozenset(key for (key,) in db.execute(query, (*params, end)))
        _check(later <= keys)
    # Equal timestamps, including exact duplicates, represent separate events.
    query = (
        "SELECT e.task_id,e.kind,e.created_at "
        + source
        + " AND "
        + valid
        + """
      AND e.created_at>=? AND e.created_at<?
      ORDER BY e.created_at DESC,e.task_id,e.kind LIMIT ?
    """
    )
    rows = tuple(db.execute(query, (*params, first, end, _WINDOW_LIMIT + 1)))
    _check(
        len(rows) <= _WINDOW_LIMIT
        and all(
            key in keys
            and kind in _MILESTONES
            and type(stamp) is int
            and first <= stamp < end
            and cards[key][0][3] <= stamp <= now
            for key, kind, stamp in rows
        )
    )
    return rows, frozenset(missing), later


def window_events(home, board, keys, start, until):
    """Return selected milestones in [start, until), plus full board revisions.

    A historical correction may leave the latest milestone per kind unchanged.
    Revalidate event rows, missing keys and keys with later valid milestones
    as well as the source revisions.
    """
    _check(type(board) is str and board in _BOARDS)
    _check(
        type(keys) is frozenset
        and 0 < len(keys) <= MAX_CASES
        and all(type(k) is str and _ID.fullmatch(k) and not re.fullmatch("local-[0-9a-f]{20}", k) for k in keys)
    )
    _check(type(start) is date and type(until) is date and until - start == timedelta(days=30))
    try:
        # Each local midnight has its own UTC offset, including across DST.
        first, end = (int(datetime.combine(day, datetime.min.time()).timestamp()) for day in (start, until))
        with _source(home, board) as (db, now, token, limit):
            version = db.execute("PRAGMA data_version").fetchone()
            cards, limited = _rows(db, now)
            _check(not limited and keys <= cards.keys() and all(p in cards for card in cards.values() for p in card[3]))
            rows, missing, later = _window_rows(db, cards, keys, first, end, now)
            revisions = dict(_revisions(token, board, cards))
            # A concurrent WAL writer can commit without changing the inode.
            db.rollback()
            _check(version == db.execute("PRAGMA data_version").fetchone())
        _check(time.monotonic() <= limit)
        return now, revisions, rows, missing, later
    except (KeyError, ValueError, TypeError, RuntimeError, OverflowError, OSError, sqlite3.Error):
        raise ValueError("Incomplete or ambiguous scenario evidence.") from None


def _request(token, board, card, now, *, repeated=False):
    """Bind a request to its source occurrence, independent of incidental revisions."""
    row, state, _, _, milestones = card
    if state != "blocked" or row[2] != "needs_input":
        return {}
    # The existing projection includes the latest event of each kind and latest
    # run. Use their IDs to distinguish two requests in the same second, without
    # disclosing either ID. A matching run/event pair represents one block.
    sources = [(stamp, "event", number) for kind, number, stamp in milestones or () if kind == "blocked"]
    if row[11] == "blocked":
        sources.append((row[12], "run", row[9]))
    created = row[3]
    if (
        not sources
        or type(created) is not int
        or created <= 0
        or any(type(t) is not int or not created <= t <= now for t, _, _ in sources)
    ):
        return {}
    stamp = max(t for t, _, _ in sources)

    def opaque(parts):
        identity = (token, board, row[0], row[3], parts)
        return hashlib.sha256(repr(identity).encode()).hexdigest()[:32]

    parts = tuple(s for s in sources if s[0] == stamp)
    result = dict(request=opaque(parts), requested_at=stamp)
    if (
        len(parts) == 2
        and not repeated
        and row[10] == "blocked"
        and type(row[15]) is int
        and created <= row[15] <= stamp
    ):
        # The original p3 token stays intact. These two prior encodings
        # can suppress a duplicate question, never authorize a response.
        result["request_aliases"] = tuple(opaque((part,)) for part in parts)
    return result


def read_board(home: Path, board: str) -> dict:
    """Read one explicitly selected board under the user's home, or fail closed."""
    try:
        now, token, cards, limited = _snapshot(home, board)
        cases = []
        for key, rev in _revisions(token, board, cards):
            row, state, note, parents, _ = cards[key]
            title = _TOPICS.get((board, key), f"Task {key}")
            request = (
                {}
                if key in getattr(cards, "uncertain", ())
                else _request(token, board, cards[key], now, repeated=key in getattr(cards, "repeats", ()))
            )
            # A stable lifetime, distinct from the changing revision and
            # the much narrower occurrence of a single request. No raw
            # filesystem identity or creation date leaves the reader here.
            source = None
            if type(row[3]) is int and 0 < row[3] <= now:
                source = hashlib.sha256(repr(("source-1", token, board, key, row[3])).encode()).hexdigest()[:24]
            cases.append(
                dict(
                    id=key,
                    revision=rev,
                    title=title,
                    status=state,
                    reason=note,
                    owner="",
                    depends=parents,
                    due="",
                    board=board,
                    source_key=source,
                    raw_status=row[1] if row[1] in (*_QUEUE, "done", "blocked", "running") else "unknown",
                    observed=now,
                    **request,
                )
            )
            limited |= any(k not in cards for k in parents)
        msg = (
            "Partial board. Some tasks or prerequisites are unavailable."
            if limited
            else ("Current board, excluding archived tasks. Due dates and owner coverage are unknown.")
        )
        return dict(state="limited" if limited else "current", cases=cases, note=msg, observed=now)
    except (KeyError, ValueError, TypeError, RuntimeError, OSError, sqlite3.Error):
        return dict(state="unavailable", cases=[], note="Board unavailable. Coverage is unknown.")


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    _check(isinstance(value, str) and len(value) == 10)
    stamp = date.fromisoformat(value)
    _check(stamp.isoformat() == value)
    return stamp


_HARD = ("blocked", "away", "waiting")


def _resolve_cycles(rows, result):
    """Resolve open loops and their consumers without using DFS arrival order.

    A real impediment still means waiting. Grow paths from established
    impediments one link per round, using prerequisite order for ties. Where
    there is no such evidence show the loop, never infer clearance or coverage.
    """
    pending = {k for k, verdict in result.items() if verdict is None}
    while pending:
        waiting = {}
        for key in pending:
            for parent in rows[key]["depends"]:
                evidence = result.get(parent)
                if evidence and evidence[0] in _HARD:
                    waiting[key] = (
                        "waiting",
                        "Unresolved prerequisite. Check the dependency cycle.",
                        [key] + evidence[2],
                    )
                    break
        if not waiting:
            break
        result.update(waiting)
        pending.difference_update(waiting)

    # Every remaining item reaches a loop through another unresolved item.
    # Follow one real chain until its first repeat (at most MAX_CASES + 1 IDs).
    step = {k: next(p for p in rows[k]["depends"] if p in pending) for k in pending}
    for key in pending:
        path, seen = [key], set()
        while path[-1] not in seen:
            seen.add(path[-1])
            path.append(step[path[-1]])
        result[key] = "unknown", "Dependency cycle.", path


def forecast(cases, days=30, absent=True, restored=(), today=None):
    """Model [today, today + days) in one scope, without changing the observations.

    'restored' is an explicit hypothetical completion, never a board write.
    The path starts at the case and points to one decisive chain of evidence.
    A missing, cyclic or stale dependency cannot establish coverage.
    """
    _check(type(days) is int and 1 <= days <= 366 and type(absent) is bool)
    start = date.today() if today is None else _date(today)
    end = start + timedelta(days=days)
    _check(isinstance(cases, (list, tuple)) and len(cases) <= MAX_CASES)
    rows, boards, links = {}, set(), 0
    for c in cases:
        _check(isinstance(c, dict))
        key, parents = c.get("id"), c.get("depends", ())
        _check(isinstance(key, str) and _ID.fullmatch(key) and key not in rows)
        _check(isinstance(parents, (list, tuple)) and len(parents) + links <= MAX_LINKS)
        _check(all(isinstance(p, str) and _ID.fullmatch(p) for p in parents))
        _check(len(parents) == len(set(parents)) and isinstance(c.get("board", ""), str))
        boards.add(c.get("board", ""))
        links += len(parents)
        rows[key] = c
    _check(len(boards) <= 1 and isinstance(restored, (list, tuple, set, frozenset)))
    _check(len(restored) <= MAX_CASES and all(isinstance(k, str) and k in rows for k in restored))
    assumed = set(restored)
    result = {}

    def visit(k):
        if k in result:
            return result[k]
        if k not in rows:
            return "unknown", "Missing prerequisite.", [k]
        # A back edge leaves the entire dependent branch pending. Caching a
        # partial unknown here would make the first visited case decide it.
        result[k] = None
        c = rows[k]
        state = c.get("status")
        period = periods[k]
        owner = c.get("owner", "")
        if state == "done":
            verdict = "done", "Marked done.", [k]
        elif k in assumed:
            verdict = "restored", "Assumed complete in this scenario only.", [k]
        elif state == "blocked":
            verdict = "blocked", "Already blocked. Check the source before assigning a cause.", [k]
        elif state not in ("running", "queued"):
            verdict = "unknown", "Current status unverified.", [k]
        else:
            pending = [visit(p) for p in c.get("depends", ())]
            if None in pending:
                return None
            hard = next((r for r in pending if r[0] in _HARD), None)
            gap = next((r for r in pending if r[0] == "unknown"), None)
            open_parent = next((r for r in pending if r[0] in ("covered", "later")), None)
            if hard:
                verdict = "waiting", "Unresolved prerequisite.", [k] + hard[2]
            elif gap:
                verdict = "unknown", gap[1], [k] + gap[2]
            elif open_parent:
                verdict = "waiting", "Prerequisite still open. Completion time unknown.", [k] + open_parent[2]
            elif absent and owner == "self":
                if period == "later":
                    verdict = "later", "Due after the absence. Preparation time unknown.", [k]
                else:
                    verdict = "away", "Requires you if needed during the absence.", [k]
            elif owner in ("self", "delegate"):
                verdict = "covered", "Owner identified. Completion unverified.", [k]
            else:
                verdict = "unknown", "Owner coverage unverified.", [k]
        result[k] = verdict
        return verdict

    periods = {}
    for k, c in rows.items():
        due = _date(c["due"]) if c.get("due") else None
        periods[k] = "unknown" if not due else "overdue" if due < start else "later" if due >= end else "within"
    for k in rows:
        visit(k)
    _resolve_cycles(rows, result)
    out = []
    for k, c in rows.items():
        state, detail, path = result[k]
        if state not in ("done", "restored") and periods[k] == "unknown":
            detail += " No due date."
        out.append(
            dict(
                id=k,
                state=state,
                detail=detail,
                path=path,
                period=periods[k],
                board=c.get("board", ""),
                revision=c.get("revision", ""),
                due=c.get("due", ""),
            )
        )
    return out


def check_marks(marks):
    """Count distinct seconds per mark after the saved reading, in its calendar window."""
    _check(
        type(marks) is dict
        and len(marks) == 5
        and all(type(k) is str for k in marks)
        and marks.keys() == {"start", "cut", "until", "read", "rows"}
    )
    start, cut, until, read = (marks[k] for k in ("start", "cut", "until", "read"))
    _check(all(type(t) is int and 0 < t <= 253402300799 for t in (start, cut, until, read)))
    # A date-only forecast excludes its whole first day, even during that day.
    _check(start <= cut < until and start <= read)
    rows = marks["rows"]
    _check(type(rows) is list and len(rows) <= 4097)
    buckets = {kind: set() for kind in ("blocked", "unblocked", "completed", "cancelled")}
    for event in rows:
        _check(type(event) is list and len(event) == 2)
        stamp, kind = event
        _check(
            type(stamp) is int and start <= stamp < until and stamp <= read and type(kind) is str and kind in buckets
        )
        if stamp > cut:
            buckets[kind].add(stamp)

    latest = max(max(seconds, default=0) for seconds in buckets.values())
    at_end = [kind for kind, seconds in buckets.items() if latest in seconds]
    counts = {kind: len(seconds) for kind, seconds in buckets.items()}
    counts["stamp"] = latest
    counts["last"] = "tie" if len(at_end) > 1 else next(iter(at_end), "")
    return counts


def unlock_trial(facts, selected, done):
    """Specialist. Rehearse each possible extra completion independently."""
    rows = {r["id"]: r for r in facts}
    satisfied = set(done) | {selected} | {k for k, r in rows.items() if r["status"] == "done"}
    targets = sorted(
        k
        for k, r in rows.items()
        if selected in r["depends"]
        and k != selected
        and rows[selected]["status"] != "done"
        and r["status"] in ("queued", "running")
    )
    omitted = [k for k in targets if k in done]
    remaining = [k for k in targets if k not in done]
    before = [k for k in remaining if all(t in satisfied for t in rows[k]["depends"])]
    loops = [k for k in remaining if k in rows[k]["depends"]]
    waiting = [k for k in remaining if k not in before]
    candidates = sorted({p for k in waiting for p in rows[k]["depends"] if p != k and p not in satisfied})
    tests = {}
    leaders, high = [], 0
    for p in candidates:
        after = satisfied | {p}
        tests[p] = [k for k in waiting if k != p and all(t in after for t in rows[k]["depends"])]
        count = len(tests[p])
        if count > high:
            high, leaders = count, [p]
        elif count and count == high:
            leaders.append(p)
    changed = {k for group in tests.values() for k in group}
    return dict(
        baseline=before,
        assumed=omitted,
        self_links=loops,
        multiple=[k for k in waiting if k not in changed and k not in loops],
        gains=tests,
        leaders=leaders,
        blocked=[k for k in candidates if rows[k]["status"] == "blocked"],
        unknown=[k for k in candidates if rows[k]["status"] == "unknown"],
        upstream=[k for k in candidates if not all(p in satisfied for p in rows[k]["depends"])],
        unowned=sorted(k for k in changed if not rows[k]["owner"]),
        undated=sorted(k for k in changed if not rows[k]["due"]),
    )
