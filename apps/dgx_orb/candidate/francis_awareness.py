"""Join two existing signals locally. No new sensors, transcript, disk log or model calls.

An observation is not an assignment. Only the operator can connect an eligible app
to an item. All references are short lived and confined to the active workspace.
"""

from dataclasses import dataclass, field, replace
from datetime import date
import hashlib
from math import isfinite
import re
import time
from francis_horizon import MAX_CASES, _ID


def _clock(value):
    return type(value) in (int, float) and 0 < value < 253402214400 and isfinite(value)


def _live(observed, until, now):
    return (
        _clock(observed)
        and _clock(until)
        and _clock(now)
        and observed <= now < until <= observed + 120
        and date.fromtimestamp(observed) == date.fromtimestamp(now)
    )


@dataclass(frozen=True, slots=True, repr=False)
class Notice:
    """One scoped occurrence. Renewal changes its lease, not its identity."""

    scope: str
    key: str
    lane: str
    token: str
    observed: float = field(default=0.0, compare=False)
    until: float = field(default=0.0, compare=False)

    aliases: tuple = field(default=(), compare=False)

    def encodings(self):
        """For interruption and dismissal only. A click always checks the exact token."""
        return (self, *(replace(self, token=t, aliases=()) for t in self.aliases))

    def muted(self, hidden):
        return any(hash(n) in hidden for n in self.encodings())

    def verify(self, model, view):
        """Click-time check, including decisions that did not change the board."""
        from francis_recap import signals

        try:
            if self.scope != view["scope"] or not _live(self.observed, self.until, time.time()):
                return False
            snapshot = Snapshot.capture(view)
            checked = replace(snapshot, signals=signals(model, view))
            now = time.time()
            return _live(self.observed, self.until, now) and self in _notices(checked, now)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError, RuntimeError):
            return False


def _candidates(view):
    """No labels, decision text, application names or private record bodies."""
    scope = view["scope"]
    observed = view["read_at"]
    if not _clock(observed):
        return ()
    today = date.fromtimestamp(observed).isoformat()
    result = []
    for row in view["cases"]:
        k = row["id"]
        status = row["status"]
        if (
            row.get("board") != scope
            or row.get("coverage_state") == "stale"
            or row["owner"] not in ("", "self")
            or status not in ("blocked", "queued", "running")
        ):
            continue
        until = observed + 120
        if status == "blocked" and row.get("local") is False:
            token = row.get("request")
            stamp = row.get("requested_at")
            if (
                view.get("live") is not True
                or type(token) is not str
                or not re.fullmatch("[a-f0-9]{32}", token)
                or type(stamp) is not int
                or not 0 < stamp <= observed < stamp + 7 * 86400
            ):
                continue
            aliases = row.get("request_aliases", ())
            if (
                type(aliases) is not tuple
                or len(aliases) not in (0, 2)
                or any(type(t) is not str or not re.fullmatch("[a-f0-9]{32}", t) for t in aliases)
            ):
                continue
            result.append(Notice(scope, k, "input", token, observed, min(until, stamp + 7 * 86400), aliases))
        elif (
            type(row.get("local")) is bool
            and row["owner"] == "self"
            and row["due"]
            and date.fromisoformat(row["due"]).isoformat() == row["due"] <= today
            and all(view["items"][p]["status"] == "done" for p in row["depends"])
        ):
            day = row["due"]
            if not row["local"]:
                # Board IDs can be reused. Bind a date to the creation of
                # this record, independent of edits and coverage renewal.
                source = row.get("source_key")
                if type(source) is not str or not re.fullmatch("[0-9a-f]{24}", source):
                    continue
                day = hashlib.sha256((source + "|" + day).encode()).hexdigest()[:32]
            result.append(Notice(scope, k, "due", day, observed, until))
    return tuple(result)


def _binding(scope, version, observed, rows, notices):
    # Catch a mixed in-memory snapshot without keeping a second copy of its
    # rows. This never replaces re-reading the authoritative source on click.
    return hash((scope, version, observed, rows, tuple((n, n.observed, n.until, n.aliases) for n in notices)))


@dataclass(frozen=True, slots=True, repr=False)
class Snapshot:
    scope: str
    version: str
    observed: float
    rows: tuple
    signals: tuple = ()
    origins: tuple = ()
    # In-process comparisons only. Keep the durable board fingerprints
    # out of session state, UI text, decisions and activity receipts.
    sources: tuple = ()

    @classmethod
    def capture(cls, view):
        if view["state"] != "current" or len(view["cases"]) > MAX_CASES:
            raise ValueError("Work reading unavailable.")
        rows = tuple((r["id"], r["status"], r["owner"], r["due"], r["revision"]) for r in view["cases"])
        if len(dict.fromkeys(r[0] for r in rows)) != len(rows):
            raise ValueError("Work reading changed.")
        # Old four/five-field snapshots have no usable origins.
        notices = _candidates(view)
        origins = (_binding(view["scope"], view["key"], view["read_at"], rows, notices), notices) if notices else ()
        sources = []
        for r in view["cases"]:
            if "source_key" in r:
                tag = r["source_key"]
                if tag is not None and (type(tag) is not str or not re.fullmatch("[0-9a-f]{24}", tag)):
                    raise ValueError("Work source unavailable.")
                sources.append((r["id"], hash((view["scope"], r["id"], tag)) if tag else None))
        return cls(view["scope"], view["key"], view["read_at"], rows, origins=origins, sources=tuple(sources))


