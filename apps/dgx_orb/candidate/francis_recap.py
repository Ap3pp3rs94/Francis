"""Short-lived, revision-bound account of recorded changes in one Francis workspace."""

from dataclasses import dataclass, replace
from datetime import date, timedelta
import re
import sqlite3
import time

import francis_baseline as baseline
import francis_decisions as _decisions

# A running pre-upgrade controller may load this panel on demand.
# Leave its history readable with no inferred links until a normal relaunch.
belongs = getattr(_decisions, "current", lambda view, row: False)
import francis_baseline_store as storage  # noqa: E402
import francis_evidence as evidence  # noqa: E402
import francis_horizon as horizon  # noqa: E402
from francis_workspace import BOARDS, covers_due, digest  # noqa: E402

STALE = "The source changed or expired. Close Catch up and refresh this workspace."
LIMIT = 120
WINDOWS = (1, 7, 30)


def _check(ok):
    if not ok:
        raise ValueError(STALE)


@dataclass(frozen=True, slots=True, repr=False)
class Event:
    key: str
    stamp: float
    kind: str
    label: str
    detail: str
    # Decision text and identifiers are never an event or an input to inference.
    reference: str = ""


@dataclass(frozen=True, slots=True, repr=False)
class Delta:
    key: str | None
    status: str
    before: str
    changed: bool | None
    forecast: str
    projected: str | None
    position: int
    direct: object | None = None


def _compare(view, record, today):
    if record is None:
        return "absent", None, ()
    data, _ = record
    if data is None:
        return "unreadable", None, ()
    try:
        start = date.fromisoformat(data["start"])
        if start > today or data.get("captured_at", 0) > view.get("read_at", 0):
            return "future", start, ()
        check = getattr(baseline, "checked_comparison", None)
        if not callable(check):
            return "unreadable", None, ()
        result = check(view, data, today)
        rows = []
        for i, (now, old) in enumerate(zip(result, data["rows"], strict=True), 1):
            rows.append(
                Delta(
                    now["key"],
                    now["status"],
                    old["status"],
                    now["changed"],
                    old["forecast"],
                    (now["plan"] or {}).get("forecast"),
                    i,
                    now.get("direct"),
                )
            )
        return "current", start, tuple(rows)
    except (KeyError, TypeError, ValueError, OverflowError):
        return "unreadable", None, ()


def _baseline(model, view):
    try:
        value = storage.read(model, view["scope"], view["name"])
        return value, value[1] if value is not None else "absent"
    except (ValueError, OSError, KeyError, RuntimeError):
        return (None, ""), "unavailable"


def _history(model, view):
    rows = model.memory.history(view["scope"])
    _check(all(r["scope"] == view["scope"] for r in rows))
    # In-memory only. Bind edits and dates, even with an unchanged version.
    return rows, digest([str(model.home), str(model.root), rows])


def _fresh(model, view):
    _check(view["state"] == "current" and view["live"] == (view["scope"] in BOARDS))
    v = model.fresh(view)
    _check(
        v["scope"] == view["scope"]
        and v["state"] == "current"
        and v["name"] == view["name"]
        and v["key"] == view["key"]
        and v["live"] == view["live"]
        and v.get("coverage", {}) == view.get("coverage", {})
    )

    # Reconstruct from the authority and compare every field that can affect a
    # title, action, category or dependency. A matching key alone isn't enough.
    def identity(row):
        return {k: t for k, t in row.items() if k != "observed"}

    _check(
        {k: identity(r) for k, r in v["items"].items()} == {k: identity(r) for k, r in view["items"].items()}
        and view["items"] == {r["id"]: r for r in view["cases"]}
        and len(view["items"]) == len(view["cases"]) <= horizon.MAX_CASES
        and [identity(r) for r in view["open"]] == [identity(r) for r in v["open"]]
    )
    return v


def _board(model, view):
    """One batch of dated milestones. Always recheck the workspace before publishing."""
    if not view["live"]:
        return (), set()
    scope = view["scope"]
    now, token, cards, partial = horizon._snapshot(model.home, scope)
    _check(
        not partial
        and dict(horizon._revisions(token, scope, cards))
        == {r["id"]: r["revision"] for r in view["cases"] if not r["local"]}
    )
    rows = []
    limited = set()
    for key, card in cards.items():
        gaps = set()
        _check(all(k in cards for k in card[3]))
        evidence._prerequisites(cards, key, gaps)
        rows.extend(Event(key, **row) for row in evidence._history(card, now, gaps))
        if gaps:
            limited.add(key)
    return tuple(rows), limited


