"""Selected, dated Hermes milestones. No bodies, payloads, filenames or authors."""

from pathlib import Path
import re
import sqlite3

from francis_horizon import _ID, _check, _snapshot, _revisions

_EVENTS = {
    "assigned": ("Assignment changed", "Coverage is unconfirmed."),
    "attached": ("Attachment added", "Contents were not opened."),
    "blocked": ("Marked blocked", "Recorded by the board."),
    "cancelled": ("Cancelled", "Recorded by the board."),
    "completed": ("Marked complete", "Recorded by the board."),
    "crashed": ("Run crashed", "Recorded by the board."),
    "dependency_wait": ("Waiting on a prerequisite", "Recorded by the board."),
    "failed": ("Run failed", "Recorded by the board."),
    "promoted": ("Task promoted", "Recorded by the board."),
    "timed_out": ("Run timed out", "Recorded by the board."),
    "unblocked": ("Block removed", "Recorded by the board."),
}
_OUTCOMES = {
    "completed": "Completed",
    "blocked": "Blocked",
    "crashed": "Crashed",
    "timed_out": "Timed out",
    "failed": "Failed",
    "cancelled": "Cancelled",
}


def _prerequisites(cards, key, gaps):
    """Return immediate parents. Also check the entire chain for missing evidence."""
    active, seen = set(), set()

    def visit(item):
        if item in active:
            gaps.add("Circular prerequisite.")
        elif item not in cards:
            gaps.add("Missing prerequisite.")
        elif item not in seen:
            active.add(item)
            if item != key and cards[item][1] == "unknown":
                gaps.add("Unverified prerequisite.")
            for parent in cards[item][3]:
                visit(parent)
            active.remove(item)
            seen.add(item)

    visit(key)
    return [dict(id=k, status=cards[k][1] if k in cards else "missing") for k in cards[key][3]]


def _history(card, now, gaps):
    row, state, _, _, milestones = card
    created, completed = row[3:5]
    run, status, outcome, ended, _, comment, started, commented = row[9:]
    rows = []

    def valid(stamp):
        return type(stamp) is int and 0 < stamp <= now

    def add(stamp, kind, label, detail):
        if not valid(stamp) or (valid(created) and stamp < created):
            gaps.add("Missing or inconsistent dates omitted.")
            return
        rows.append(dict(stamp=stamp, kind=kind, label=label, detail=detail))

    add(created, "created", "Task created", "Recorded by Hermes.")
    if state == "unknown":
        gaps.add("Current task status unverified.")
    if milestones is None:
        gaps.add("Event dates unavailable.")
    for kind, _, stamp in milestones or ():
        if (stamp == ended and kind == outcome) or (kind == "completed" and stamp == completed and state == "done"):
            continue  # A matching board event and run result are one milestone.
        add(stamp, kind, *_EVENTS[kind])
    if run is not None:
        add(started, "run_start", "Latest run started", "Recorded by Hermes.")
        if ended is None and status == "running" and outcome is None:
            if state != "running":
                gaps.add("Run activity unconfirmed.")
        elif valid(started) and valid(ended) and ended < started:
            gaps.add("Run ended before its start. End date omitted.")
        else:
            result = _OUTCOMES.get(outcome)
            if not result:
                gaps.add("Run outcome unknown.")
            elif status != outcome and (status, outcome) != ("done", "completed"):
                gaps.add("Run status and outcome differ.")
            if outcome == "blocked" and state == "blocked" and row[2] == "needs_input":
                result = "Blocked. Input requested"
            add(ended, "run_end", "Latest run ended", (result or "Outcome unknown") + ".")
    if state == "done":
        add(completed, "done", "Task marked done", "Board status only.")
    if comment is not None:
        add(commented, "comment", "Latest comment", "Message contents were not read.")
    return sorted(rows, key=lambda item: item["stamp"])


def _reading(home, case):
    """Share the same scoped identity and revision check with transient advice."""
    _check(isinstance(case, dict) and case.get("local", False) is False)
    board, key, revision = case["board"], case["id"], case["revision"]
    _check(_ID.fullmatch(key) and re.fullmatch("[0-9a-f]{64}", revision))
    now, token, cards, partial = _snapshot(home, board)
    current = dict(_revisions(token, board, cards)).get(key)
    return now, cards, partial, current


def discussion_dates(home: Path, case: dict) -> tuple:
    """Return only checked event names and dates from the selected blocked card."""
    now, cards, partial, current = _reading(home, case)
    _check(not partial and current == case["revision"])
    card = cards[case["id"]]
    _check(card[1] == case["status"] == "blocked")
    if case["id"] in getattr(cards, "uncertain", ()) or case["id"] in getattr(cards, "repeats", ()):
        return ()
    raw = card[0]
    if type(raw[3]) is not int or not 0 < raw[3] <= now:
        return ()
    # A task milestone and a matching run result share one date. _history
    # keeps the run entry in this case. Recover its code without parsing prose.
    result = []
    gaps = set()
    history = _history(card, now, gaps)
    if gaps:
        # A missing or contradictory mark can reverse the apparent sequence.
        # Focus still exposes individually supported events and the gap notice.
        return ()
    for event in history:
        kind = event["kind"]
        if kind == "run_end":
            kind = "blocked_run" if raw[11] == "blocked" else raw[11]
        result.append((kind, event["stamp"]))
    return tuple(result)


def trace(home: Path, case: dict) -> dict:
    """Read the selected revision again. Never splice new facts into an old view."""
    try:
        now, cards, partial, current = _reading(home, case)
        board, key, revision = case["board"], case["id"], case["revision"]
        if current != revision:
            return dict(
                state="changed",
                rows=[],
                prerequisites=[],
                observed=now,
                note="Task or source changed. Refresh before reviewing evidence.",
            )
        gaps = set()
        if partial:
            gaps.add("Partial board.")
        parents = _prerequisites(cards, key, gaps)
        rows = _history(cards[key], now, gaps)
        notes = sorted(gaps)
        if cards[key][0][9] is None:
            notes.append("No run recorded.")
        if not parents:
            notes.append("No prerequisites recorded.")
        notes.append("Selected milestones only. Due date and coverage unknown.")
        return dict(
            state="limited" if gaps else "current",
            rows=rows,
            note=" ".join(notes),
            board=board,
            id=key,
            revision=current,
            observed=now,
            prerequisites=parents,
        )
    except (KeyError, ValueError, TypeError, RuntimeError, OSError, sqlite3.Error):
        return dict(
            state="unavailable",
            rows=[],
            prerequisites=[],
            note="Dated evidence unavailable. Check the selected source.",
        )
