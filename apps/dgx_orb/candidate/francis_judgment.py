"""Shared, bounded notebook of decisions. Never dispatch a proposal as an action."""

from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import date
import fcntl
import hashlib
import json
import os
import re

import francis_activity as activity
import francis_business as business
import francis_inquiry as inquiry
import francis_predictions as forecasts
import francis_reflection as reflection
from francis_warm import STOP

_FILE = "judgment.json"
_LIMIT = 96
_PAUSED = "Independent review is paused. Use /judgment resume to start it again."
_UNAVAILABLE = "I couldn’t verify my review records. I’ve left them alone."
_STALE = "The evidence or my review changed while I was thinking. I discarded that proposal. Use /judgment."
_FAILED = "I couldn’t verify a useful alternative. My existing judgment stands."
_HELP = """Use /judgment for my current view, /judgment history for changes or /judgment show ID for one review.
Use /judgment changes to compare reviews, /judgment why for the evidence, /judgment gaps for open questions, /judgment next for the proposed test or /judgment reversal for what would change my mind.
Use /challenge to question my priorities or /challenge followed by a premise for a one-time discussion.
Use /judgment predictions for the record of predictions against later samples.\nReport a test with /judgment result ID supported, refuted or unclear. I keep the latest 96 reviews locally.
Use /judgment pause, /judgment resume or /judgment forget. Forget clears this notebook and pauses new reviews."""
_ASK = re.compile(
    r"(?:what (?:have you|did you) (?:learn|discover|notice|learned|discovered|noticed)(?: while i was away| lately)?"
    r"|what (?:changed your mind|are you (?:curious about|investigating|reconsidering)|would you challenge)"
    r"|what (?:did you|have you) change(?:d)? your mind about(?: while i was away)?"
    r"|where do you disagree with me|what assumptions are you questioning)\?*",
    re.I,
)
# Only standalone review questions belong here. An unqualified “why did
# you pick that?” could refer to a different subject in ordinary Reply.
_FOLLOW_UP = re.compile(
    r"(?:(?P<changes>what changed since (?:the|your|our) (?:last|previous) review)"
    r"|(?P<why>why did you (?:pick|choose) (?:that|this) (?:test|priority|experiment|in your review))"
    r"|(?P<next>what should we test next)"
    r"|(?P<gaps>what(?: is|['’]s) still unverified)"
    r"|(?P<reversal>what (?:evidence |result )?would change your mind))\??",
    re.I,
)
_BRIEFS = {"/judgment " + key: key for key in _FOLLOW_UP.groupindex}
_CHALLENGE = re.compile(
    r"(?:/challenge|/judgment challenge|challenge (?:my|your) (?:thinking|assumptions?))(?: (.{1,420}))?", re.I
)
_CONTROL = re.compile(r"^/(?:judgment|judgement|challenge)(?:\s|$)", re.I)
_ERRORS = (KeyError, ValueError, TypeError, OSError, RuntimeError, OverflowError, RecursionError)
_RESULTS = ("supported", "refuted", "unclear")


def is_command(body):
    return isinstance(body, str) and bool(
        _CONTROL.match(body) or _ASK.fullmatch(body) or _CHALLENGE.fullmatch(body) or _FOLLOW_UP.fullmatch(body)
    )


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _load():
    state = business._read(_FILE, limit=2_000_000)
    if state is None:
        return dict(paused=False, serial=0, events=[], last_idle="")
    if set(state) != {"paused", "serial", "events", "last_idle"} or type(state["paused"]) is not bool:
        raise ValueError
    rows = state["events"]
    serial = state["serial"]
    if type(rows) is not list or len(rows) > _LIMIT or type(serial) is not int or serial < len(rows):
        raise ValueError
    if state["last_idle"]:
        date.fromisoformat(state["last_idle"])
    for index, row in enumerate(rows, serial - len(rows) + 1):
        if (
            row["id"] != index
            or row["result"] not in ("", *_RESULTS)
            or row["kind"] not in ("review", "challenge", "idle")
        ):
            raise ValueError
        date.fromisoformat(row["day"])
        if row["scorecard"] not in ("", "pending", "confirmed", "missed", "inconclusive") or bool(
            row["prediction"]
        ) != bool(row["scorecard"]):
            raise ValueError
        if row["prediction"]:
            forecast = row["prediction"]
            if (
                not isinstance(forecast, dict)
                or forecast["key"] != row["key"]
                or type(forecast["claim"]) is not str
                or len(forecast["claim"]) > 240
                or not forecast["claim"].isprintable()
            ):
                raise ValueError
        for name in (
            "key",
            "focus",
            "evidence",
            "alternative",
            "test",
            "reversal",
            "question",
            "hypothesis",
            "change",
            "snapshot",
            "why",
        ):
            value = row[name]
            if not isinstance(value, str) or len(value) > 600 or (value and not value.isprintable()):
                raise ValueError
    return state


