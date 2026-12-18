"""Choose a nightly lesson from verified signals. No conversation or model prose is stored here."""

from collections import Counter, namedtuple
from datetime import date, timedelta
import os
import re
import sqlite3
import time

import francis_drills as drills
from francis_initiative import Initiative
import francis_life_state as state
import francis_practice as practice
import francis_practice_signals as signals
import francis_routes as routes
from francis_warm import STOP

_NAME = "nightly.json"
_LOCK = "practice.lock"
_Event = namedtuple("_Event", "day token topic reason")
_ERRORS = (*state._ERRORS, RuntimeError, sqlite3.Error)
_TOPICS = {
    "correction": "keeping the rest of a plan intact after a correction",
    "constraints": "following multiple requirements at once",
    "numbers": "checking calculations and units",
    "evidence": "separating confirmed facts from assumptions",
    "reference": "keeping similar names, versions and dates separate",
}
_WEIGHT = {"feedback": 5, "retry": 2, "uncertain": 1, "forecast": 4}
_REASONS = {
    "feedback": "I noticed a correction in Reply.",
    "retry": "A question needed another attempt in Reply.",
    "uncertain": "I expressed uncertainty in Reply.",
    "forecast": "A forecast was marked missed in my review log.",
    "recheck": "I missed details in the previous morning’s test.",
    "rotation": "I found no clear difficulty yesterday, so I chose a skill I haven’t checked recently.",
}
# These translate the fixed instructions into observations in Reply. No generated output becomes a rule.
_CHANGES = {
    "correction": ("change only the requested detail", "trace each detail to your last confirmation"),
    "constraints": ("check every requirement against my answer", "check exclusions before choosing and ordering items"),
    "numbers": ("separate totals from per-unit amounts", "cross-check calculations with the inverse operation"),
    "evidence": ("label unconfirmed details as unknown", "verify each claim separately before reporting success"),
    "reference": ("match each fact to its subject and date", "resolve ambiguous references before using them"),
}


def _day(value):
    return date.fromisoformat(value).isoformat() == value


def _validate(book):
    if (
        type(book) is not dict
        or set(book) != {"enabled", "first", "events", "history", "methods"}
        or type(book["enabled"]) is not bool
        or not _day(book["first"])
        or type(book["events"]) is not list
        or len(book["events"]) > 256
        or type(book["history"]) is not list
        or len(book["history"]) > 31
        or type(book["methods"]) is not dict
        or set(book["methods"]) != set(practice.ENGINES)
    ):
        raise ValueError
    seen = set()
    for row in book["events"]:
        stamp, token, topic, reason = row
        if (
            not _day(stamp)
            or not re.fullmatch("[a-f0-9]{64}", token)
            or token in seen
            or topic not in _TOPICS
            or reason not in signals.REASONS
        ):
            raise ValueError
        seen.add(token)
    previous = ""
    for run in book["history"]:
        if (
            set(run) != {"day", "scores", "posted", "prior", "topic", "reason", "count", "limited"}
            or type(run["limited"]) is not bool
            or run["day"] <= previous
            or run["topic"] not in _TOPICS
            or run["reason"] not in _REASONS
            or type(run["count"]) is not int
            or not 0 <= run["count"] <= 400
            or set(run["prior"]) != set(practice.ENGINES)
            or any(v not in ("", *practice.TACTICS) for v in run["prior"].values())
        ):
            raise ValueError
        practice._validate({k: run[k] for k in ("day", "scores", "posted")})
        previous = run["day"]
    for engine, methods in book["methods"].items():
        if type(methods) is not dict or set(methods) - set(_TOPICS):
            raise ValueError
        for proof in methods.values():
            if set(proof) != {"day", "scores", "prior"} or proof["prior"] not in ("", *practice.TACTICS):
                raise ValueError
            scores = {k: proof["scores"] if k == engine else {} for k in practice.ENGINES}
            practice._validate(dict(day=proof["day"], scores=scores, posted=False))
            if not practice.adopted(proof["scores"], proof["prior"]):
                raise ValueError


def read():
    return practice._read_private(_NAME, 65536, _validate)