def _reference(row):
    return digest([row["scope"], row["case_id"], row["id"], row["version"]])


@dataclass(frozen=True, slots=True, repr=False)
class Brief:
    scope: str
    version: str
    captured: float
    deadline: float
    events: tuple
    limited: int
    baseline: str
    start: date | None
    since: tuple
    saved: str
    history: str
    outside: tuple
    undated: int
    partial_keys: frozenset

    def recent(self, days):
        _check(type(days) is int and days in WINDOWS)
        after = self.captured - days * 86400
        return tuple(r for r in self.events if after <= r.stamp <= self.captured)

    def validate(self, model, view):
        self._reading(model, view)
        return True

    def _reading(self, model, view):
        # Return directly to the caller. Never cache decision text on the brief.
        try:
            _check(self.scope == view["scope"] and self.version == view["key"])
            v = _fresh(model, view)
            record, token = _baseline(model, v)
            _check(self.saved == token)
            rows, signature = _history(model, v)
            _check(self.history == signature)
            _check(
                0 <= time.time() - self.captured < LIMIT
                and 0 < self.deadline - time.monotonic() <= LIMIT
                and date.fromtimestamp(self.captured) == date.today()
            )
            return record, rows
        except (
            ValueError,
            OSError,
            KeyError,
            TypeError,
            RuntimeError,
            OverflowError,
            AttributeError,
            IndexError,
            sqlite3.Error,
        ):
            raise ValueError(STALE) from None

    def decision(self, model, view, event):
        self.validate(model, view)
        _check(event in self.events and event.kind == "decision")
        rows, token = _history(model, view)
        _check(self.history == token)
        for row in rows:
            if row["case_id"] == event.key and event.reference == _reference(row):
                _check(row["choice"] and row["decided_at"] == event.stamp)
                return row
        raise ValueError(STALE)


def build(model, view):
    started = time.monotonic()
    try:
        _check(
            view["state"] == "current"
            and view["scope"] in model.scopes()
            and view["live"] == (view["scope"] in BOARDS)
            and 0 < view["read_at"] <= time.time()
            and date.fromtimestamp(view["read_at"]) == date.today()
        )
        milestones, gaps = _board(model, view)
        history, signature = _history(model, view)
        baseline_record, token = _baseline(model, view)
        captured = time.time()
        day = date.fromtimestamp(captured)
        state, start, delta = _compare(view, baseline_record, day)
        matches = {d.key for d in delta if d.key is not None}
        outside = tuple(r["id"] for r in view["open"] if r["id"] not in matches) if state == "current" else ()
        rows = list(milestones)
        for r in history:
            if not r["choice"] or r["superseded"] or not belongs(view, r):
                continue
            if not 0 < r["decided_at"] <= captured:
                gaps.add(r["case_id"])
                continue
            rows.append(
                Event(
                    r["case_id"],
                    r["decided_at"],
                    "decision",
                    "Decision recorded",
                    "Your saved choice. No task completion is implied.",
                    _reference(r),
                )
            )
        rows.sort(key=lambda e: (-e.stamp, e.key, e.kind))
        report = Brief(
            view["scope"],
            view["key"],
            captured,
            started + LIMIT,
            tuple(rows),
            len(gaps),
            state,
            start,
            delta,
            token,
            signature,
            outside,
            sum(1 for r in view["cases"] if r["local"]),
            frozenset(gaps),
        )
        report.validate(model, view)
        return report
    except (
        KeyError,
        ValueError,
        OSError,
        TypeError,
        RuntimeError,
        OverflowError,
        AttributeError,
        IndexError,
        sqlite3.Error,
    ):
        raise ValueError(STALE) from None


def consequences(view, key):
    """Current structural impact, never evidence that a milestone caused a change."""
    _check(view["state"] == "current" and key in view["items"])
    children = {}
    releases = []
    for row in view["open"]:
        for k in row["depends"]:
            children.setdefault(k, []).append(row["id"])
        if (
            row["id"] != key
            and row["status"] in ("queued", "running")
            and [k for k in row["depends"] if view["items"][k]["status"] != "done"] == [key]
        ):
            releases.append(row["id"])
    seen = {key}
    todo = [key]
    while todo:
        for k in children.get(todo.pop(), ()):
            if k not in seen:
                seen.add(k)
                todo.append(k)
    return len(seen) - 1, tuple(releases)


