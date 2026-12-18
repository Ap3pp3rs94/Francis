"""Speak from the same private practice results as the morning report.

Never read free-form standalone posts into a model prompt. A short follow-up
inherits its subject only from the immediately preceding verified exchange.
"""

from contextlib import closing
from datetime import date
import re
import sqlite3
import time

import francis_initiative as initiative
import francis_nightly as nightly
import francis_practice as practice
import francis_practice_cases as cases

_ERRORS = nightly._ERRORS
_ACK = re.compile(
    r"(?:(?:good morning|morning|hi|hello|hey|wow|nice|great|so|well done|thanks|thank you|francis|so far so good|pretty good|i'm good|i am good|all good) )*"
    r"(?:(?:i (?:can )?(?:see|saw|noticed|hear|heard)|looks like|it seems|sounds like|i'm glad|glad) (?:that )?)?"
    r"(?:(?:you(?:'ve)? (?:did|done|got|have done) (?:some |a little |your |a bit of )?(?:learning|practice|studying)(?: in)?"
    r"|you (?:had|completed|finished) (?:a |your )?(?:lesson|practice|training|overnight practice)"
    r"|you(?:'ve)? (?:learned|learnt|practiced|studied)(?: something| a lot)?|you (?:were|have been) (?:learning|practicing|studying)"
    r"|(?:did you|have you) (?:learn(?:ed)?(?: anything| something)?|practice|study|do (?:some |any )?(?:learning|practice))"
    r"|(?:do|can) you (?:recall|remember) (?:learning|practicing|studying|what you (?:learned|practiced|studied)|your (?:practice|lesson|report))(?: anything| something)?"
    r"|(?:what did you|what have you) (?:learn(?:ed)?|practice|study)|how (?:did|was) (?:your |the )?(?:practice|lesson|learning|training)(?: go)?"
    r"|(?:tell me about|i (?:read|saw)) (?:the |your )?(?:overnight |morning |nightly )?(?:practice|lesson|learning|report))"
    r"(?: (?:last night|overnight|today|this morning|while i (?:was asleep|slept)))?)(?: francis)?"
)
_FOLLOW = re.compile(
    r"(?:(?:so|and|ok|okay|but|then) )?(?:what (?:did you|was it that you) (?:miss|get wrong|struggle with|change|keep|find out|try|test)"
    r"|(?:did|does) (?:it|that|the change) (?:work|help|improve|make a difference)|did you (?:change anything|improve|get better)"
    r"|(?:which|what) model(?: did (?:better|best|you use)| won)?|how (?:did|about) (?:qwen|bolt)(?: do)?"
    r"|what about (?:qwen|bolt)|what (?:changed|worked|went wrong|was the result|were the scores|were the results)"
    r"|why(?: not| did you keep (?:it|the (?:original|old) (?:method|approach)))?|tell me more|give me an example|what else)"
)
_NEXT = re.compile(
    r"(?:what (?:will you|are you (?:going to|planning to)|do you need to) (?:learn|practice|study)(?: next| tonight)?|what are you (?:learning|practicing|studying) tonight|where are you struggling|what are you struggling with)"
)
_RELATED = re.compile(
    r"\b(?:your (?:morning report|nightly|practice|lesson|training|learning)|you (?:learn|learned|learnt|practiced|studied|did some learning)|overnight (?:practice|learning|report)|model switch|your practice results)\b",
    re.I,
)
_REFERENCE = re.compile(
    r"\b(?:the (?:alternative|results?|report|lesson|scores?|method|examples?)|qwen|bolt|missed|improve|changed|try next)\b|"
    r"^(?:how|why|what|could|would|can|will|does|did|tell me|explain)\b.*\b(?:that|those|this|it|last night)\b",
    re.I,
)
_OLDER = "I can’t confirm a new result for last night. My latest verified record is older. "
_DENIAL = re.compile(
    r"^(?:(?:good morning|no|sorry)[!,.\s]+)?(?:i have no (?:memory|record) of learning|"
    r"i don['’]t have (?:any |a )?(?:memory|record) of learning|"
    r"i don['’]t (?:remember|recall) (?:learning|anything (?:from |about )?(?:last night|overnight|the lesson)))\b",
    re.I,
)


def _plain(text):
    if type(text) is not str or len(text) > 240 or any(not (c.isprintable() or c.isspace()) for c in text):
        return ""
    return " ".join(re.sub("[.,!?…—]", " ", text.lower().replace("’", "'")).split())


def direct(text):
    q = _plain(text)
    return bool(_ACK.fullmatch(q) or _NEXT.fullmatch(q))


