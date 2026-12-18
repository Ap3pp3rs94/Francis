"""One local, user-requested review. No model conversation or action queue."""

from datetime import datetime
import sqlite3
import francis_evidence as evidence
from francis_discussion import STALE, Ticket
from francis_hive_review import review as independent, PROBLEM
from francis_horizon import forecast

PAUSED = "Local review stopped. Your draft is still here."
FAILED = "I couldn’t verify this reading. Refresh in Focus and choose Discuss again."
QUESTION = "A question is waiting. Clear this draft before answering it."
_REVIEW = {
    "waiting": "The review would wait on an open prerequisite.",
    "unknown": "Coverage or a prerequisite is still unverified.",
    "away": "The review would need you if it falls during your absence.",
    "later": "It’s due outside the 30-day window. Preparation time is unknown.",
    "covered": "A delegate is listed. Availability and completion are unconfirmed.",
}


def _projection(ticket, view, result, day):
    """Keep the board state distinct from the verified absence forecast."""
    if ticket.state == "blocked":
        if result["baseline"] != "blocked":
            raise ValueError(STALE)
        return "Still blocked.", "It stays blocked in this scenario."
    if ticket.state != "review":
        raise ValueError(STALE)
    # A waiting verdict alone cannot tell whether a prerequisite is blocked.
    # Recover the decisive path from this same reading, never from worker prose.
    rows = forecast(view["cases"], days=30, absent=True, today=day)
    row = next(r for r in rows if r["id"] == ticket.key)
    state = row["state"]
    if result["baseline"] != state or state not in _REVIEW:
        raise ValueError(STALE)
    if state == "waiting" and view["items"][row["path"][-1]]["status"] == "blocked":
        return "Still in review.", "A prerequisite is blocked, so this review would have to wait."
    return "Still in review.", _REVIEW[state]


_INCIDENTS = {
    "crashed": "crash",
    "failed": "failure",
    "timed_out": "timeout",
    "blocked": "block",
    "blocked_run": "blocked run",
    "cancelled": "cancellation",
}


def _direction(dates, observed):
    """Point to one useful check. A later note cannot establish resolution."""
    if not dates:
        return None
    # Use the latest recorded change of state. A later retry, successful run
    # or lifted block prevents us from presenting an old error as current.
    if any(type(t) is not int or t <= 0 or t > observed.timestamp() for _, t in dates):
        raise ValueError(STALE)

    def day(t):
        stamp = datetime.fromtimestamp(t)
        return stamp.strftime("%b %-d" if stamp.year == observed.year else "%b %-d, %Y")

    comment = max((t for k, t in dates if k == "comment"), default=0)
    relevant = [(k, t) for k, t in dates if k in _INCIDENTS or k in ("completed", "unblocked", "run_start", "unknown")]
    stamp = max((t for _, t in relevant), default=0)
    kinds = {k for k, t in relevant if t == stamp}
    if stamp and stamp == comment:
        return "Compare the comment and task update recorded together on " + day(stamp) + ". Their order is unclear."
    if len(kinds) > 1:
        return "Check the events recorded together on " + day(stamp) + ". Their order is unclear."
    kind = next(iter(kinds), None)
    if kind in ("completed", "unblocked"):
        return "The " + day(stamp) + " update and the current block need reconciling. What is still open?"
    if kind == "blocked_run" and comment > stamp:
        # A crash and run start can share a second. Never infer order in a tie.
        # Do not join a failure across a completion, another block or a new day.
        started = max((t for k, t in relevant if k == "run_start"), default=0)
        changes = [(t, k) for k, t in relevant if t < stamp and k != "run_start"]
        if changes:
            when, earlier = max(changes)
            if (
                when <= started <= stamp
                and earlier in ("crashed", "failed", "timed_out")
                and day(when) == day(stamp)
                and len({k for t, k in changes if t == when}) == 1
            ):
                event = day(when) + " " + _INCIDENTS[earlier]
                detail = (
                    "A run after the " + event + " ended blocked."
                    if when < started
                    else "Hermes recorded a " + event + " and a blocked run that day."
                )
                return (
                    "Check the "
                    + day(comment)
                    + " comment first. "
                    + detail
                    + " Does it mention a successful retry or a pending decision? I checked dates only."
                )
    if kind in _INCIDENTS:
        what = day(stamp) + " " + _INCIDENTS[kind]
        if comment > stamp:
            question = (
                "Was there a successful retry after the " + what + "?"
                if kind in ("crashed", "failed", "timed_out")
                else "What still needs to happen after the " + what + "?"
            )
            return "Check the " + day(comment) + " comment first. " + question + " I checked dates only."
        return "Start with the " + what + ". Check what was tried afterward and what still needs attention."
    if comment and comment > stamp:
        return (
            "Check the "
            + day(comment)
            + " comment first. Does it name the decision or evidence still needed? I checked dates only."
        )
    return None