def verify_event(model, view, key, event):
    """Re-derive the permitted milestone on each inference check."""
    _check(
        type(event) is Event
        and key == event.key
        and view["state"] == "current"
        and view["live"]
        and view["scope"] in BOARDS
        and not event.reference
        and event.kind != "decision"
        and type(event.stamp) is int
        and 0 <= time.time() - event.stamp <= 30 * 86400
    )
    item = view["items"][key]
    _check(item in view["open"] and item["board"] == view["scope"] and item["id"] == key)
    hit = evidence.trace(model.home, item)
    _check(
        hit["state"] == "current"
        and hit["board"] == view["scope"]
        and hit["id"] == key
        and hit["revision"] == item["revision"]
        and any(event == Event(key, **r) for r in hit["rows"])
    )
    count, first = consequences(view, key)
    return count, len(first)


def describe(event, impact, status):
    return dict(
        date=date.fromtimestamp(event.stamp).isoformat(),
        label=event.label,
        detail=event.detail,
        relevance=relevance(event, status, time.time()),
        open_downstream=impact[0],
        sole_pending_prerequisite_for=impact[1],
    )


def relevance(event, status, now):
    """A status is a reading, never a guarantee about a past problem."""
    age = now - event.stamp
    if age < 0 or status == "unknown":
        return "unverified"
    if status == "done":
        return "closed"
    if event.kind == "blocked" and status != "blocked":
        return "no_longer_blocked"
    if event.kind == "unblocked" and status == "blocked":
        return "blocked_again"
    if age >= 7 * 86400:
        return "historical"
    if event.kind in ("failed", "crashed", "timed_out", "run_end", "completed", "cancelled", "decision"):
        return "past_outcome"
    return "recent"


CONTEXT = {
    "closed": "Marked done now. This is history.",
    "no_longer_blocked": "The board no longer lists this item as blocked.",
    "blocked_again": "The board lists this item as blocked again. The cause may differ.",
    "historical": "At least a week old. Verify again before treating any earlier problem as current.",
    "unverified": "Current conditions are unverified.",
    "past_outcome": "This earlier outcome does not establish what is happening now.",
    "recent": "Recent evidence. The present status comes from a separate reading.",
}


@dataclass(frozen=True, slots=True, repr=False)
class Need:
    key: str
    lane: str
    reason: str
    stamp: int | None
    dependent: int
    first: int
    until: float
    decision_ref: str = ""


def _request_answers(view, item, prior, stamp):
    """Resolve a single occurrence, including a late verified run/event pair."""
    aliases = item.get("request_aliases", ())
    _check(
        view["live"] is True
        and item["board"] == view["scope"] in BOARDS
        and type(aliases) is tuple
        and len(aliases) in (0, 2)
    )
    tokens = (item["request"], *aliases)
    _check(all(type(t) is str and re.fullmatch("[0-9a-f]{32}", t) for t in tokens) and len(set(tokens)) == len(tokens))
    # The caller has already checked scope, lifetime, supersession and time.
    return [r for r in prior if r.get("request") in tokens and r["decided_at"] >= stamp]