def _save(book):
    _validate(book)
    practice._write_private(_NAME, book)


def configure(enabled, today=None):
    fd = state.lock(_LOCK)
    try:
        book = read() or dict(enabled=False, first="", events=[], history=[], methods={k: {} for k in practice.ENGINES})
        if not book["first"] or enabled != book["enabled"]:
            book["first"] = ((today or date.today()) + timedelta(days=1)).isoformat()
            book.update(enabled=enabled, events=[])
            _save(book)
    finally:
        os.close(fd)


def forget():
    try:
        fd = state.lock(_LOCK, create=False)
    except FileNotFoundError:
        return False
    try:
        (state.ROOT / _NAME).unlink()
        return True
    except FileNotFoundError:
        return False
    finally:
        os.close(fd)


def _permitted():
    journal = state.read()
    if not journal or not journal["work_enabled"] or journal["paused_at"] or os.path.lexists(STOP):
        return False
    settings = Initiative(state.sources.CHAT.parent)
    p = settings.prefs
    return not settings.error and p.chat_context and not p.muted and p.snoozed_until <= time.time()


def observe(body, history, answer, input_id):
    """Provisional until a corresponding, still retained Reply pair is verified at rollover."""
    try:
        if not routes._eligible(body, input_id) or body.lstrip().startswith("/"):
            return
        issue = signals.signal(body, history, answer)
        if not issue or not (book := read()) or not book["enabled"] or not _permitted():
            return
        routes._verified((), body, input_id)
        fd = state.lock(_LOCK, create=False)
        try:
            book = read()
            if not book or not book["enabled"] or not _permitted():
                return
            today = date.today()
            token = routes._hash(input_id)
            cutoff = (today - timedelta(days=1)).isoformat()
            recent = [r for r in book["events"] if r[0] >= cutoff and r[1] != token]
            book["events"] = recent[-255:] + [[today.isoformat(), token, *issue]]
            _save(book)
        finally:
            os.close(fd)
    except _ERRORS:
        pass  # A learning failure must never change the reply.


def _misses(day):
    # A forecast's creation date can precede its outcome by weeks. Use the dated resolution.
    import francis_judgment as judgment

    log = judgment._load()
    if log["paused"]:
        return 0
    missed = {r["id"] for r in log["events"] if r["scorecard"] == "missed"}
    return len(
        {
            int(m[1])
            for r in log["events"]
            if r["day"] == day
            and (m := re.match(r"Prediction #([0-9]{1,12}) was missed[.] ", r["change"]))
            and int(m[1]) in missed
        }
    )


def _method(book, engine, topic):
    proof = book["methods"][engine].get(topic)
    return practice.adopted(proof["scores"], proof["prior"]) if proof else ""


def _choose(book, day):
    candidates = [_Event(*r) for r in book["events"] if r[0] == day]
    evidence = []
    limited = False
    if candidates:
        try:
            evidence = [(e.topic, e.reason) for _, e in routes._verified(candidates, limit=5000)]
        except _ERRORS:
            limited = True
    try:
        evidence.extend([("evidence", "forecast")] * _misses(day))
    except _ERRORS:
        limited = True
    if evidence:
        weights = Counter()
        for topic, reason in evidence:
            weights[topic] += _WEIGHT[reason]
        topic, reason = max(reversed(evidence), key=lambda pair: (weights[pair[0]], _WEIGHT[pair[1]]))
        return topic, reason, sum(t == topic for t, _ in evidence), limited
    # Only retry an unresolved test once in the absence of new real-world signals.
    last = book["history"][-1] if book["history"] else None
    if not last:
        try:
            trial = practice.read()
            if trial and trial["day"] == day:
                last = dict(trial, topic="correction", reason="trial", prior={k: "" for k in practice.ENGINES})
        except _ERRORS:
            limited = True
    if last and last["day"] == day and last["reason"] != "recheck":
        for engine, scores in last["scores"].items():
            if "transfer" in scores and "0" in scores["transfer" if _gain(last, engine) else "check"]:
                return last["topic"], "recheck", 0, limited
    recent = {r["topic"]: r["day"] for r in book["history"]}
    return min(_TOPICS, key=lambda k: recent.get(k, "")), "rotation", 0, limited


