"""A next question from one checked reading. No IO, permission or action."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Advice:
    code: str
    facts: str
    next_step: str
    limit: str


STATES = {
    "completed": "Marked complete",
    "blocked": "Blocked",
    "running": "Open run record",
    "crashed": "Crashed",
    "failed": "Failed",
    "timed_out": "Timed out",
    "reclaimed": "Reclaimed",
    "changes_requested": "Changes requested",
    "review_requested": "Review requested",
    "cancelled": "Cancelled",
    "unknown": "Outcome uncertain",
}
_BOARD = {
    "done": "marked done",
    "running": "running",
    "queued": "queued",
    "blocked": "blocked",
    "unknown": "unverified",
}
_UPDATES = {
    "blocked": "A block",
    "unblocked": "A block removal",
    "completed": "A completion",
    "cancelled": "A cancellation",
    "crashed": "A crash",
    "timed_out": "A timeout",
    "failed": "A failure",
    "dependency_wait": "A prerequisite hold",
}
_QUESTIONS = {
    "ATOM · Windows validation": "Which Windows build was checked, and where is its pass or failure report?",
    "ATOM · Integration scope": "Which connections are in scope, and what would count as a successful test?",
}


def _date(t):
    return datetime.fromtimestamp(t).astimezone().strftime("%b %-d, %Y at %H:%M:%S %Z")


def guidance(trail, index=0):
    """Only interpret records in the chosen scope. Never rank a tie by row ID."""
    if type(index) is not int or not 0 <= index < max(1, len(trail.rows)):
        raise ValueError("Choose a run from this reading.")
    if trail.state == "unsupported":
        return Advice(
            "unsupported",
            "Run links are unavailable.",
            "Check the source board.",
            "There is no verified connection to a run.",
        )
    if trail.state == "limited" or trail.ambiguous:
        return Advice(
            "uncertain",
            "Some dates or links are missing or inconsistent.",
            "Compare the task timeline with the original run before deciding.",
            "The order and outcome need verification.",
        )
    if not trail.rows:
        return Advice(
            "empty",
            "No run is dated within this reading.",
            "Check the task timeline for a manually recorded update.",
            "Missing records cannot establish whether work took place.",
        )
    row = trail.rows[index]
    mark = row.end or row.start
    latest = trail.rows[0].end or trail.rows[0].start
    fact = STATES[row.outcome] + "  ·  " + _date(mark) + "."
    if mark < latest:
        return Advice(
            "newer",
            fact + " Newer run recorded on " + _date(latest) + ".",
            "Open the newer run and compare its outcome before using this one.",
            "This earlier record cannot establish where the task stands.",
        )
    if sum((r.end or r.start) == mark for r in trail.rows) > 1:
        return Advice(
            "tie",
            fact + " Multiple runs share this second.",
            "Compare their events on the source board.",
            "The dates cannot establish the order of these runs.",
        )
    if row.end is None:
        return Advice(
            "open",
            fact,
            "Check the latest heartbeat and the active claim before retrying.",
            "The run has no recorded end. Current activity is unconfirmed.",
        )
    if row.link != "matched":
        return Advice(
            "unlinked",
            fact,
            "Look for an outcome linked to this exact run on the board.",
            "A matching time or launch alone cannot confirm the result.",
        )
    if trail.status:
        if trail.status == row.outcome == "blocked":
            fact += " Still blocked on the board."
        else:
            fact += " The board now shows " + _BOARD[trail.status] + "."
    codes = {kind for _, kind in row.signals}
    if "worker_lost" in codes:
        caution = "The worker was reported lost. Verify any output independently."
    elif "worker_result" in codes:
        caution = "A worker result was recorded. It can describe a failure. Delivery is unverified."
    else:
        caution = "No worker result is shown here. Delivery is unverified."
    latest_marks = [
        (t, k)
        for t, k in trail.updates
        if t >= mark and not (t == mark and (k == row.outcome or (k == "dependency_wait" and row.outcome == "blocked")))
    ]
    if latest_marks:
        when, kind = latest_marks[-1]
        if when == mark or sum(t == when for t, _ in latest_marks) > 1:
            return Advice(
                "tie",
                fact + " Task updates share a timestamp.",
                "Check the original events to establish their order.",
                caution,
            )
        return Advice(
            "changed",
            fact + " " + _UPDATES[kind] + " was recorded on " + _date(when) + ".",
            "Compare that update with this run. Does the original issue still apply?",
            caution,
        )
    if trail.status and (
        (row.outcome == "blocked" and trail.status != "blocked")
        or (row.outcome == "completed" and trail.status != "done")
        or (trail.status == "done" and row.outcome != "completed")
    ):
        return Advice(
            "changed",
            fact,
            "Check the task history for a later decision, reopening or correction.",
            "The current board status differs from the run outcome. " + caution,
        )
    if trail.comment == mark:
        return Advice(
            "tie",
            fact + " A comment shares this second.",
            "Compare the comment with the decision on the board.",
            "Their order is unclear. The comment text was not read.",
        )
    if row.outcome == "completed":
        return Advice(
            "delivery", fact, "Find the delivered work and check it against the acceptance criteria.", caution
        )
    question = _QUESTIONS.get(
        trail.topic, "Check the original request. Which decision or test result would clear the block?"
    )
    if row.outcome != "blocked":
        question = (
            "What change did the reviewer request?"
            if row.outcome in ("review_requested", "changes_requested")
            else "Is there a later, successful attempt for this same task?"
        )
    if trail.comment and trail.comment > mark:
        location = (
            "Return to Evidence to check the comment if available. "
            if trail.status
            else "Check the dated comment on the board. "
        )
        return Advice(
            "comment",
            fact + " A comment followed on " + _date(trail.comment) + ".",
            location + question,
            "Only the comment date was checked. " + caution,
        )
    if row.outcome == "blocked":
        return Advice("blocked", fact, question, caution)
    return Advice("check", fact, question, caution)
