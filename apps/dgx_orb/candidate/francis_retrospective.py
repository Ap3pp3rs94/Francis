"""Ephemeral record of the last 30 complete DGX days in one current workspace.

This is independent of forecast membership and has no write or approval path.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
import sqlite3

import francis_recap as recap

_check = recap._check


@dataclass(frozen=True, slots=True, repr=False)
class Review:
    scope: str
    version: str
    history: str
    captured: float
    start: date
    until: date
    events: tuple
    partial_keys: frozenset
    identity_uncertain: frozenset
    local_keys: frozenset
    later_keys: frozenset
    created: frozenset
    completed: frozenset
    blocked: frozenset
    blocked_now: frozenset
    recovered: frozenset
    repeated: frozenset
    brief: recap.Brief

    def validate(self, model, view, brief):
        # An earlier event may have changed without altering the latest one.
        _check(self == build(model, view, brief))
        return True

    def decision(self, model, view, event):
        _check(type(event) is recap.Event and event.kind == "decision" and event in self.events)
        self.validate(model, view, self.brief)
        return self.brief.decision(model, view, event)


def build(model, view, brief):
    try:
        _check(type(brief) is recap.Brief)
        brief.validate(model, view)
        until = date.fromtimestamp(brief.captured)
        start = until - timedelta(days=30)
        local = frozenset(k for k, item in view["items"].items() if item["local"])
        board = frozenset(view["items"]) - local
        current = frozenset(k for k, row in view["items"].items() if row["status"] == "blocked")
        events = []
        partial, uncertain, later = set(), set(), set()

        def inside(event):
            _check(type(event.stamp) in (int, float) and 0 < event.stamp <= brief.captured)
            day = date.fromtimestamp(event.stamp)
            if day >= until:
                later.add(event.key)
            return start <= day < until

        if board:
            marks, gaps = recap._board(model, view)
            births = {e.key: e.stamp for e in marks if e.kind == "created"}
            uncertain.update(k for k in board if k not in births or not view["items"][k].get("source_key"))
            seen, revisions, raw, bad, after = recap.horizon.window_events(
                model.home, view["scope"], board, start, until
            )
            _check(seen >= brief.captured and revisions == {k: view["items"][k]["revision"] for k in board})
            _check(bad <= board and after <= board and gaps <= board)
            partial.update(gaps | uncertain | bad)
            later.update(after - uncertain)
            done = {(e.key, e.stamp) for e in marks if e.kind == "done"}
            for key, kind, stamp in raw:
                _check(key in board and kind in recap.evidence._EVENTS and type(stamp) is int)
                if key in uncertain:
                    continue
                event = recap.Event(key, stamp, kind, *recap.evidence._EVENTS[kind])
                _check(stamp >= births[key] and inside(event))
                # Coalesce only one exact board-status/event pair. Separate
                # same-second events still appear, without inferring an order.
                if kind == "completed" and (key, stamp) in done:
                    done.remove((key, stamp))
                else:
                    events.append(event)
            for e in marks:
                _check(e.key in board)
                if e.key not in uncertain and e.kind not in recap.evidence._EVENTS and inside(e):
                    events.append(e)

        rows, history = recap._history(model, view)
        _check(history == brief.history)
        for row in rows:
            key = row["case_id"]
            if (
                key not in view["items"]
                or key in uncertain
                or not row["choice"]
                or row["superseded"]
                or not recap.belongs(view, row)
            ):
                continue
            if not 0 < row["decided_at"] <= brief.captured:
                partial.add(key)
                continue
            event = recap.Event(
                key,
                row["decided_at"],
                "decision",
                "Decision recorded",
                "Your saved choice. No task completion is implied.",
                recap._reference(row),
            )
            if inside(event):
                events.append(event)
        events.sort(key=lambda e: (-e.stamp, e.key, e.kind))
        blocks, progress = defaultdict(set), {}
        created, completed = set(), set()
        for e in events:
            if e.kind == "created":
                created.add(e.key)
            if e.kind in ("done", "completed"):
                completed.add(e.key)
            if e.kind in ("unblocked", "done", "completed"):
                progress.setdefault(e.key, e.stamp)
            if e.kind == "blocked":
                blocks[e.key].add(e.stamp)
        recovered = frozenset(k for k, times in blocks.items() if progress.get(k, 0) > min(times))
        repeated = frozenset(k for k, times in blocks.items() if len(times) > 1)
        brief.validate(model, view)
        return Review(
            view["scope"],
            view["key"],
            history,
            brief.captured,
            start,
            until,
            tuple(events),
            frozenset(partial),
            frozenset(uncertain),
            local,
            frozenset(later),
            frozenset(created),
            frozenset(completed),
            frozenset(blocks),
            current,
            recovered,
            repeated,
            brief,
        )
    except (
        ValueError,
        TypeError,
        OSError,
        RuntimeError,
        KeyError,
        AttributeError,
        IndexError,
        OverflowError,
        sqlite3.Error,
    ):
        raise ValueError(recap.STALE) from None


def narrate(review):
    """Fixed, aggregate-only speech. Never speak a title or any choice text."""
    _check(type(review) is Review)
    n = len(review.blocked_now)
    current = f"{n} {'item is' if n == 1 else 'items are'} blocked now."
    if not review.events:
        return f"I found no verified milestones in the last 30 full days. That doesn't rule out activity. {current}"
    new = len(review.created)
    return (
        f"In the last 30 full days I found {new} new {'task' if new == 1 else 'tasks'}. "
        f"I found completion marks on {len(review.completed)} and blocks on {len(review.blocked)}. "
        f"Repeated blocks appeared on {len(review.repeated)}. {current} "
        + ("Some records have gaps." if review.partial_keys else "Delivery is unverified.")
    )


def reader(model, view, review, binding):
    """Use the existing one-click playback path with a fresh historical read."""
    import francis_briefing as voice

    class Reading(voice.Delivery):
        def reading(self):
            self.guard()
            try:
                review.validate(model, view, review.brief)
                self.guard()
                return narrate(review)
            except (ValueError, KeyError, RuntimeError, OSError):
                raise voice.Refused(voice.STALE) from None

    return Reading(model, dict(view, read_at=review.captured), voice.Choice("history"), binding)