def review(ticket, model, cancel):
    """Use a new scoped reading and the same independent check as Review team."""
    try:
        if cancel.is_set():
            return False, PAUSED
        if type(ticket) is not Ticket or not ticket.validate(model):
            return False, STALE
        view = model.snapshot(ticket.scope)
        ticket._check_view(view)
        row = view["items"][ticket.key]
        result = independent(model, view, ticket.key, cancel)
        if cancel.is_set():
            return False, PAUSED
        if result["state"] not in ("agree", "uncertain"):
            return False, PROBLEM.get(result["state"], FAILED)
        if (
            result["scope"] != ticket.scope
            or result["view_key"] != view["key"]
            or result["selection"] != ticket.key
            or result["authority_claim"] is not False
            # The independent check performs its own fresh read after ours.
            or not view["read_at"] <= result["observed"] <= result["seen"]
            or not ticket.validate(model)
        ):
            return False, STALE
        # Only a dated interpretation and bounded counts reach the transient
        # reply. Never interpolate titles, notes, memory, IDs or worker prose.
        observed = datetime.fromtimestamp(result["observed"])
        if observed.date() != datetime.fromtimestamp(view["read_at"]).date():
            return False, STALE
        status, projection = _projection(ticket, view, result, observed.date())
        from francis_timing import notice

        linked = notice(view, ticket.key, observed.date())
        if linked:
            projection += " " + linked
        counts = sum(view["items"][p]["status"] != "done" for p in row["depends"])
        if counts:
            first = (
                "Check the one direct prerequisite without confirmed completion."
                if counts == 1
                else f"Check the {counts} direct prerequisites without confirmed completion."
            )
        elif ticket.state == "review":
            first = "Confirm who is reviewing it and what they still need."
        elif row["owner"] == "self":
            first = "You’re listed for coverage. Which result would let you clear this?"
        elif row["owner"]:
            first = "Check that the listed backup has accepted and can resolve the blocker."
        else:
            first = ""
        if ticket.state == "blocked":
            reader = getattr(evidence, "discussion_dates", None)
            dates = reader(model.home, row) if reader else ()
            direction = _direction(dates, observed)
            if not ticket.validate(model):
                return False, STALE
            if direction:
                # Keep the prerequisite first. Avoid two conflicting first steps.
                if counts:
                    direction = direction.replace(" comment first.", " comment.")
                parts = (first, direction) if counts else (direction, first)
                first = " ".join(part for part in parts if part)
            if not first:
                if row["depends"]:
                    first = "The listed prerequisites are marked done. What else is needed to lift the block?"
                else:
                    first = "I found no direct prerequisites. Is someone waiting for your decision, or is there a result to verify?"
        n = len(result["released"])
        impact = (
            f"Finishing this would clear the last recorded prerequisite for {n} "
            + ("other item." if n == 1 else "other items.")
            if n
            else "No queued or running item waits on this alone."
        )
        outlook = (
            "The independent check found missing evidence."
            if result["state"] == "uncertain"
            else "Both local checks agree."
        )
        if cancel.is_set():
            return False, PAUSED
        return True, (
            f"**Local review** · {observed:%d %b, %H:%M}\n{status} {first}\n\n"
            f"**If you took 30 days away** · {projection} {impact} {outlook}"
        )
    except (
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
        OSError,
        RuntimeError,
        OverflowError,
        StopIteration,
        sqlite3.Error,
    ):
        return False, STALE