def _valid(snapshot):
    """An ill-formed result may never retain the preceding queue."""
    if (
        type(snapshot) is not Snapshot
        or type(snapshot.scope) is not str
        or not snapshot.scope
        or type(snapshot.version) is not str
        or not snapshot.version
        or not _clock(snapshot.observed)
        or type(snapshot.rows) is not tuple
        or len(snapshot.rows) > MAX_CASES
        or type(snapshot.signals) is not tuple
        or len(snapshot.signals) > len(snapshot.rows)
    ):
        return False
    ids = set()
    for row in snapshot.rows:
        if (
            type(row) is not tuple
            or len(row) != 5
            or not all(type(v) is str for v in row)
            or not _ID.fullmatch(row[0])
            or row[0] in ids
            or row[1] not in ("queued", "blocked", "running", "unknown", "done")
            or row[2] not in ("", "self", "delegate")
        ):
            return False
        ids.add(row[0])
    if type(snapshot.sources) is not tuple or len(snapshot.sources) > len(ids):
        return False
    remaining = ids.copy()
    for source in snapshot.sources:
        if (
            type(source) is not tuple
            or len(source) != 2
            or type(source[0]) is not str
            or source[0] not in remaining
            or (source[1] is not None and type(source[1]) is not int)
        ):
            return False
        remaining.remove(source[0])
    for signal in snapshot.signals:
        if (
            type(signal) is not tuple
            or len(signal) != 3
            or type(signal[0]) is not str
            or signal[0] not in ids
            or signal[1] not in ("input", "due")
            or not _clock(signal[2])
            or signal[2] <= snapshot.observed
        ):
            return False
        ids.remove(signal[0])
    return True


def _notices(snapshot, now):
    if not snapshot or not snapshot.signals or type(snapshot.origins) is not tuple or len(snapshot.origins) != 2:
        return ()
    tag, origins = snapshot.origins
    if type(origins) is not tuple or len(origins) > len(snapshot.rows):
        return ()
    by_key = {}
    for n in origins:
        if (
            type(n) is not Notice
            or n.scope != snapshot.scope
            or n.observed != snapshot.observed
            or type(n.lane) is not str
            or n.lane not in ("input", "due")
            or type(n.key) is not str
            or n.key in by_key
            or type(n.token) is not str
            or type(n.aliases) is not tuple
            or len(n.aliases) > 2
            or any(type(t) is not str for t in n.aliases)
            or not _live(n.observed, n.until, n.observed)
        ):
            return ()
        by_key[n.key] = n
    if tag != _binding(snapshot.scope, snapshot.version, snapshot.observed, snapshot.rows, origins):
        return ()
    results = []
    for k, lane, until in snapshot.signals:
        n = by_key.get(k)
        if not n or n.lane != lane:
            return ()
        expiry = min(until, n.until)
        if _live(n.observed, expiry, now):
            results.append(replace(n, until=expiry))
    return tuple(results)


@dataclass(frozen=True, slots=True, repr=False)
class Visit:
    scope: str
    app: str
    category: str
    stamp: float


@dataclass(frozen=True, slots=True, repr=False)
class Connection:
    scope: str
    app: str
    key: str
    revision: str
    stamp: float


@dataclass(frozen=True, slots=True, repr=False)
class Situation:
    source: Snapshot
    changes: tuple
    compared: float | None
    priority: str | None
    reason: str
    visit: Visit | None
    linked: str | None


_NEW_SOURCE = "New record under this ID"
_UNPROVEN = "Source match unconfirmed"


def _differences(before, after):
    old = {r[0]: r[1:] for r in before.rows}
    previous, latest = dict(before.sources), dict(after.sources)
    events = []
    for key, status, owner, due, revision in after.rows:
        if key not in old:
            events.append((key, "Appeared in this reading"))
            continue
        state, prior, day, version = old[key]
        if key in previous or key in latest:
            past, present = previous.get(key), latest.get(key)
            if past is None or present is None:
                if (status, owner, due, revision) != old[key]:
                    events.append((key, _UNPROVEN))
                continue
            if past != present:
                events.append((key, _NEW_SOURCE))
                continue
        if status != state:
            events.append((key, "Status changed from " + state + " to " + status))
        elif day != due:
            events.append((key, "Recorded date changed" if due else "Recorded date removed"))
        elif owner != prior:
            events.append((key, "Coverage changed" if owner else "Coverage no longer confirmed"))
        elif version != revision:
            events.append((key, "Source revision changed"))
    # Disappeared rows are not successes, and retired IDs do not survive a refresh.
    return tuple(events)


