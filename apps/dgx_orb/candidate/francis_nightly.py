"""Choose a nightly lesson from verified signals. No conversation or model prose is stored here."""

from collections import Counter, namedtuple
from contextlib import closing
from datetime import date, timedelta
import os
import re
import sqlite3
import time

import francis_coach as coach
import francis_drills as drills
from francis_initiative import Initiative
import francis_life_state as state
import francis_methods as methods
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
    "capability": "checking what I can do and what I’ve actually done",
}
_WEIGHT = {"feedback": 5, "retry": 2, "uncertain": 1, "forecast": 4, "mismatch": 6}
_MISMATCH = {
    "numbers": "I recalculated a retained answer and found an arithmetic error.",
    "constraints": "I tried to parse a retained JSON-only answer and found invalid JSON.",
}
_REASONS = {
    "daytime": "I practiced checking my capabilities against the available tools and results.",
    "requested": "You asked me to pick a different lesson.",
    "mismatch": "A retained answer failed a direct check against the request.",
    "feedback": "I noticed a correction in Reply.",
    "retry": "A question needed another attempt in Reply.",
    "uncertain": "I expressed uncertainty in Reply.",
    "forecast": "A forecast was marked missed in my review log.",
    "recheck": "I missed details in an earlier test.",
    "rotation": "I found no clear difficulty yesterday, so I chose a skill I haven’t checked recently.",
}
# These translate the fixed instructions into observations in Reply. No generated output becomes a rule.
_CHANGES = {
    "capability": ("check each ability against its stated limits", "check each action against its own confirmation"),
    "correction": ("change only the requested detail", "trace each detail to your last confirmation"),
    "constraints": ("check every requirement against my answer", "check exclusions before choosing and ordering items"),
    "numbers": ("separate totals from per-unit amounts", "cross-check calculations with the inverse operation"),
    "evidence": ("label unconfirmed details as unknown", "verify each claim separately before reporting success"),
    "reference": ("match each fact to its subject and date", "resolve ambiguous references before using them"),
}


def _day(value):
    return date.fromisoformat(value).isoformat() == value


def _valid_key(key):
    return key in ("", *practice.TACTICS) or methods.valid(key)


def _candidate(topic, prior, rows, slot, adaptive, advice=""):
    """Keep old comparisons reproducible. Never build a method from assessment answers."""
    if not adaptive or not slot:
        return slot
    if slot == "scope":
        return "plain" if prior else "scope"
    return advice or methods.compose(topic, rows["base"], prior)


def _adopted(topic, prior, rows, adaptive, advice=""):
    # In adaptive cycles the two slots are a control and the new procedure.
    slot = practice.adopted(rows, "" if adaptive else prior)
    return _candidate(topic, prior, rows, slot, adaptive, advice)


def _instruction(topic, key):
    if key in ("", "plain"):
        return ""
    return methods.instruction(topic, key) if methods.valid(key) else drills.TACTICS[topic][key]


def test_instruction(run, engine, step, rows):
    prior = run["prior"][engine]
    if step in ("base", "check"):
        return _instruction(run["topic"], prior)
    adaptive = run.get("adaptive", False)
    slot = practice.winner(rows, "" if adaptive else prior) if step == "transfer" else step
    return _instruction(
        run["topic"], _candidate(run["topic"], prior, rows, slot, adaptive, run.get("advice", {}).get(engine, ""))
    )


def change_text(topic, key):
    if key == "plain":
        return "remove the extra instruction because the simpler approach did better"
    if methods.valid(key):
        return methods.describe(topic, key)
    return _CHANGES[topic][int(key == "source")]