def current():
    book = read()
    if book and book["enabled"] and book["history"] and book["history"][-1]["day"] >= book["first"]:
        return book["history"][-1]
    return None


def begin(today):
    """Fix yesterday's topic once. Never backfill missed dates or overwrite trained methods."""
    fd = state.lock(_LOCK, create=False)
    try:
        book = read()
        stamp = today.isoformat()
        if not book or not book["enabled"] or stamp < book["first"]:
            return None
        if book["history"] and book["history"][-1]["day"] >= stamp:
            return current()
        yesterday = (today - timedelta(days=1)).isoformat()
        topic, reason, count, limited = _choose(book, yesterday)
        run = dict(
            day=stamp,
            topic=topic,
            reason=reason,
            count=count,
            limited=limited,
            posted=False,
            prior={key: _method(book, key, topic) for key in practice.ENGINES},
            scores={key: {} for key in practice.ENGINES},
        )
        book["history"] = book["history"][-30:] + [run]
        book["events"] = [r for r in book["events"] if r[0] >= stamp]
        _save(book)
        return run
    finally:
        os.close(fd)


def _gain(run, engine):
    return practice.adopted(run["scores"][engine], run["prior"][engine])


def save_run(run):
    """Called under the practice lock after rechecking the original snapshot."""
    book = read()
    if not book or not book["enabled"] or book["history"][-1]["day"] != run["day"]:
        raise ValueError
    book["history"][-1] = run
    for engine, scores in run["scores"].items():
        if _gain(run, engine):
            book["methods"][engine][run["topic"]] = dict(day=run["day"], scores=scores, prior=run["prior"][engine])
    _save(book)


def guidance(engine, body, history):
    try:
        book = read()
        if book is None:
            return None  # Keep one-night installations compatible.
        if book["enabled"] and engine in practice.ENGINES and book["methods"][engine]:
            topic = signals.relevant(body, history)
            if topic and (key := _method(book, engine, topic)) and _permitted():
                return "\n" + drills.TACTICS[topic][key]
    except _ERRORS:
        pass
    return ""


def _example(run):
    cases = drills.cases(run["topic"], run["day"])
    for engine, scores in run["scores"].items():
        bits = scores.get("base", "")
        if "0" in bits:
            case = cases[bits.index("0") // 2]
            return f"I missed a detail with {engine.title()} on this practice example. {case.example}"
    return "I got every detail right in the first round, including this one. " + cases[0].example


def report(run):
    topic = run["topic"]
    reason = _REASONS[run["reason"]]
    if run["limited"]:
        reason = "Some of yesterday’s records were unavailable. " + reason
    if run["count"] > 1:
        reason += f" I found {run['count']} related signals."
    lines = [f"Overnight practice · {run['day']}", reason + f" I chose to work on {_TOPICS[topic]}."]
    if not any(run["scores"].values()):
        lines.append("I haven’t completed a round. I’ve made no change.")
        return "\n".join(lines)
    lines.append("I used fictional examples. " + _example(run))
    for engine, scores in run["scores"].items():
        if "transfer" not in scores:
            lines.append(f"{engine.title()} · {len(scores)} of 5 rounds complete. No change.")
            continue
        before, after = scores["check"].count("1"), scores["transfer"].count("1")
        change = _gain(run, engine)
        if change:
            result = "In Auto I’ll " + _CHANGES[topic][int(change == "source")] + "."
        elif after > before:
            result = "I kept my approach because the alternative lost a previously correct detail."
        else:
            result = "I kept my approach."
        lines.append(
            f"{engine.title()} · On fresh examples I got {before}/12 details right with my original approach and {after}/12 with the alternative. {result}"
        )
    return "\n".join(lines)


def summary():
    book = read()
    if not book:
        return ""
    status = "Nightly practice is on." if book["enabled"] else "Nightly practice is off."
    latest = report(book["history"][-1]) if book["history"] else practice.summary()
    return "\n".join(filter(None, [status, latest]))