class Awareness:
    """Owned by the controller thread. Keep one latest reading and one app link."""

    def __init__(self, clock=time.monotonic, wall=time.time):
        self.clock = clock
        self.wall = wall
        self.clear()

    def clear(self):
        self.latest = None
        self.changes = ()
        self.compared = None
        self.changed_at = 0.0
        self.priority = None
        self.alert = None
        self.forget_app()

    def forget_app(self):
        self.visit = None
        self.connection = None

    def _expire(self):
        now = self.clock()
        if self.latest and (
            not 0 <= self.wall() - self.latest.observed < 120
            or date.fromtimestamp(self.latest.observed) != date.fromtimestamp(self.wall())
        ):
            self.clear()
        if self.visit and not 0 <= now - self.visit.stamp < 60:
            self.visit = None
        if self.connection and not 0 <= now - self.connection.stamp < 1800:
            self.connection = None
        if self.changes and not 0 <= now - self.changed_at < 1800:
            self.changes = ()
            self.alert = None
            self.compared = None

    def accept(self, snapshot, priority):
        self._expire()
        if not _valid(snapshot):
            self.clear()
            return
        if self.latest and self.latest.scope != snapshot.scope:
            self.clear()
        if self.latest and snapshot.observed < self.latest.observed:
            self.clear()
            return
        if self.latest:
            if self.latest.version != snapshot.version:
                self.changes = _differences(self.latest, snapshot)
                self.compared = self.latest.observed
                self.changed_at = self.clock()
            elif not self.changes:
                self.compared = self.latest.observed
        # Choose a newly blocked item immediately, even when Home is closed.
        changed = dict(self.changes)
        blocked = [
            (due or "9999-99-99", key)
            for key, status, _, due, _ in snapshot.rows
            if status == "blocked"
            and key in changed
            and (changed[key].endswith(" to blocked") or changed[key] in ("Appeared in this reading", _NEW_SOURCE))
        ]
        self.alert = min(blocked)[1] if blocked else None
        self.latest = snapshot
        self.priority = priority
        link = self.connection
        if link and not any(
            k == link.key and rev == link.revision and state != "done" for k, state, _, _, rev in snapshot.rows
        ):
            self.connection = None
        self._expire()

    def sample(self, scope, sample, app, *, own=False):
        """Only an already sustained, non-private category qualifies. No screen contents."""
        self._expire()
        if not self.latest or self.latest.scope != scope:
            self.forget_app()
            return
        if own:
            return
        self.visit = None
        if sample and sample.permits() and app:
            self.visit = Visit(scope, app, sample.category, sample.observed)
        elif not sample or not sample.available:
            # A known app switch can be observed again. A lock, disconnection or
            # unknown surface must not be used to infer continuity.
            if not sample or sample.reason not in ("Unrecognized or private app", "Foreground changed"):
                self.forget_app()

    def permit(self, attention, enabled):
        self._expire()
        if not enabled:
            self.forget_app()
            return
        if not (self.visit or self.connection):
            return
        cfg = attention.patterns.config()
        valid = {a.key for a in attention.items if a.eligible and cfg["apps"].get(a.key) != "ignore"}
        if cfg["mode"] == "off" or any(x and x.app not in valid for x in (self.visit, self.connection)):
            self.forget_app()

    def link(self, view, key, visit):
        current = self.read(view)
        if (
            not current
            or not visit
            or visit != current.visit
            or visit.scope != view["scope"]
            or key not in view["items"]
            or view["items"][key] not in view["open"]
        ):
            raise ValueError("App or selection changed. Open Now again.")
        self.connection = Connection(view["scope"], visit.app, key, view["items"][key]["revision"], self.clock())

    def ready(self):
        self._expire()
        return self.latest is not None

    def notices(self):
        """Current triage order, with no sampling, model or disk access."""
        self._expire()
        return _notices(self.latest, self.wall())

    def read(self, view):
        if (
            not self.ready()
            or view["state"] != "current"
            or self.latest.scope != view["scope"]
            or self.latest.version != view["key"]
        ):
            return None
        value = self.current()
        if value and value.priority:
            row = view["items"].get(value.priority)
            if not row or row not in view["open"]:
                return None
        return value

    def current(self):
        if not self.ready():
            return None
        linked = None
        if self.visit and self.connection and self.visit.app == self.connection.app:
            linked = self.connection.key
        first = next(
            ((k, kind) for k, kind, until in self.latest.signals if self.latest.observed <= self.wall() < until), None
        )
        if first:
            key, kind = first
            reason = (
                "A recent board request is waiting for input. Check the source before deciding."
                if kind == "input"
                else "A date you cover has arrived. Check the latest evidence."
            )
        elif self.alert:
            key = self.alert
            reason = (
                "A new item appeared with a blocked status."
                if dict(self.changes)[key] in ("Appeared in this reading", _NEW_SOURCE)
                else "This item became blocked since the previous reading."
            )
        elif linked:
            key = linked
            reason = "You connected this work to the app you recently used."
        else:
            key = self.priority
            reason = "First priority from the last verified work review."
        return Situation(self.latest, self.changes, self.compared, key, reason, self.visit, linked)