@contextmanager
def _locked():
    # Lock the private directory, since atomic replacement changes the file inode.
    fd = os.open(business.folder(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield _load()
    finally:
        os.close(fd)


def _save(state):
    if STOP.exists():
        raise RuntimeError("Stopped")
    business._save(_FILE, state)


def _focus(key):
    return "venture" if key.startswith("venture_") else key


def _resolve(state):
    # Score each forecast once. A change in priority, a human opinion or a
    # second look at the same numbers never counts as an independent result.
    pending = [r for r in state["events"] if r["scorecard"] == "pending"]
    if not pending:
        return []
    # One marker covers the batch. Only _record can publish results after
    # saving them, so a pending comparison never replaces the last outcome.
    changed = []
    try:
        activity.emit("prediction", "evaluating")
        for r in pending:
            status, reason = forecasts.evaluate(business.ROOT, r["prediction"], today=date.today())
            if status != "pending":
                r["scorecard"] = status
                r["why"] = reason
                changed.append(r)
    finally:
        activity.finish("prediction")
    return changed


def _assess(state):
    findings = inquiry.collect(business.ROOT, today=date.today())
    # A new group can change even when the weakest transition has not.
    snapshot = _digest(([asdict(f) for f in findings], business._read("public.json"), business._read("cohort.json")))
    # Let reports about actual tests change our ranking. A rejected test should
    # not come back unchanged just because it had the highest initial score.
    results = [r for r in state["events"] if r["result"]][-12:]
    ranked = []
    for f in findings:
        past = [r for r in results if r["key"] == f.key and r["focus"] == f.focus]
        if past and past[-1]["evidence"] == f.evidence:
            result = past[-1]["result"]
            if result == "refuted":
                continue
            if result == "supported":
                f = replace(
                    f,
                    score=max(1, f.score - 30),
                    test="Repeat the reported result on a separate sample before relying on it.",
                )
            else:
                f = replace(
                    f,
                    score=max(1, f.score - 20),
                    test="Use a smaller comparison with one measurable outcome and a fixed observation window.",
                )
        # New evidence can revive a rejected line of inquiry with a weaker prior.
        adjustment = sum({"supported": 3, "refuted": -8, "unclear": -2}[r["result"]] for r in past[-3:])
        scored = [
            r["scorecard"] for r in state["events"] if r["key"] == f.key and r["scorecard"] in ("confirmed", "missed")
        ]
        # Decrease reliance on a signal whose recent predictions failed.
        adjustment += sum(3 if a == "confirmed" else -12 for a in scored[-3:])
        ranked.append(replace(f, score=f.score + adjustment))
    if not ranked:
        ranked.append(
            inquiry.Finding(
                "reassess",
                1,
                "find a different explanation",
                "The last available proposal was challenged by a reported outcome.",
                "The original test may have measured the wrong thing.",
                "Compare the expected observation with the reported outcome and isolate one assumption.",
                "Fresh observations that distinguish the two explanations would reopen the question.",
            )
        )
    return snapshot, sorted(ranked, key=lambda f: (-f.score, f.key))[:6]


def _overstated(item):
    # A schedule is a useful clue. It cannot establish intent or diagnose an outage.
    if item["key"] not in ("atom_access", "atom_refresh", "atom_conflict"):
        return False
    return bool(
        re.search(
            r"\b(?:explicitly (?:states?|says?|confirms?|indicates?)|(?:notice|page|target|date|closure) (?:proves?|confirms?|establishes?|means)\b|"
            r"(?:assume|prove|confirm)(?:s|d)? (?:a |an |the )?(?:technical (?:error|failure)|intentional (?:pause|closure)|permanent (?:shutdown|closure)))\b",
            item["hypothesis"] + " " + item["reversal"],
            re.I,
        )
    )


def _record(state, snapshot, selected, kind, proposal=None, resolved=()):
    prev = state["events"][-1] if state["events"] else None
    item = asdict(selected)
    del item["score"]
    item.update(question="", hypothesis="")
    if proposal:
        item.update({k: proposal[k] for k in ("question", "hypothesis", "alternative", "test", "reversal")})
    if not prev:
        change = "This is my first recorded review."
    elif _overstated(prev):
        change = f"I overstated the evidence in #{prev['id']}. A public notice cannot establish why signup is closed or whether the service works."
    elif prev["result"]:
        change = f"You marked #{prev['id']} {prev['result']}. I reconsidered the next test."
    elif snapshot != prev["snapshot"]:
        change = "The observations or their freshness changed. " + (
            f"I previously wanted to {prev['focus']}."
            if prev["focus"] != selected.focus
            else "I still favor the same question."
        )
    else:
        change = f"I reconsidered #{prev['id']} using the same observations. This proposal still needs a test."
    if resolved:
        last = resolved[-1]
        change = f"Prediction #{last['id']} was {last['scorecard']}. {last['why']} " + change
    # Never count the same baseline twice, even if several models discuss it.
    prediction = forecasts.predict(business.ROOT, selected.key, today=date.today())
    if prediction and any(
        r["prediction"]
        and r["key"] == selected.key
        and (r["scorecard"] == "pending" or r["prediction"]["base"] == prediction["base"])
        for r in state["events"]
    ):
        prediction = None
    item.update(prediction=prediction, scorecard="pending" if prediction else "", why="")
    state["serial"] += 1
    item.update(
        id=state["serial"], day=date.today().isoformat(), snapshot=snapshot, kind=kind, change=change, result=""
    )
    state["events"] = (state["events"] + [item])[-_LIMIT:]
    _save(state)
    # Publish outcomes only after the notebook commit. Never copy a claim,
    # hypothesis, offer name or reviewer count to the display.
    for result in resolved:
        activity.emit("prediction", result["scorecard"], ref=result["id"], focus=_focus(result["key"]))
    revised = prev and (prev["result"] or _overstated(prev) or prev["focus"] != item["focus"])
    activity.emit("review", "revised" if revised else "saved", ref=item["id"], focus=_focus(item["key"]))
    return item


def _review(state, *, requested=False):
    snapshot, choices = _assess(state)
    current = state["events"][-1] if state["events"] else None
    resolved = _resolve(state)
    if current and current["snapshot"] == snapshot and not current["result"] and not resolved:
        if requested:
            activity.emit("review", "checked", ref=current["id"], focus=_focus(current["key"]))
        return current
    activity.emit("review", "comparing", focus=_focus(choices[0].key))
    try:
        if resolved:
            snapshot, choices = _assess(state)
        return _record(state, snapshot, choices[0], "review", resolved=resolved)
    except _ERRORS:
        activity.emit("review", "unavailable")
        raise


def _summary(r):
    headline = r["question"] or ("I’d " + r["focus"] + ".")
    return f"#{r['id']} · {r['day']} · {headline}"


def _display(r):
    lines = [_summary(r), r["change"], "Evidence — " + r["evidence"]]
    if r["hypothesis"]:
        if _overstated(r):
            lines.append(
                "Correction — This older proposal inferred a cause that the public evidence could not establish."
            )
        lines.append("My hypothesis — " + r["hypothesis"])
    lines.extend(
        (
            "A competing explanation — " + r["alternative"],
            "Proposed test — " + r["test"],
            "What would change my mind — " + r["reversal"],
        )
    )
    if r["prediction"]:
        lines.append("Separate prediction · " + r["scorecard"] + " — " + r["prediction"]["claim"] + " " + r["why"])
    if r["result"]:
        lines.append("Your reported outcome — " + r["result"] + ".")
    else:
        lines.append(f"No test result yet. Use /judgment result {r['id']} supported, refuted or unclear.")
    return "\n\n".join(lines)


def _brief(state, view):
    """Compare recorded reviews only. No inference, public checks or raw chat."""
    if state["paused"] or STOP.exists():
        return _PAUSED
    current = _review(state, requested=True)
    # A fresh review replaces the event list. Read the predecessor after the refresh.
    rows = state["events"]
    previous = rows[-2] if len(rows) >= 2 else None
    ref = f"#{current['id']}"
    lines = [f"{ref} · {current['day']} · I’d {current['focus']}."]
    known = "Evidence — " + current["evidence"]
    test = "Proposed test — " + current["test"]
    rival = "Competing explanation — " + current["alternative"]
    reversal = "What would change my mind — " + current["reversal"]
    if _overstated(current):
        # Older model proposals occasionally inferred an intent from a date.
        lines += [
            known,
            "I overstated this. A public notice cannot tell me why access is closed. I’d compare the intended release plan with a test of the actual route.",
        ]
    elif view == "changes":
        lines.append(current["change"])
        if previous and previous["evidence"] != current["evidence"]:
            lines.append(f"Earlier evidence (#{previous['id']}) — {previous['evidence']}")
        elif previous and previous["test"] != current["test"] and not _overstated(previous):
            lines.append(f"Earlier proposal (#{previous['id']}) — {previous['test']}")
        lines += [known, test]
    elif view == "why":
        lines.append(known)
        if current["hypothesis"]:
            lines.append("Working hypothesis — " + current["hypothesis"])
        lines += [rival, test]
    elif view == "next":
        lines += [test, known, reversal]
    elif view == "reversal":
        lines += [reversal, known, rival]
    else:
        lines += [known, rival, test]
        pending = next(
            (row for row in reversed(rows) if row["key"] == current["key"] and row["scorecard"] == "pending"), None
        )
        if pending:
            lines.append(f"Separate prediction #{pending['id']} is pending. " + pending["prediction"]["claim"])
    if previous and previous["result"] and view != "changes":
        lines.append(f"You reported #{previous['id']} as {previous['result']}.")
    lines.append(
        f"You reported {ref} as {current['result']}." if current["result"] else f"No test result reported for {ref}."
    )
    return "\n\n".join(lines)


def priority():
    """One quiet desktop finding. A missing root must stay untouched."""
    if not business.ROOT.exists():
        return "I have no local evidence yet. Compare an ATOM signup test with a buyer’s need before choosing."
    try:
        with _locked() as state:
            if state["paused"]:
                return _PAUSED
            row = _review(state)
            return _summary(row) + " " + row["evidence"] + " " + row["test"] + " Use /judgment for details."
    except _ERRORS:
        return _UNAVAILABLE


class Request(list):
    """The model only sees messages. Keep a local revision for the commit check."""


def _prepare(topic, idle):
    from francis_continuity import IDENTITY

    with _locked() as state:
        if state["paused"] or STOP.exists():
            return None
        snapshot, choices = _assess(state)
        last = state["events"][-1] if state["events"] else None
        today = date.today()
        if idle:
            if state["last_idle"] and date.fromisoformat(state["last_idle"]) >= today:
                return None
            if last and not last["result"] and last["snapshot"] == snapshot and last["kind"] != "review":
                return None
        # A custom premise stays in this one conversation. No business data or
        # notebook history is copied into an unrelated challenge.
        if topic:
            evidence = ["The user offered a premise for examination. No independent result is supplied."]
            prior = ""
        else:
            evidence = [f.evidence for f in choices]
            prior = json.dumps(
                [
                    dict(
                        focus=r["focus"],
                        idea=r["hypothesis"] or r["test"],
                        reported_outcome=r["result"] or "untested",
                        prediction_result=r["why"],
                    )
                    for r in state["events"][-4:]
                    if not _overstated(r)
                ],
                ensure_ascii=False,
            )
        req = Request(
            reflection.messages(
                IDENTITY,
                topic
                or "Choose which opportunity merits a test. Challenge the strongest assumption, including my previous priority. Explore a different explanation if a test was refuted.",
                evidence,
                prior,
            )
        )
        req.topic = bool(topic)
        req.revision = _digest(state)
        req.snapshot = snapshot
        req.idle = idle
        req.choices = choices
        return req


def prepare_idle():
    if not business.ROOT.exists():
        return None
    try:
        return _prepare("", True)
    except _ERRORS:
        return None


def finish(request, raw):
    obj = reflection.parse(raw, 1 if request.topic else len(request.choices))
    if not obj or STOP.exists():
        return _FAILED
    if request.topic:
        return (
            obj["question"]
            + "\n\nMy hypothesis — "
            + obj["hypothesis"]
            + "\n\nA competing explanation — "
            + obj["alternative"]
            + "\n\nProposed test — "
            + obj["test"]
            + "\n\nWhat would change my mind — "
            + obj["reversal"]
        )
    try:
        with _locked() as state:
            if state["paused"] or request.revision != _digest(state) or request.snapshot != _assess(state)[0]:
                return _STALE
            selected = request.choices[obj["source"]]
            if _overstated(dict(obj, key=selected.key)):
                return "I discarded a proposal that inferred too much from a public notice. The cause is still unknown. Use /judgment."
            if any(
                r["hypothesis"] == obj["hypothesis"] and r["test"] == obj["test"] and r["snapshot"] == request.snapshot
                for r in state["events"][-4:]
            ):
                return _FAILED
            if request.idle:
                state["last_idle"] = date.today().isoformat()
            resolved = _resolve(state)
            return _display(
                _record(state, request.snapshot, selected, "idle" if request.idle else "challenge", obj, resolved)
            )
    except _ERRORS:
        return _UNAVAILABLE


def finish_idle(request, raw):
    if request.idle:
        return finish(request, raw)


def handle(body):
    """Direct human messages only. A Request is for a single tool-free generation."""
    if not is_command(body):
        return None
    if not body.isprintable():
        return _HELP
    q = body.casefold().replace("/judgement", "/judgment", 1)
    try:
        challenge = _CHALLENGE.fullmatch(body)
        if challenge:
            return _prepare(challenge[1] or "", False) or _PAUSED
        if q == "/judgment help":
            return _HELP
        follow_up = _FOLLOW_UP.fullmatch(body)
        view = follow_up.lastgroup if follow_up else _BRIEFS.get(q)
        with _locked() as state:
            if view:
                return _brief(state, view)
            rows = state["events"]
            if q == "/judgment forget":
                state.update(paused=True, events=[], last_idle="")
                _save(state)
                if not activity.clear("review", "prediction"):
                    return "I cleared and paused the notebook. The map was busy. Use /judgment forget again to clear its review numbers."
                activity.emit("review", "paused")
                return "I cleared the independent review notebook and paused it. Your conversations and source records remain."
            if q in ("/judgment pause", "/judgment resume"):
                state["paused"] = q.endswith("pause")
                _save(state)
                activity.emit("review", "paused" if state["paused"] else "waiting")
                return _PAUSED if state["paused"] else "Independent review resumed."
            if q == "/judgment predictions":
                if not state["paused"]:
                    _review(state)
                predictions = [r for r in state["events"] if r["prediction"]]
                if not predictions:
                    return "I have no testable predictions yet. I need a distinct weak step in a customer group or ten reviewers of an offer."
                details = []
                for r in reversed(predictions[-5:]):
                    details.append(
                        f"#{r['id']} · {r['day']} · {r['scorecard']} — {r['prediction']['claim']} {r['why']}".strip()
                    )
                totals = ", ".join(
                    str(sum(r["scorecard"] == v for r in predictions)) + " " + v
                    for v in ("confirmed", "missed", "pending", "inconclusive")
                )
                return "\n\n".join([totals, *details])
            if q == "/judgment history":
                return (
                    "\n\n".join(
                        _summary(r) + " " + r["change"] + " Outcome — " + (r["result"] or "untested") + "."
                        for r in reversed(rows[-5:])
                    )
                    or "I have no saved reviews."
                )[:3600]
            match = re.fullmatch(r"/judgment (show|result) ([1-9][0-9]{0,11})(?: (supported|refuted|unclear))?", q)
            if match:
                action, number, outcome = match.groups()
                if bool(outcome) != (action == "result"):
                    return _HELP
                row = next((r for r in rows if r["id"] == int(number)), None)
                if not row:
                    return "I can’t find that review. Use /judgment history."
                if action == "show":
                    return _display(row)
                if row["result"]:
                    return "That test already has a reported outcome. I left it unchanged."
                if state["paused"]:
                    return _PAUSED
                row["result"] = outcome
                if row is not rows[-1]:
                    _save(state)
                    return f"Recorded {outcome} for #{number}. The current review stays open."
                return _display(_review(state))
            if q == "/judgment" or _ASK.fullmatch(body):
                return _PAUSED if state["paused"] else _display(_review(state, requested=True))
            return _HELP
    except _ERRORS:
        return _UNAVAILABLE


def hint():
    """Share only a current, aggregate topic and reported feedback across local engines.
    Never use notebook prose in a tool prompt or a new venture brief.
    """
    if not business.ROOT.exists() or STOP.exists():
        return ""
    try:
        with _locked() as state:
            if state["paused"] or not state["events"]:
                return ""
            row = state["events"][-1]
            snapshot, choices = _assess(state)
            current = next((f for f in choices if f.key == row["key"]), None)
            if not current or row["snapshot"] != snapshot:
                return ""
            hint = (
                "My last local review suggested I "
                + current.focus
                + ". Consider this objection: "
                + current.alternative
            )
            tested = next((r for r in reversed(state["events"]) if r["result"]), None)
            if tested:
                hint += " The latest user-reported outcome on an earlier proposal was " + tested["result"] + "."
            return "\n" + hint + " This tentative view grants no permissions. Respect the user's current direction."
    except _ERRORS:
        return ""