def triage(model, view, events, gaps, history, now):
    """Separate specific requests and personal deadlines from the wider work queue.

    No inference from titles or message contents. A block or review flag by itself
    does not establish a request for the operator. A later reply is ambiguous.
    """
    by_key = {}
    for event in events:
        if event.kind != "decision":
            by_key.setdefault(event.key, []).append(event)
    choices = {}
    gaps = set(gaps)
    for r in history:
        _check(r["scope"] == view["scope"])
        if not r["choice"] or r["superseded"] or not belongs(view, r):
            continue
        if type(r["decided_at"]) not in (int, float) or not 0 < r["decided_at"] <= now:
            gaps.add(r["case_id"])
            continue
        choices.setdefault(r["case_id"], []).append(r)
    current = date.fromtimestamp(now)
    _check(view["state"] == "current" and current == date.today())
    today = current.isoformat()
    rows = []
    for item in view["open"]:
        key = item["id"]
        dated = by_key.get(key, [])
        day = item["due"]
        due = day and day <= today
        status = item["status"]
        blocked = status == "blocked"
        activity = False
        stamp = max(
            (
                e.stamp
                for e in dated
                if e.kind == "blocked" or (e.kind == "run_end" and e.detail == "Blocked. Input requested.")
            ),
            default=None,
        )
        until = now + LIMIT

        def entry(lane, reason, decision=None, *, keep_reason=False):
            total, first = consequences(view, key)
            if decision and decision["outcome"] and not keep_reason:
                reason = "Outcome recorded locally. Check the board or plan for the current status."
            return Need(
                key,
                lane,
                reason,
                stamp if blocked else None,
                total,
                len(first),
                until,
                _reference(decision) if decision else "",
            )

        if key in gaps or item.get("coverage_state") == "stale" or status == "unknown":
            row = entry("verify", "Missing or uncertain evidence. Check the source first.")
        elif item["owner"] == "delegate":
            row = entry("watch", "A delegate is listed. Delivery is unconfirmed.")
        elif blocked and not item["local"]:
            if not item["reason"].endswith("Input requested."):
                row = entry("verify", "Listed as blocked. No direct request for input is recorded.")
            elif (
                not item.get("request")
                or type(stamp) is not int
                or stamp <= 0
                or type(item.get("requested_at")) is not int
                or stamp != item["requested_at"]
                or not 0 <= now - stamp < 7 * 86400
            ):
                row = entry("verify", "The board still lists a block. Check whether input is still needed.")
            elif any(
                e.stamp >= stamp
                and (
                    e.kind
                    in ("comment", "unblocked", "completed", "cancelled", "assigned", "failed", "crashed", "timed_out")
                    or (e.kind == "run_end" and e.detail != "Blocked. Input requested.")
                    or (e.kind == "run_start" and e.stamp > stamp)
                )
                for e in dated
            ):
                activity = True
                row = entry("verify", "Other activity may have changed the request. Check the latest evidence.")
            else:
                until = min(until, stamp + 7 * 86400)
                row = entry("input", "Input requested. Check what would clear this block.")
        elif any(view["items"][k]["status"] != "done" for k in item["depends"]):
            row = entry("verify" if due else "watch", "An open prerequisite comes first.")
        elif due and item["owner"] == "self":
            row = entry("due", "You cover this. The recorded date is " + ("today." if day == today else "past."))
        elif blocked or due or item.get("raw_status") == "review":
            row = entry("verify", "Confirm who needs to act and whether the work is still waiting.")
        else:
            row = entry("watch", "No current request or personal deadline needs a decision here.")
        # A choice is not execution or a response on the board. Do not ask
        # twice about the same evidence, but keep follow-through inspectable.
        prior = choices.get(key, ())
        if prior and (row.lane == "input" or activity):
            answers = _request_answers(view, item, prior, stamp)
            if answers:
                # The original question stays answered. A later due day can
                # require a separate check without triggering a new prompt.
                covered = [r for r in answers if covers_due(item, r, current)]
                candidates = covered or answers
                answer = candidates[0] if len(candidates) == 1 else None
                until = min(until, stamp + 7 * 86400)
                if activity:
                    reason = row.reason
                elif not answer:
                    reason = "Multiple choices may relate to this request. Check the source first."
                elif answer.get("request") != item["request"]:
                    reason = "A matching run and event may describe the same request. Check your earlier decision."
                elif not covered:
                    reason = "Decision recorded for this request."
                else:
                    reason = "Decision recorded for this request. Verify follow-through before asking again."
                if not covered:
                    reason += (
                        f" Your deadline is today ({day})." if day == today else f" Your deadline has passed ({day})."
                    )
                row = entry("verify", reason, answer, keep_reason=activity or not covered)
            elif not activity and any(not r.get("request") and r["decided_at"] >= stamp for r in prior):
                # Older choices have no occurrence ID. A broad revision change
                # alone cannot prove either a new request or an existing reply.
                row = entry("verify", "An earlier choice may relate to this request. Check the source first.")
        elif prior and row.lane == "due":
            eligible = [r for r in prior if covers_due(item, r, current)]
            if eligible:
                basis = model._review(view, key, history)["basis"]
                matching = next((r for r in eligible if r.get("basis") == basis), None)
                if matching:
                    row = entry(
                        "verify",
                        "Decision recorded for this deadline. Verify follow-through before asking again.",
                        matching,
                    )
        rows.append(row)
    return tuple(
        sorted(
            rows,
            key=lambda r: (
                ("input", "due", "verify", "watch").index(r.lane),
                view["items"][r.key]["due"] or "9999-99-99",
                -r.first,
                -r.dependent,
                -(r.stamp or 0),
                r.key,
            ),
        )
    )