def followup(text, answer):
    return bool(
        _FOLLOW.fullmatch(_plain(text))
        and isinstance(answer, str)
        and answer.startswith(
            (
                "In the first round I missed",
                "I practiced ",
                "I tested whether ",
                "I missed a detail with ",
                "I have no recorded miss",
                "I got every detail right",
                "My practice topic was",
                "There’s no completed baseline",
            )
        )
    )


def _latest():
    book = nightly.read()
    if (book and not book["enabled"]) or not nightly._permitted():
        return None
    today = date.today().isoformat()
    run = next((r for r in reversed(book["history"]) if r["day"] <= today), None) if book else None
    trial = practice.read()
    if trial and trial["day"] <= today and (not run or trial["day"] > run["day"]):
        return dict(trial, topic="correction", reason="trial", prior={k: "" for k in practice.ENGINES})
    return run


def _posted(run):
    if not run["posted"]:
        return ""
    return practice.report(run) if run["reason"] == "trial" else nightly.report(run)


def _miss(run):
    if not any("base" in scores for scores in run["scores"].values()):
        return "There’s no completed baseline to compare yet."
    if run["reason"] != "trial":
        return nightly._example(run)
    bits = [scores.get("base", "") for scores in run["scores"].values()]
    for both in (True, False):
        for i in range(12):
            missed = [len(b) > i and b[i] == "0" for b in bits]
            if all(missed) if both else any(missed):
                what = "the detail that was supposed to stay the same" if i % 2 else "the correction"
                who = " with both models" if both else ""
                return f"In the first round I missed {what}{who}. " + cases.CASES[i // 2].example
    return "I have no recorded miss in the completed first rounds."


def _summary(run, *, engine="", short=False):
    topic = run["topic"]
    aim = "changing one detail without losing the others" if topic == "correction" else nightly._TOPICS[topic]
    parts = [f"I practiced {aim} on {run['day']}."]
    if run["reason"] == "trial" and run["day"] == date.today().isoformat():
        parts = [
            "I tested whether I could follow a correction across a model switch without losing the details that stayed the same."
        ]
    results = []
    changes = []
    for key in practice.ENGINES:
        if engine and engine != key:
            continue
        scores = run["scores"][key]
        if "transfer" not in scores:
            continue
        before, after = (scores[k].count("1") for k in ("check", "transfer"))
        results.append(
            f"With {key.title()}, my usual method got {before}/12 and the alternative got {after}/12"
            if before != after
            else f"With {key.title()}, both methods got {before}/12"
        )
        if method := nightly._gain(run, key):
            changes.append(f"With {key.title()} in Auto I’ll " + nightly._CHANGES[topic][int(method == "source")] + ".")
    if not results:
        return f"My practice topic was {aim} on {run['day']}. I don’t have a finished comparison yet."
    parts.append("I compared both methods on fresh examples. " + ". ".join(results) + ".")
    if changes:
        parts.extend(changes)
    else:
        parts.append(
            "I kept my existing approach. The new method had to improve the score and preserve every detail I’d already gotten right."
        )
    if not engine and len(results) < 2:
        parts.append("The other comparison is incomplete.")
    if not short and any("0" in s.get("base", "") for s in run["scores"].values()):
        parts.insert(1, _miss(run))
    return " ".join(parts)


def _recent(run, input_id):
    """Only a retained report or one of our own verifiable answers can anchor 'why?'."""
    if not input_id or not re.fullmatch("[a-f0-9]{32}", input_id):
        return False
    path = nightly.state.sources.CHAT
    before = nightly.state.sources._snapshot(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        rows = db.execute(
            "SELECT id,author,body,status,reply_to,input_id FROM message ORDER BY id DESC LIMIT 15"
        ).fetchall()
    if (
        not rows
        or rows[0][1] != "You"
        or rows[0][3:] != ("sending", None, input_id)
        or nightly.state.sources._snapshot(path) != before
    ):
        return False
    previous = rows[0][0]
    rows = rows[1:]
    while rows:
        ident, author, body, status, parent, _ = rows[0]
        if author != "Francis" or status != "ready" or ident != previous - 1:
            return False
        if parent is None:
            return bool(body and body == _posted(run)) or body == correction(run)
        if (
            len(rows) < 2
            or rows[1][0] != parent
            or rows[1][1] != "You"
            or rows[1][3] != "complete"
            or parent != ident - 1
        ):
            return False
        prompt = _plain(rows[1][2])
        if re.fullmatch("/model(?: (?:bolt|qwen|flash|auto))?", prompt):
            previous = parent
            rows = rows[2:]
            continue
        if body in {
            _summary(run),
            "Good morning. " + _summary(run),
            _OLDER + _summary(run),
            _summary(run, short=True),
            _miss(run),
            *(_summary(run, engine=k, short=True) for k in practice.ENGINES),
        }:
            return bool(_ACK.fullmatch(prompt) or _FOLLOW.fullmatch(prompt))
        return False
    return False


def answer(text, input_id=None):
    q = _plain(text)
    follow = _FOLLOW.fullmatch(q)
    if not (follow or _ACK.fullmatch(q) or _NEXT.fullmatch(q)):
        return None
    try:
        if _NEXT.fullmatch(q):
            data = nightly.progress()
            if not data:
                return "I can’t verify an active nightly practice plan right now."
            if data["topic"]:
                return (
                    data["reason"]
                    + " My leading candidate for tonight is "
                    + data["label"]
                    + ". I’ll check again when practice starts."
                )
            if data["limited"]:
                return "Some records are unavailable. I can’t identify a clear difficulty yet."
            return "I haven’t found a clear difficulty today. I’ll check for one before picking a lesson."
        run = _latest()
        if follow:
            if not run or not _recent(run, input_id):
                return None
            if any(s in q for s in ("miss", "wrong", "struggle", "example")):
                return _miss(run)
            return _summary(run, engine=next((k for k in practice.ENGINES if k in q), ""), short=True)
        if run:
            lead = "Good morning. " if "morning" in q and not q.endswith("this morning") else ""
            if run["day"] != date.today().isoformat() and ("last night" in q or "overnight" in q):
                lead = _OLDER
            return lead + _summary(run)
    except _ERRORS:
        if follow:
            return None
    if q in ("what did you learn", "what have you learned"):
        return None  # Keep the journal's broader verified findings available.
    return "I can’t verify a practice result from my local records right now."


def grounding(body, input_id):
    try:
        related = _RELATED.search(body)
        if not related and not (_REFERENCE.search(body) or _FOLLOW.fullmatch(_plain(body))):
            return ""
        run = _latest()
        if not run:
            return ""
        if not related and not _recent(run, input_id):
            return ""
        return (
            "\nYour own verified practice record follows. Discuss it in the first person when relevant. "
            "Your morning reports are your own messages. Use the recorded date. Practice tests do not change model weights. "
            + _summary(run)
        )
    except _ERRORS:
        return ""


def correction(run):
    return "I was wrong when I said I had no record of that lesson. I checked my practice results. " + _summary(run)


def reconcile():
    """Only correct the latest exchange, with the posted result still in the nearby conversation."""
    from orb_message_store import OrbMessages

    try:
        run = _latest()
        if (
            not run
            or not run["posted"]
            or run["day"] != date.today().isoformat()
            or not any("base" in s for s in run["scores"].values())
        ):
            return False
        path = nightly.state.sources.CHAT
        nightly.state.sources._snapshot(path)
        prefs = initiative.Initiative(path.parent).prefs
        if initiative._quiet(prefs, time.time()):
            return False
        inbox = OrbMessages(path.parent.parent)
        if inbox.file != path:
            return False
        with inbox._transaction() as db:
            rows = db.execute("SELECT * FROM message ORDER BY id DESC LIMIT 15").fetchall()
            if (
                len(rows) < 3
                or inbox._open_question(db)
                or db.execute("SELECT 1 FROM message WHERE status='sending'").fetchone()
            ):
                return False
            denial, question = rows[:2]
            # A greeting or model switch may intervene. Never cross a deleted
            # exchange, a pending turn or a different standalone notice.
            report = None
            for i in range(2, len(rows), 2):
                item = rows[i]
                if item["author"] != "Francis" or item["status"] != "ready" or item["id"] != denial["id"] - i:
                    return False
                if item["reply_to"] is None:
                    report = item
                    break
                if i + 1 >= len(rows):
                    return False
                prior = rows[i + 1]
                if (
                    prior["author"] != "You"
                    or prior["status"] != "complete"
                    or prior["reply_to"] is not None
                    or prior["id"] != item["reply_to"]
                    or prior["id"] != item["id"] - 1
                ):
                    return False
            if (
                denial["author"] != "Francis"
                or denial["status"] != "ready"
                or denial["reply_to"] != question["id"]
                or question["status"] != "complete"
                or question["author"] != "You"
                or question["reply_to"] is not None
                or report is None
                or report["body"] != _posted(run)
                or not _ACK.fullmatch(_plain(question["body"]))
                or not _DENIAL.match(denial["body"])
                or _latest() != run
            ):
                return False
            message = correction(run)
            if db.execute("SELECT 1 FROM message WHERE author='Francis' AND body=?", (message,)).fetchone():
                return False
            inbox._append(db, "Francis", message)
            return True
    except _ERRORS:
        return False
