"""Register a repeatable forecast and score it only against a separate observation."""

from datetime import date, datetime, timezone
from fractions import Fraction
from pathlib import Path
import re
import sqlite3

import francis_inquiry as inquiry
import francis_ventures as ventures

_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError, sqlite3.Error)
_UNVERIFIED = ("inconclusive", "I can’t verify the original sample and a separate follow-up.")
_WAIT = ("pending", "I need a new ATOM group that started after my prediction.")


def _weakest(counts):
    rates = [(Fraction(b, a), i) for i, (a, b) in enumerate(zip(counts, counts[1:])) if a]
    if not rates:
        return None
    low, index = min(rates)
    if counts[index] < 10 or low == 1 or sum(rate == low for rate, _ in rates) != 1:
        return None
    return index


def _step(index):
    return f"{inquiry._PHASES[index]} to {inquiry._PHASES[index + 1]}"


def _draft(key):
    match = re.fullmatch(r"venture_([1-9][0-9]{0,11})", key)
    return int(match[1]) if match else None


def _forecast(key, day, base, counts):
    if key == "atom_cohort":
        (start, _), _ = inquiry._funnel(dict(start=base, counts=counts), day)
        step = _weakest(counts)
        if step is None or (day - start).days > 30:
            return None
        claim = (
            f"I expect {_step(step)} to convert at a lower rate than every other step in the next ATOM group I see "
            f"starting after {day}, with at least ten entrants at that step."
        )
    else:
        ident = _draft(key)
        if (
            not ident
            or type(base) is not int
            or base <= 0
            or type(counts) is not list
            or any(type(n) is not int for n in counts)
        ):
            return None
        n, interested = counts
        # The counter stops at a million. Leave room for the follow-up.
        if not 10 <= n <= 1_000_000 - 10 or not 0 <= interested <= n:
            return None
        direction = "at least" if 5 * interested >= n else "under"
        claim = (
            f"I expect {direction} 20% interest among new reviewers of draft #{ident} "
            f"in the first report adding ten or more people beyond the original {n}."
        )
    return dict(key=key, day=day.isoformat(), base=base, counts=counts, claim=claim)


def _latest(db, ident, today):
    row = db.execute(
        """SELECT o.id,v.views,v.interested,o.observed_at FROM venture v
           JOIN observation o ON (v.id,v.views,v.interested)=(o.venture_id,o.views,o.interested)
           WHERE v.id=? AND v.paused=0""",
        (ident,),
    ).fetchone()
    if row is None:
        raise ValueError
    number, n, interested, stamp = row
    day = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone().date()
    if day > today:
        raise ValueError
    return number, [n, interested], day


def predict(root: Path, key: str, *, today: date) -> dict | None:
    """Abstain on tiny, stale, absent, ambiguous or unverified samples."""
    try:
        ventures._private(root, True)
        if key == "atom_cohort":
            row = inquiry._read(root / "cohort.json")
            return _forecast(key, today, row["start"], row["counts"])
        ident = _draft(key)
        if ident:
            with ventures._open(root) as db:
                if db is not None:
                    base, counts, day = _latest(db, ident, today)
                    if (today - day).days <= 30:
                        return _forecast(key, today, base, counts)
    except _ERRORS:
        pass
    return None


def _atom(root, prediction, day, today):
    (start, counts), _ = inquiry._funnel(inquiry._read(root / "cohort.json"), today)
    if start <= day:
        return _WAIT
    original = _weakest(prediction["counts"])
    observed = _weakest(counts)
    if counts[original] < 10 or observed is None or (today - start).days > 30:
        return "inconclusive", f"The {start} group lacks a fresh, clear comparison with enough entrants."
    result = "confirmed" if observed == original else "missed"
    return (
        result,
        f"In the {start} group, {_step(observed)} was weakest ({counts[observed + 1]} of {counts[observed]}).",
    )


def _venture(root, prediction, today):
    ident = _draft(prediction["key"])
    baseline = prediction["base"]
    n, count = prediction["counts"]
    with ventures._open(root) as db:
        if db is None:
            return _UNVERIFIED
        latest, _, _ = _latest(db, ident, today)
        anchor = db.execute(
            "SELECT views, interested FROM observation WHERE venture_id=? AND id=?", (ident, baseline)
        ).fetchone()
        if not anchor or tuple(anchor) != (n, count) or latest < baseline:
            return _UNVERIFIED
        # Freeze the first qualifying report. Later reviews cannot rewrite its result.
        row = db.execute(
            """SELECT views, interested FROM observation
               WHERE venture_id=? AND id>? AND id<=? AND views>=? ORDER BY id LIMIT 1""",
            (ident, baseline, latest, n + 10),
        ).fetchone()
    if row is None:
        return "pending", f"I need at least ten more distinct reviewers beyond the original {n} for draft #{ident}."
    total, interested = row
    if not (n + 10 <= total <= 1_000_000 and count <= interested <= total):
        return _UNVERIFIED
    # Old reviewers can express interest later. Even without individual data,
    # the extremes (all old holdouts converted vs none) bound the new signal.
    added = total - n
    low, high = max(0, interested - n), min(added, interested - count)
    if 5 * low < added <= 5 * high:
        return (
            "inconclusive",
            "Later interest from earlier reviewers could change which side of 20% the new group reached.",
        )
    same = (5 * low >= added) == (5 * count >= n)
    side = "at least" if 5 * low >= added else "under"
    result = "confirmed" if same else "missed"
    return (
        result,
        f"Interest for draft #{ident} was {side} 20% among {added} new reviewers, allowing for late interest.",
    )


def evaluate(root: Path, prediction: dict, *, today: date) -> tuple[str, str]:
    """The caller retains terminal results. Unchanged observations stay pending."""
    try:
        ventures._private(root, True)
        day = inquiry._date(prediction["day"], today)
        key = prediction["key"]
        if _forecast(key, day, prediction["base"], prediction["counts"]) != prediction:
            return _UNVERIFIED
        if key == "atom_cohort":
            return _atom(root, prediction, day, today)
        return _venture(root, prediction, today)
    except _ERRORS:
        return _UNVERIFIED