def group_needs(view, rows):
    """Three exclusive attention groups plus a filter over all three."""
    items = view["items"]
    keys = {k for k, item in items.items() if item["status"] != "done"}
    _check(
        view["state"] == "current"
        and len(keys) == len(rows) <= horizon.MAX_CASES
        and {r.key for r in rows} == keys
        and all(r.lane in ("input", "due", "verify", "watch") for r in rows)
    )
    return {
        "you": tuple(r for r in rows if r.lane in ("input", "due")),
        "verify": tuple(r for r in rows if r.lane == "verify"),
        "watch": tuple(r for r in rows if r.lane == "watch"),
        "blocked": tuple(r for r in rows if items[r.key]["status"] == "blocked"),
    }


def needs(model, view, report):
    report.validate(model, view)
    records, token = _history(model, view)
    _check(token == report.history)
    rows = triage(model, view, report.events, report.partial_keys, records, time.time())
    report.validate(model, view)
    return rows


@dataclass(frozen=True, slots=True, repr=False)
class Review:
    """One displayed list. Never persist the selection or renew its lifetime."""

    report: Brief
    rows: tuple[Need, ...]
    lane: str
    key: str

    def current(self):
        now = time.time()
        return (
            0 <= now - self.report.captured < LIMIT
            and 0 < self.report.deadline - time.monotonic() <= LIMIT
            and date.fromtimestamp(self.report.captured) == date.today()
            and all(r.until > now for r in self.rows)
        )

    def position(self, view):
        _check((self.report.scope, self.report.version) == (view["scope"], view["key"]))
        members = group_needs(view, self.rows).get(self.lane, ())
        for i, r in enumerate(members):
            if r.key == self.key:
                return members, i
        raise ValueError(STALE)

    def step(self, view, direction):
        members, index = self.position(view)
        _check(type(direction) is int and direction in (-1, 1) and 0 <= index + direction < len(members))
        return replace(self, key=members[index + direction].key)

    def validate(self, model, view):
        # Decisions and dated events can change independently of task versions.
        # Rebuild at a deliberate navigation point, never on an animation timer.
        _check(self.current())
        members, index = self.position(view)
        fresh = build(model, view)
        _check(fresh == replace(self.report, captured=fresh.captured, deadline=fresh.deadline))
        _, history = fresh._reading(model, view)
        rows = triage(model, view, fresh.events, fresh.partial_keys, history, fresh.captured)
        _check(
            len(rows) == len(self.rows)
            and all(old == replace(new, until=old.until) for old, new in zip(self.rows, rows))
        )
        _check(self.current())
        return index, len(members)


def signals(model, view):
    """Only item IDs, action categories and expiry can reach the attention loop."""
    try:
        events, gaps = _board(model, view)
        history, signature = _history(model, view)
        now = time.time()
        _check(0 < view["read_at"] <= now and date.fromtimestamp(view["read_at"]) == date.fromtimestamp(now))
        rows = triage(model, view, events, gaps, history, now)
        _check(signature == _history(model, view)[1])
        _fresh(model, view)
        checked = time.time()
        _check(now <= checked and date.fromtimestamp(now) == date.fromtimestamp(checked))
        return tuple((r.key, r.lane, r.until) for r in rows if r.lane in ("input", "due") and r.until > checked)
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, OverflowError, sqlite3.Error, AttributeError):
        return ()