def _validate(book):
    if (
        type(book) is not dict
        or set(book) - {"choice", "daytime", "always", "cycles", "coaching", "proposal"}
        != {"enabled", "first", "events", "history", "methods"}
        or type(book.get("always", False)) is not bool
        or type(book.get("cycles", [])) is not list
        or len(book.get("cycles", [])) > 32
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
    coach.validate(book)
    if "choice" in book:
        when, token, topic = book["choice"]
        if (
            type(book["choice"]) is not list
            or not book["enabled"]
            or not _day(when)
            or not re.fullmatch("[a-f0-9]{64}", token)
            or topic not in _TOPICS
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
            or (reason == "mismatch" and topic not in _MISMATCH)
        ):
            raise ValueError
        seen.add(token)
    previous = ""
    sessions = book["history"] + ([book["daytime"]] if "daytime" in book else [])
    prior_cycle = 0
    for index, run in enumerate(sessions + book.get("cycles", [])):
        if type(run) is not dict:
            raise ValueError
        repeat = index >= len(sessions)
        daytime = not repeat and index == len(book["history"])
        if repeat:
            if (
                type(run.get("cycle")) is not int
                or not prior_cycle < run["cycle"] <= 2147483647
                or run["reason"] == "requested"
            ):
                raise ValueError
            prior_cycle = run["cycle"]
        if (
            set(run) - ({"adaptive", "advice"} if repeat else set())
            != {"day", "scores", "posted", "prior", "topic", "reason", "count", "limited"}
            | ({"cycle"} if repeat else set())
            or type(run.get("adaptive", False)) is not bool
            or type(run["limited"]) is not bool
            or (not daytime and not repeat and run["day"] <= previous)
            or (run["reason"] == "daytime") != daytime
            or (daytime and (run["topic"] != "capability" or run["count"] or run["limited"]))
            or run["topic"] not in _TOPICS
            or run["reason"] not in _REASONS
            or (run["reason"] == "mismatch" and run["topic"] not in _MISMATCH)
            or type(run["count"]) is not int
            or not 0 <= run["count"] <= 400
            or (run["reason"] == "requested" and run["count"] != 0)
            or set(run["prior"]) != set(practice.ENGINES)
            or any(not _valid_key(v) for v in run["prior"].values())
        ):
            raise ValueError
        if "advice" in run:
            offered = run["advice"]
            if (
                not run.get("adaptive")
                or type(offered) is not dict
                or len(offered) != 1
                or any(
                    engine not in practice.ENGINES or not methods.valid(key) or key == run["prior"][engine]
                    for engine, key in offered.items()
                )
            ):
                raise ValueError
        practice._validate({k: run[k] for k in ("day", "scores", "posted")})
        previous = run["day"]
    for engine, saved in book["methods"].items():
        if type(saved) is not dict or set(saved) - set(_TOPICS):
            raise ValueError
        for topic, proof in saved.items():
            if (
                type(proof) is not dict
                or set(proof) - {"adaptive", "advice"} != {"day", "scores", "prior"}
                or (
                    "advice" in proof
                    and (
                        not proof.get("adaptive")
                        or not methods.valid(proof["advice"])
                        or proof["advice"] == proof["prior"]
                    )
                )
                or not _valid_key(proof["prior"])
                or type(proof.get("adaptive", False)) is not bool
            ):
                raise ValueError
            scores = {k: proof["scores"] if k == engine else {} for k in practice.ENGINES}
            practice._validate(dict(day=proof["day"], scores=scores, posted=False))
            if _method(book, engine, topic) in ("", "plain"):
                raise ValueError
            if "advice" in proof and _method(book, engine, topic) != proof["advice"]:
                raise ValueError


def read():
    return practice._read_private(_NAME, 131072, _validate)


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
            if not enabled:
                book.pop("proposal", None)
                book.pop("coaching", None)
            book.pop("choice", None)
            if not enabled and "daytime" in book and not book["daytime"]["posted"]:
                del book["daytime"]
            _save(book)
    finally:
        os.close(fd)


def forget():
    try:
        fd = state.lock(_LOCK, create=False)
    except FileNotFoundError:
        return False
    try:
        removed = False
        for name in (_NAME, "system-review.json", "timing-v1.json", "skills-v1.json", "tuning-v1.json"):
            try:
                (state.ROOT / name).unlink()
                removed = True
            except FileNotFoundError:
                pass
        return removed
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
    return (
        _adopted(topic, proof["prior"], proof["scores"], proof.get("adaptive", False), proof.get("advice", ""))
        if proof
        else ""
    )


def _retained(candidates):
    """Re-run literal checks against the settled answer, including after edits or deletion."""
    before = routes.sources._snapshot(routes.CHAT)
    rows = routes._verified(candidates, limit=5000)
    if not any(e.reason == "mismatch" for _, e in rows):
        return [(e.topic, e.reason) for _, e in rows]
    result = []
    with closing(sqlite3.connect(routes.CHAT.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if routes.sources._snapshot(routes.CHAT) != before:
            raise ValueError
        for num, event in rows:
            if event.reason == "mismatch":
                bodies = db.execute(
                    "SELECT body FROM message WHERE id IN (?, ?) AND length(CAST(body AS BLOB)) <= 16000 ORDER BY id",
                    (num, num + 1),
                ).fetchall()
                if len(bodies) != 2 or signals.mismatch(bodies[0][0], bodies[1][0]) != event.topic:
                    continue
            result.append((event.topic, event.reason))
    if routes.sources._snapshot(routes.CHAT) != before:
        raise ValueError
    return result


def _prior_days(book, day):
    # Each fixed lesson reflects the preceding day. Rechecks and rotation carry no new observations.
    first = max(book["first"], (date.fromisoformat(day) - timedelta(days=5)).isoformat())
    return Counter(r["topic"] for r in book["history"] if first <= r["day"] <= day and r["count"] > 0)


def _requested(book, day):
    """A pending request becomes eligible only when its exact Reply pair is retained."""
    if "choice" not in book or book["choice"][0] != day:
        return ""
    when, token, topic = book["choice"]
    if routes._verified([_Event(when, token, topic, "requested")], limit=5000):
        return topic
    return ""


def _choose(book, day, *, observed_only=False, exclude=()):
    candidates = [_Event(*r) for r in book["events"] if r[0] == day]
    evidence = []
    limited = False
    if candidates:
        try:
            evidence = _retained(candidates)
        except _ERRORS:
            limited = True
    try:
        evidence.extend([("evidence", "forecast")] * _misses(day))
    except _ERRORS:
        limited = True
    if not exclude:
        try:
            requested = _requested(book, day)
        except _ERRORS:
            if not observed_only:
                raise  # Retry a busy store before locking in a different topic.
            return "", "", 0, True
        if requested:
            return requested, "requested", 0, limited
    evidence = [(t, r) for t, r in evidence if t not in exclude]
    if evidence:
        weights = Counter()
        for topic, reason in evidence:
            weights[topic] += _WEIGHT[reason]
        # Favor repeated trouble over a one-off of equal weight, without reviving old events.
        days = _prior_days(book, day)
        topic, reason = max(reversed(evidence), key=lambda pair: (weights[pair[0]], days[pair[0]], _WEIGHT[pair[1]]))
        return topic, reason, sum(t == topic for t, _ in evidence), limited
    if observed_only:
        return "", "", 0, limited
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


def select_next(body, input_id, *, repairing=False):
    """Reserve one topic, without manufacturing a failure or changing today's results."""
    if not routes._eligible(body, input_id):
        return ""
    fd = state.lock(_LOCK, create=False)
    try:
        book = read()
        if not book or not book["enabled"] or not _permitted():
            return ""
        when = date.today().isoformat()
        token = routes._hash(input_id)
        if repairing:
            # The caller also holds the Reply transaction and checked the latest denial.
            if not routes._verified([_Event(when, token, "", "requested")], limit=1):
                return ""
        else:
            routes._verified((), body, input_id)
        if book.get("choice", [])[:2] == [when, token]:
            return book["choice"][2]
        pending = _requested(book, when)
        recent = {r["topic"]: r["day"] for r in book["history"]}
        last = book["history"][-1]["topic"] if recent else ""
        if not last and (trial := practice.read()) and trial["day"] <= when:
            last = "correction"
            recent[last] = trial["day"]
        excluded = {pending, last}
        topic, *_ = _choose(book, when, observed_only=True, exclude=excluded)
        if not topic:
            # Resolve ties in favor of distinguishing confirmed facts from assumptions.
            topic = min((t for t in _TOPICS if t not in excluded), key=lambda t: (recent.get(t, ""), t != "evidence"))
        book["choice"] = [when, token, topic]
        if date.today().isoformat() != when or not _permitted():
            return ""
        _save(book)
        return topic
    finally:
        os.close(fd)


def current():
    book = read()
    if book and book["enabled"] and book["history"] and book["history"][-1]["day"] >= book["first"]:
        return book["history"][-1]
    return None


def daytime():
    book = read()
    return book.get("daytime") if book and book["enabled"] else None


def set_continuous(enabled):
    fd = state.lock(_LOCK, create=False)
    try:
        book = read()
        if not book or not book["enabled"] or type(enabled) is not bool:
            return False
        book["always"] = enabled
        if not enabled:
            book.pop("proposal", None)
            book.pop("coaching", None)
        _save(book)
        return True
    finally:
        os.close(fd)


def _always(book):
    return bool(book and book["enabled"] and book.get("always"))


def continuous():
    book = read()
    if _always(book) and book.get("cycles"):
        return book["cycles"][-1]
    return None


def complete(run):
    return all("transfer" in scores for scores in run["scores"].values())


def _reserved(book, stamp):
    skip = {_requested(book, stamp)}
    if book["history"] and book["history"][-1]["day"] == stamp:
        skip.add(book["history"][-1]["topic"])
    if (session := book.get("daytime")) and session["day"] == stamp:
        skip.add(session["topic"])
    return skip


def begin_continuous(today):
    """Resume interrupted work, then prioritize difficulties without consuming overnight signals."""
    fd = state.lock(_LOCK, create=False)
    try:
        book = read()
        if not _always(book) or not _permitted():
            return None
        stamp = today.isoformat()
        cycles = book.get("cycles", [])
        last = cycles[-1] if cycles else None
        skip = _reserved(book, stamp)
        if last and last["day"] > stamp:
            return None
        if last and not complete(last) and last["topic"] not in skip:
            if all(
                "transfer" in last["scores"][key] or last["prior"][key] == _method(book, key, last["topic"])
                for key in practice.ENGINES
            ):
                return last
        # Avoid repeating one failure all day. After two other subjects it can compete again.
        recent = {row["topic"]: row["cycle"] for row in cycles}
        excluded = skip | {c["topic"] for c in cycles[-2:]}
        topic, basis, count, limited = _choose(book, stamp, observed_only=True, exclude=excluded)
        if not topic:
            available = [t for t in _TOPICS if t not in excluded]
            # Give older misses one fresh check before a routine rotation.
            missed = set()
            latest = {}
            for old in book["history"] + cycles:
                if complete(old) and (old["topic"] not in latest or latest[old["topic"]]["day"] <= old["day"]):
                    latest[old["topic"]] = old
            for old in latest.values():
                if (
                    old["topic"] in available
                    and old["reason"] != "recheck"
                    and any(
                        "0" in scores["transfer" if _gain(old, key) else "check"]
                        for key, scores in old["scores"].items()
                    )
                ):
                    missed.add(old["topic"])
            # Unresolved objectives earn an earlier revisit. A bounded bonus prevents starvation.
            follow = {g[0] for g in _goals(book, stamp) if g[2] in ("repair", "retest", "restore")}
            topic = min(available, key=lambda t: (max(0, recent.get(t, 0) - int(t in follow)), t not in missed))
            basis = "recheck" if topic in missed else "rotation"
        run = dict(
            day=stamp,
            cycle=last["cycle"] + 1 if last else 1,
            adaptive=True,
            topic=topic,
            reason=basis,
            count=count,
            limited=limited,
            posted=False,
            prior={key: _method(book, key, topic) for key in practice.ENGINES},
            scores={key: {} for key in practice.ENGINES},
        )
        if advice := coach.take(book, topic):
            run["advice"] = advice
        book["cycles"] = cycles[-31:] + [run]
        _save(book)
        return run
    finally:
        os.close(fd)


def _cycle_reason(run):
    if run["reason"] == "rotation":
        return "I chose a skill I haven’t checked recently."
    return _reason(run["topic"], run["reason"])


def continuous_result(run):
    lines = [
        f"Practice cycle {run['cycle']} · {run['day']}",
        f"I tested {_TOPICS[run['topic']]} on fresh examples.",
        _cycle_reason(run),
    ]
    for key, before, after, gain in _result(run)["scores"]:
        verb = "I kept my current method."
        if gain:
            verb = "In Auto I’ll " + change_text(run["topic"], _gain(run, key)) + "."
        lines.append(f"{key.title()} · Current method {before}/12, alternative {after}/12. " + verb)
    if goal := _goal(run):
        lines.append(goal.detail)
        if goal.advice:
            import francis_growth as growth

            lines.append(growth.coach_text(goal.advice))
    return "\n".join(lines)


def continuous_summary():
    try:
        book = read()
        if not _always(book) or not _permitted():
            return ""
        cycles = book.get("cycles", [])
        if not cycles:
            return "Ongoing practice is enabled. I haven’t recorded a round yet."
        run = cycles[-1]
        if run["day"] > date.today().isoformat():
            return ""
        if complete(run):
            return continuous_result(run)
        rounds = sum(len(s) for s in run["scores"].values())
        lines = [
            f"Practice cycle {run['cycle']} · {run['day']}",
            f"My focus is {_TOPICS[run['topic']]}. I’ve completed {rounds} of 10 rounds. I practice in short batches when the Orb is idle.",
            _cycle_reason(run),
        ]
        if goal := _goal(run):
            lines.extend((goal.evidence, goal.detail))
            if goal.advice:
                import francis_growth as growth

                lines.append(growth.coach_text(goal.advice))
        if previous := next((r for r in reversed(cycles[:-1]) if complete(r)), None):
            lines.append("Most recent finished comparison\n" + continuous_result(previous))
        return "\n".join(lines)
    except _ERRORS:
        return ""


def start_daytime(today):
    """One explicit local date. Never change the next overnight topic or enroll a second time."""
    fd = state.lock(_LOCK, create=False)
    try:
        book = read()
        if not book or not book["enabled"] or today != date.today() or not _permitted():
            raise ValueError
        stamp = today.isoformat()
        old = book.get("daytime")
        if old and old["day"] >= stamp:
            if old["day"] != stamp:
                raise ValueError
            return old
        book["daytime"] = dict(
            day=stamp,
            topic="capability",
            reason="daytime",
            count=0,
            limited=False,
            posted=False,
            prior={key: _method(book, key, "capability") for key in practice.ENGINES},
            scores={key: {} for key in practice.ENGINES},
        )
        _save(book)
        return book["daytime"]
    finally:
        os.close(fd)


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
        if _always(book):
            import francis_weights as weights

            try:
                weights.rollover(book, stamp, yesterday)
            except weights._ERRORS:
                pass  # Never delay the dated lesson or retain expired references.
        # A request made after midnight belongs to the following night, even
        # when today's first idle timer tick hasn't run yet.
        if "choice" in book and book["choice"][0] < stamp:
            del book["choice"]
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
    return _adopted(
        run["topic"],
        run["prior"][engine],
        run["scores"][engine],
        run.get("adaptive", False),
        run.get("advice", {}).get(engine, ""),
    )


def _goal(run):
    """One auditable goal per skill. An empty reservation has no result or goal."""
    import francis_growth as growth

    rows = [r["base"] for r in run["scores"].values() if "base" in r]
    if not rows:
        return None
    first, second = (sum(s[i::2].count("0") for s in rows) for i in range(2))
    done = {k: _gain(run, k) for k, r in run["scores"].items() if "transfer" in r}
    changes = list(filter(None, done.values()))
    if changes:
        phase = "restore" if "plain" in changes else "retest"
    elif complete(run):
        phase = "repair" if any("0" in r["check"] for r in run["scores"].values()) else "resolved"
    else:
        phase = "repair" if first + second else "verify"
    return growth.Goal(
        run["topic"], run["cycle"], phase, first, second, len(rows), len(done), len(changes), coach.status(run)
    )


def _goals(book, day):
    goals = {}
    if _always(book):
        for run in reversed(book.get("cycles", [])):
            if run["day"] <= day and run["topic"] not in goals and (g := _goal(run)):
                goals[g.topic] = [g.topic, g.cycle, g.phase, g.first, g.second, g.models, g.passed, g.changed]
                if g.advice:
                    goals[g.topic].append(g.advice)
    return list(goals.values())


def goal_summary():
    import francis_growth as growth

    data = progress()
    if not data or not data.get("goals"):
        return "I don’t have a verified practice goal to show yet."
    lines = []
    for fields in data["goals"]:
        goal = growth.Goal(*fields)
        lines.append(growth.TITLES[goal.topic] + " · " + goal.evidence + " " + goal.detail)
    return "\n".join(lines)


def _reason(topic, basis):
    if basis == "mismatch":
        return _MISMATCH[topic]
    return _REASONS.get(basis, "I ran the initial correction trial." if basis == "trial" else "")


def _result(run):
    results = tuple(
        (engine, scores["check"].count("1"), scores["transfer"].count("1"), bool(_gain(run, engine)))
        for engine, scores in run["scores"].items()
        if "transfer" in scores
    )
    return dict(
        day=run["day"],
        topic=run["topic"],
        label=_TOPICS[run["topic"]],
        basis=run["reason"],
        reason=_reason(run["topic"], run["reason"]),
        count=run["count"],
        limited=run["limited"],
        posted=run["posted"],
        scores=results,
    )


def progress(today=None):
    """Describe a possible lesson and actual test results. Reading never schedules a run."""
    try:
        book = read()
        if not book or not book["enabled"] or not _permitted():
            return None
        day = (today or date.today()).isoformat()
        topic, basis, count, limited = _choose(book, day, observed_only=True)
        history = tuple(_result(r) for r in reversed(book["history"]) if r["day"] <= day)
        if not history and (trial := practice.read()) and trial["day"] <= day:
            history = (
                _result(
                    dict(
                        trial,
                        topic="correction",
                        reason="trial",
                        count=0,
                        limited=False,
                        prior={k: "" for k in practice.ENGINES},
                    )
                ),
            )
        daytime_run = book.get("daytime")
        session = None
        if daytime_run and daytime_run["day"] <= day:
            session = _result(daytime_run)
            session["rounds"] = tuple(len(daytime_run["scores"][engine]) for engine in practice.ENGINES)
        ongoing = None
        system = None
        if _always(book):
            import francis_improvement

            system = francis_improvement.snapshot()
        if _always(book) and book.get("cycles") and book["cycles"][-1]["day"] <= day:
            run = book["cycles"][-1]
            ongoing = dict(
                _result(run),
                cycle=run["cycle"],
                rounds=tuple(len(run["scores"][engine]) for engine in practice.ENGINES),
            )
        return dict(
            continuous=ongoing,
            goals=_goals(book, day),
            system=system,
            daytime=session,
            topic=topic,
            label=_TOPICS.get(topic, ""),
            basis=basis,
            reason=_reason(topic, basis),
            count=count,
            days=1 + _prior_days(book, day)[topic] if topic and basis != "requested" else 0,
            limited=limited,
            history=history,
        )
    except _ERRORS:
        return None


def save_run(run):
    """Called under the practice lock after rechecking the original snapshot."""
    book = read()
    if not book or not book["enabled"]:
        raise ValueError
    if "cycle" in run:
        if not _always(book) or not book.get("cycles") or book["cycles"][-1]["cycle"] != run["cycle"]:
            raise ValueError
        original = book["cycles"][-1]
        if run.get("adaptive") != original.get("adaptive") or run.get("advice") != original.get("advice"):
            raise ValueError
        if any(run[k] != original[k] for k in ("day", "topic", "reason", "prior")):
            raise ValueError
        book["cycles"][-1] = run
    elif run["reason"] == "daytime":
        if not book.get("daytime") or book["daytime"]["day"] != run["day"]:
            raise ValueError
        book["daytime"] = run
    else:
        if not book["history"] or book["history"][-1]["day"] != run["day"]:
            raise ValueError
        book["history"][-1] = run
    for engine, scores in run["scores"].items():
        if _gain(run, engine):
            if "cycle" in run and "transfer" in original["scores"][engine]:
                continue
            if "cycle" in run and run["prior"][engine] != _method(book, engine, run["topic"]):
                raise ValueError
            if _gain(run, engine) == "plain":
                book["methods"][engine].pop(run["topic"], None)
            else:
                proof = dict(day=run["day"], scores=scores, prior=run["prior"][engine])
                if run.get("adaptive"):
                    proof["adaptive"] = True
                if engine in run.get("advice", {}) and _gain(run, engine) == run["advice"][engine]:
                    proof["advice"] = run["advice"][engine]
                book["methods"][engine][run["topic"]] = proof
    _save(book)


def guidance(engine, body, history):
    try:
        book = read()
        if book is None:
            return None  # Keep one-night installations compatible.
        if book["enabled"] and engine in practice.ENGINES and book["methods"][engine]:
            topic = signals.relevant(body, history)
            if topic and (key := _method(book, engine, topic)) and _permitted():
                return "\n" + _instruction(topic, key)
    except _ERRORS:
        pass
    return ""


def _example(run):
    cases = drills.cases(run["topic"], run["day"], cycle=run.get("cycle"))
    for engine, scores in run["scores"].items():
        bits = scores.get("base", "")
        if "0" in bits:
            case = cases[bits.index("0") // 2]
            return f"I missed a detail with {engine.title()} on this practice example. {case.example}"
    if not all("base" in scores for scores in run["scores"].values()):
        return "I have no recorded miss in the completed first rounds. " + cases[0].example
    return "I got every detail right in the first round, including this one. " + cases[0].example


def report(run):
    topic = run["topic"]
    reason = _reason(topic, run["reason"])
    if run["limited"]:
        reason = "Some of yesterday’s records were unavailable. " + reason
    if run["count"] > 1:
        reason += f" I found {run['count']} related signals."
    if run["reason"] == "daytime":
        rounds = sum(len(s) for s in run["scores"].values())
        lines = [f"Daytime practice · {run['day']}", f"I completed {rounds} of 10 rounds on {_TOPICS[topic]}."]
    else:
        lines = [f"Overnight practice · {run['day']}", reason + f" I chose to work on {_TOPICS[topic]}."]
        import francis_weights as weights

        if result := weights.report(run["day"]):
            lines.append(result)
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
            result = "In Auto I’ll " + change_text(topic, change) + "."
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
    extra = report(book["daytime"]) if book.get("daytime") else ""
    return "\n".join(filter(None, [status, continuous_summary(), extra, latest]))