@dataclass(frozen=True, slots=True, repr=False)
class Window:
    """An ephemeral reading of the dates in one saved forecast, in local time."""

    scope: str
    version: str
    token: str
    history: str
    captured: float
    start: date
    until: date
    matches: frozenset
    events: tuple
    partial_keys: frozenset
    identity_uncertain: frozenset
    later_keys: frozenset
    captured_at: int | None = None

    def timing(self, event):
        """Keep context in the event list, separate from marks after the forecast."""
        if self.captured_at is None:
            return "unknown" if date.fromtimestamp(event.stamp) == self.start else "after"
        # Hermes is second-resolution. A fractional decision within that
        # same second cannot establish which event was observed first.
        if int(event.stamp) == self.captured_at:
            return "same"
        return "before" if event.stamp < self.captured_at else "after"

    @property
    def outcomes(self):
        return tuple(e for e in self.events if self.timing(e) == "after")

    def validate(self, model, view, brief):
        # Revisions cover the latest event per type. An older correction can
        # leave that revision intact, so check the actual dates as well.
        _check(self == window(model, view, brief))
        return True


def window(model, view, brief):
    """Join only the original cohort to records in its 30 local calendar days.

    Day one is inclusive in the evidence list. Only events strictly after
    the saved reading qualify for outcomes. A current 'done' state
    without a valid dated mark cannot itself become a completion event.
    """
    try:
        _check(type(brief) is Brief and brief.baseline == "current")
        brief.validate(model, view)
        rec, token = _baseline(model, view)
        state, start, changes = _compare(view, rec, date.fromtimestamp(brief.captured))
        _check(token == brief.saved and state == "current" and start == brief.start and changes == brief.since)
        captured_at = rec[0].get("captured_at")
        _check(captured_at is None or captured_at <= brief.captured)
        until = start + timedelta(days=30)
        matches = frozenset(d.key for d in changes if d.key is not None)
        _check(brief.outside == tuple(r["id"] for r in view["open"] if r["id"] not in matches))
        local = frozenset(k for k in matches if view["items"][k]["local"])
        board = matches - local
        partial = set(local)
        later = set()
        uncertain = set()
        dated = []

        def within(event):
            _check(type(event.stamp) in (int, float) and 0 < event.stamp <= brief.captured)
            when = date.fromtimestamp(event.stamp)
            if when >= until:
                later.add(event.key)
            return start <= when < until

        if board:
            # Do not rely on caller-provided event strings or categories.
            milestones, gaps = _board(model, view)
            partial.update(board & gaps)
            created = {r.key: r.stamp for r in milestones if r.kind == "created"}
            uncertain = {k for k in board if k not in created or date.fromtimestamp(created[k]) > start}
            if captured_at is not None:
                uncertain.update(k for k in board if k in created and created[k] > captured_at)
            partial.update(uncertain)
            seen, revisions, raw, bad, after = horizon.window_events(model.home, view["scope"], board, start, until)
            _check(
                seen >= brief.captured
                and revisions == {r["id"]: r["revision"] for r in view["cases"] if not r["local"]}
            )
            _check(bad <= board and after <= board)
            later.update(after - uncertain)
            partial.update(bad)
            # A source event and 'marked done' with the same timestamp are
            # one observation. Run endings remain distinct from task outcomes.
            done = {(m.key, m.stamp) for m in milestones if m.kind == "done"}
            for key, kind, stamp in raw:
                _check(key in board and kind in evidence._EVENTS and type(stamp) is int)
                if key in uncertain:
                    continue
                event = Event(key, stamp, kind, *evidence._EVENTS[kind])
                _check(stamp >= created[key] and within(event))
                if kind == "completed" and (key, stamp) in done:
                    done.remove((key, stamp))
                    continue
                dated.append(event)
            for m in milestones:
                if m.key not in board or m.key in uncertain or not within(m):
                    continue
                if m.kind not in evidence._EVENTS:
                    dated.append(m)

        history, signature = _history(model, view)
        _check(brief.history == signature)
        for r in history:
            key = r["case_id"]
            if key not in matches or key in uncertain or not r["choice"] or r["superseded"] or not belongs(view, r):
                continue
            if not 0 < r["decided_at"] <= brief.captured:
                partial.add(key)
                continue
            event = Event(
                key,
                r["decided_at"],
                "decision",
                "Decision recorded",
                "Your saved choice. No task completion is implied.",
                _reference(r),
            )
            if within(event):
                dated.append(event)
        dated.sort(key=lambda e: (-e.stamp, e.key, e.kind))
        brief.validate(model, view)
        return Window(
            view["scope"],
            view["key"],
            token,
            signature,
            brief.captured,
            start,
            until,
            matches,
            tuple(dated),
            frozenset(partial),
            frozenset(uncertain),
            frozenset(later),
            captured_at,
        )
    except (
        KeyError,
        ValueError,
        OSError,
        TypeError,
        RuntimeError,
        OverflowError,
        AttributeError,
        IndexError,
        sqlite3.Error,
    ):
        raise ValueError(STALE) from None


def question_event(model, view, key, *, report=None):
    """Select one verified blocker milestone for the operator's private preview.

    The task supplies context even when its history is too weak to choose a
    milestone. A stale workspace or review instead invalidates the handoff.
    """
    try:
        if report is not None:
            _check(type(report) is Brief)
            report.validate(model, view)
            fresh = build(model, view)
            _check(fresh == replace(report, captured=fresh.captured, deadline=fresh.deadline))
            if key in report.partial_keys:
                return None
        else:
            # A direct Reply request needs only the board and workspace.
            _check(0 <= time.time() - view["read_at"] < LIMIT and date.fromtimestamp(view["read_at"]) == date.today())
            _fresh(model, view)
        item = view["items"][key]
        if (
            not view["live"]
            or item["local"]
            or item["status"] != "blocked"
            or item["raw_status"] != "blocked"
            or not item.get("source_key")
        ):
            return None
        scope = view["scope"]
        _check(item["id"] == key and item["board"] == scope in BOARDS and item in view["open"])
        with horizon._source(model.home, scope) as (db, now, token, limit):
            version = db.execute("PRAGMA data_version").fetchone()
            cards, partial = horizon._rows(db, now)
            _check(
                not partial
                and dict(horizon._revisions(token, scope, cards))
                == {r["id"]: r["revision"] for r in view["cases"] if not r["local"]}
            )
            if key in cards.uncertain or key in cards.repeats:
                return None
            gaps = set()
            evidence._prerequisites(cards, key, gaps)
            marks = evidence._history(cards[key], now, gaps)
            if gaps or not marks:
                return None
            last = Event(key, **marks[-1])
            stamp = last.stamp
            if (
                last.kind
                not in (
                    "comment",
                    "run_start",
                    "run_end",
                    "blocked",
                    "unblocked",
                    "dependency_wait",
                    "assigned",
                    "crashed",
                    "timed_out",
                    "failed",
                    "cancelled",
                    "completed",
                )
                or not 0 <= now - stamp <= 30 * 86400
                or sum(m["stamp"] == stamp and m["kind"] != "created" for m in marks) != 1
            ):
                return None
            # The summary collapses repeated events of one kind and shows one
            # comment. Verify uniqueness at source before selecting on someone's
            # behalf. One run and its matching Hermes event are a single mark.
            if "created_at" not in {
                r[1] for r in db.execute("PRAGMA table_info(task_comments)")
            } or "started_at" not in {r[1] for r in db.execute("PRAGMA table_info(task_runs)")}:
                return None
            kinds = horizon._MILESTONES
            events = db.execute(
                "SELECT kind,created_at FROM task_events WHERE task_id=? AND created_at>=? "
                "AND kind IN (" + ",".join("?" for _ in kinds) + ") LIMIT 2",
                (key, stamp, *kinds),
            ).fetchall()
            comments = db.execute(
                "SELECT created_at FROM task_comments WHERE task_id=? AND created_at>=? LIMIT 2", (key, stamp)
            ).fetchall()
            runs = db.execute(
                "SELECT id FROM task_runs WHERE task_id=? AND (ended_at>=? OR started_at>=?) LIMIT 2",
                (key, stamp, stamp),
            ).fetchall()
            if comments != ([(stamp,)] if last.kind == "comment" else []):
                return None
            raw = cards[key][0]
            if runs != ([(raw[9],)] if last.kind in ("run_start", "run_end") else []):
                return None
            if last.kind == "run_end":
                if events and events != [(raw[11], stamp)]:
                    return None
            elif events != ([(last.kind, stamp)] if last.kind in kinds else []):
                return None
            db.rollback()
            _check(time.monotonic() <= limit and version == db.execute("PRAGMA data_version").fetchone())
        if report is not None:
            _check(last in report.events)
        verify_event(model, view, key, last)
        return last
    except (
        KeyError,
        ValueError,
        OSError,
        TypeError,
        RuntimeError,
        OverflowError,
        AttributeError,
        IndexError,
        sqlite3.Error,
    ):
        raise ValueError(STALE) from None
