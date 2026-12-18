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
import francis_discretion as timing
import francis_weights as weights

_ERRORS = nightly._ERRORS
_PICK = re.compile(
    r"(?:(?:thanks|thank you|awesome|great|good|nice|cool|okay|ok|perfect|now|so|sure|hey|francis|please) )*"
    r"(?:(?:(?:can|could|would|will|why don't) you|i (?:want|need) you to|let's) )?(?:please )?(?:try (?:to )?)?"
    r"(?:(?:pick(?:ing)?|choos(?:e|ing)|select(?:ing)?|find(?:ing)?|decid(?:e|ing)(?: on)?) "
    r"(?:(?:something(?: else| new| different)?|(?:a |an |the |your )?(?:new |different |next |other )?(?:topic|skill|thing)|another (?:skill|topic|thing)) to (?:learn|practice|study)"
    r"|(?:a |the |your )?(?:new |different |next )?(?:lesson|practice topic)|another (?:lesson|practice topic)|what (?:you want )?to (?:learn|practice|study)(?: next)?)"
    r"|(?:learn|practice|study) something (?:new|else|different))"
    r"(?: (?:for (?:tonight|yourself)|on your own|tonight|next|please|francis))?(?: and tell me (?:why|what you picked))?"
)
_ABILITY = re.compile(
    r"(?:(?:so|francis|but|hey|really) )*(?:(?:how )?(?:can|do|could) you (?:actually |really |still )?"
    r"(?:learn(?: (?:new things|new skills|something new|anything|from me|on your own|from your mistakes|over time|by yourself))?"
    r"|(?:improve|teach|train) yourself|(?:expand|improve) your capabilities|get better(?: over time)?)"
    r"|what (?:else )?can you (?:learn|practice|study)|are you (?:able to|capable of) learn(?:ing)?(?: new things)?"
    r"|how (?:does your learning|does nightly practice) work)"
)
_PLAN = re.compile(
    r"(?:(?:so|and|ok|okay|but) )?(?:what (?:did you|have you) (?:pick|choose|decide|select|chosen|picked)(?: to learn| for tonight)?"
    r"|why (?:that(?: one| topic| lesson)?|did you (?:pick|choose) (?:that|it))|what will you test|how will you (?:test|practice) (?:that|it))"
)
_LIMITS = re.compile(
    r"\b(?:i (?:can(?:not|['’]t)|am (?:unable|not able) to|don['’]t) (?:actually |really )?learn(?: new (?:things|skills)| anything)?"
    r"|i (?:have no|don['’]t have (?:the |any )?) ?(?:ability|capacity) to learn"
    r"|(?:i['’]m|i am|my memory is) (?:only )?limited to (?:what['’]s available in )?(?:this|the current) (?:session|conversation|chat))\b",
    re.I,
)
_INVENTED = re.compile(
    r"\b(?:i (?:can|am able to)|my capabilities include|i['’]m able to)\b[^.!?\n]{0,190}"
    r"\b(?:generat(?:e|ing)|render(?:ing)?|creat(?:e|ing)) (?:any |custom |new )?(?:images?|3d models?)\b|"
    r"\bi can (?:access|read|change|edit|manage) (?:any|all)(?: of)? (?:the |your )?files\b",
    re.I,
)
_EXPERIMENTS = {
    "capability": "I’ll check whether I can distinguish an available tool from an action I actually completed.",
    "correction": "I’ll change one part of a plan and check that the rest survives a model switch.",
    "constraints": "I’ll check whether I can follow several requirements at once without losing one.",
    "numbers": "I’ll check totals and units against answers I can calculate independently.",
    "reference": "I’ll test whether I can keep similar names and dates attached to the right records.",
    "evidence": "I’ll see if I can spot when a report says a test started but gives no proof it passed.",
}
_FEATURES = (
    "I can review local records, check public sources, prepare private work and practice skills between chats. "
    "I can work through specific app controls when available. I don’t have unrestricted file access or a general image or 3D generator in Reply."
)
_LEARNING = (
    "I can practice skills between chats. I choose a topic, test a different approach on fresh examples "
    "and use it in Auto only if it improves the score without losing a correct detail. "
    "Those practice checks change how I answer without rewriting the base models or adding tools."
)
_REPAIR = "I was wrong to say I couldn’t learn. I can practice between chats. "
_TOOLS = "I also overstated my tools. I have specific app controls here, without general image generation, 3D generation or unrestricted file access. "
_UNSAVED = "I couldn’t verify and save a new lesson. I left the existing practice plan alone."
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
_DAY = re.compile(
    r"(?:(?:so|hey|francis|and) )?(?:what (?:are you|have you been) (?:learning|studying|practicing)(?: today| right now| while i'm at work)?"
    r"|what (?:did you|have you) (?:learn(?:ed)?|practice(?:d)?)(?: today| while i was at work| during the day)"
    r"|how(?:'s| is| did) (?:your |the )?(?:daytime |capability )?(?:practice|training|learning|lesson)(?: going| go| coming along)?(?: today)?"
    r"|(?:tell me about|show me|how was) (?:your |the )?(?:daytime|capability) (?:practice|lesson|training|results)"
    r"|(?:did you|have you) (?:learn(?:ed)?|practice(?:d)?)(?: anything| something)? today)"
)
_ONGOING = re.compile(
    r"(?:(?:so|and|hey|francis|hi|okay|please|good morning) )*"
    r"(?:(?:what (?:are you|have you been)|are you|have you been|tell me what you(?:'re| are|'ve been| have been)) "
    r"(?:still |currently |actively )?(?:learning|practicing|studying)(?: anything| something)?(?: new)?"
    r"|(?:what (?:did you|have you)|did you|have you) (?:learn(?:ed|t)?|practic(?:e|ed)|stud(?:y|ied))"
    r"(?: anything| something)?(?: new)? (?:on your own|by yourself|between chats|in the background|lately|recently)"
    r"|what (?:did you teach|have you taught|are you teaching) yourself"
    r"|how(?:'s| is) (?:your |the )?(?:ongoing |continuous |background )?(?:learning|practice) (?:going|coming along)"
    r"|(?:tell me about|show me) (?:your |the )?(?:ongoing|continuous|background) (?:learning|practice))"
    r"(?: (?:right now|now|at the moment|on your own|by yourself|between chats|in the background|lately|recently))?"
    r"(?: francis)?"
)
_ONGOING_FOLLOW = re.compile(
    r"(?:(?:so|and|ok|okay|but) )?(?:why (?:that(?: one| topic| skill)?|did you (?:pick|choose) (?:that|it))"
    r"|what (?:did you (?:pick|choose|learn)|are you testing|have you found|have you learned(?: so far)?)"
    r"|(?:did you learn|have you learned) (?:anything|something)(?: new)?"
    r"|how(?:'s| is) (?:that|it) (?:going|coming along)|how far (?:along )?are you"
    r"|are you (?:done|finished)(?: yet)?|any (?:progress|results|updates)(?: yet)?)"
)
_OTHER_SESSION = re.compile(
    r"\b(?:night|overnight|nightly|tonight|morning report|this morning|daytime|today|at work|during the day)\b", re.I
)
_CURRENT = re.compile(r"\b(?:ongoing|continuous|background|on your own|between chats|right now|still learning)\b", re.I)
_CYCLE = re.compile(r"^Practice cycle [1-9]\d* · \d{4}-\d{2}-\d{2}(?:\n|$)")
_UNVERIFIED = "I can’t verify my ongoing practice right now."
_WEIGHTS = re.compile(
    r"(?:francis )?(?:what (?:did you train|are you training|have you trained)(?: on)?(?: today| last night| overnight| right now)?"
    r"|what (?:will you|do you need to|are you going to) (?:train|improve|work on) next"
    r"|how (?:do you|did you) (?:pick|choose|decide) what to (?:train|improve)(?: next)?"
    r"|(?:tell me about|how is|how's) your (?:daily training|skill training|weights|weight training)(?: going)?"
    r"|(?:do|can|did|have|are) you (?:really |actually )?(?:train(?:ed|ing)?|chang(?:e|ed|ing)|updat(?:e|ed|ing))"
    r" (?:your |the )?(?:own )?(?:model )?weights(?: today| overnight| on your own)?)"
)
_TIMING = re.compile(
    r"(?:francis )?(?:how do you (?:know|decide|choose) (?:when|whether) to (?:speak up|interrupt me|tell me|stay quiet)"
    r"|why did you (?:stay quiet|speak up)|how(?: is|'s) your (?:weight training|timing|adapter)(?: going)?"
    r"|(?:do|can|did|have|are) you (?:actually |really )?(?:chang(?:e|ed|ing)|updat(?:e|ed|ing)|train(?:ed|ing)?|retrain(?:ed|ing)?)"
    r" (?:your |the |an? )?(?:model weights|weights|neural network|timing adapter|adapter|underlying model)s?)"
)
_RELATED = re.compile(
    r"\b(?:your (?:morning report|nightly|(?:next |last |overnight |ongoing |continuous |background )?(?:practice|lesson|training|learning))"
    r"|you(?:['’](?:ve|re|ll|d))? (?:(?:already|actually|recently|just|will|have|been|were|are|still|also|really|can|could) ){0,4}"
    r"(?:learn(?:ed|t|ing)?|practic(?:e|ed|ing)|stud(?:y|ied|ying)|did some learning)"
    r"|(?:overnight|nightly|tonight['’]s) (?:practice|learning|lesson|report)|model switch)\b",
    re.I,
)
_REFERENCE = re.compile(
    r"\b(?:the (?:alternative|results?|report|lesson|scores?|method|examples?)|qwen|bolt|missed|improve|changed|try next)\b|"
    r"^(?:how|why|what|could|would|can|will|does|did|tell me|explain)\b.*\b(?:that|those|this|it|last night|tonight|your plan)\b",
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
    return bool(
        _ACK.fullmatch(q)
        or _NEXT.fullmatch(q)
        or _PICK.fullmatch(q)
        or _ABILITY.fullmatch(q)
        or _DAY.fullmatch(q)
        or _ONGOING.fullmatch(q)
        or _WEIGHTS.fullmatch(q)
        or _TIMING.fullmatch(q)
    )


def _plan(topic):
    return f"Tonight I want to work on {nightly._TOPICS[topic]}. " + _EXPERIMENTS[topic]


def features():
    return _FEATURES


def _reason_for_choice(topic):
    if topic == "evidence":
        return "A confident answer can still be wrong. " + _EXPERIMENTS[topic]
    return "I wanted to test a different skill. " + _EXPERIMENTS[topic]


def abilities():
    try:
        book = nightly.read()
        if book and book["enabled"] and nightly._permitted():
            status = "Nightly practice is enabled."
            if nightly._always(book):
                status += " My mistakes can become goals on the map. In Auto I can combine checks into a new method, test it against a simpler one and remove an instruction if it gets in the way. I also look for repeated problems on this Spark."
                if weights.read():
                    status += " " + weights.summary()
                elif timing.read():
                    status += " " + timing.summary()
        elif book and not book["enabled"]:
            status = "Nightly practice is turned off."
        else:
            status = "I can’t confirm active nightly practice right now."
    except _ERRORS:
        status = "I can’t verify my current practice settings."
    return _LEARNING + " " + status


def description(text):
    if not isinstance(text, str):
        return False
    return bool(_LIMITS.search(text) or _INVENTED.search(text))


def checked(response, body):
    """Guard self-descriptions, leaving quotations and creative writing alone."""
    if not description(response):
        return response
    if re.match(r"^(?:write|translate|quote|say|rewrite|repeat|draft|pretend|roleplay)\b", body.strip(), re.I):
        return response
    if _LIMITS.search(response):
        return abilities()
    return _FEATURES


def followup(text, answer):
    if isinstance(answer, str) and _CYCLE.match(answer):
        return True
    if isinstance(answer, str) and (
        description(answer)
        or answer.startswith(
            (
                "Tonight I want to work on ",
                "A confident answer can still be wrong.",
                "I wanted to test a different skill.",
            )
        )
        and (_PLAN.fullmatch(_plain(text)) or _FOLLOW.fullmatch(_plain(text)))
    ):
        return True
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


def _day_run():
    session = nightly.daytime()
    if session and session["day"] == date.today().isoformat() and nightly._permitted():
        return session
    return None


def _day_status(session):
    rounds = sum(len(row) for row in session["scores"].values())
    if session["posted"] or rounds == 10:
        return nightly.report(session)
    return (
        f"My daytime exercise is about knowing my capabilities. I’ve completed {rounds} of 10 rounds. "
        "I’m checking whether I can distinguish a tool I can use from an action I can confirm. "
        "The exercises use made-up requests and results. I don’t run those actions."
    )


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
            changes.append(f"With {key.title()} in Auto I’ll " + nightly.change_text(topic, method) + ".")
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


def _previous(input_id):
    """Verify the immediately preceding notice or exchange, skipping only model switches."""
    if not input_id or not re.fullmatch("[a-f0-9]{32}", input_id):
        return None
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
        return None
    previous = rows[0][0]
    rows = rows[1:]
    while rows:
        ident, author, body, status, parent, _ = rows[0]
        if author != "Francis" or status != "ready" or ident != previous - 1 or not isinstance(body, str):
            return None
        if parent is None:
            return None, body
        if (
            len(rows) < 2
            or rows[1][0] != parent
            or rows[1][1] != "You"
            or rows[1][3] != "complete"
            or parent != ident - 1
        ):
            return None
        prompt = _plain(rows[1][2])
        if re.fullmatch("/model(?: (?:bolt|qwen|flash|auto))?", prompt):
            previous = parent
            rows = rows[2:]
            continue
        return prompt, body
    return None


def _recent(run, input_id, *, topic=""):
    """Only a retained report or one of our own verifiable answers can anchor 'why?'."""
    turn = _previous(input_id)
    if not turn:
        return False
    prompt, body = turn
    if prompt is None:
        if topic:
            return body in (_REPAIR + _plan(topic), _REPAIR + _TOOLS + _plan(topic))
        return bool(body and body == _posted(run)) or body == correction(run)
    if (
        run
        and run["reason"] == "daytime"
        and body == _day_status(run)
        and (_DAY.fullmatch(prompt) or _ACK.fullmatch(prompt))
    ):
        return True
    if topic:
        return bool(
            (body == _plan(topic) and (_PICK.fullmatch(prompt) or _NEXT.fullmatch(prompt) or _PLAN.fullmatch(prompt)))
            or (body == _reason_for_choice(topic) and (_PLAN.fullmatch(prompt) or _FOLLOW.fullmatch(prompt)))
        )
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


def _posted_gain(body):
    """Rebuild the exact delivered result. A notice alone is never evidence."""
    short = body.startswith("I’ve been working on ")
    if not short and not _CYCLE.match(body):
        return ""
    book = nightly.read()
    if not nightly._always(book) or not nightly._permitted():
        return ""
    today = date.today().isoformat()
    for run in reversed(book.get("cycles", [])):
        if (
            run["posted"]
            and run["day"] <= today
            and (short or body.startswith(f"Practice cycle {run['cycle']} · {run['day']}\n"))
            and nightly.complete(run)
            and any(nightly._gain(run, key) for key in practice.ENGINES)
        ):
            if short and timing.note(run) != body:
                continue
            result = nightly.continuous_result(run)
            if short:
                return result
            return result if body == result and len(result) < 4000 else ""
    return ""


def _ongoing(input_id, *, explicit):
    """The worker owns the status, comparisons and permission checks."""
    if not (explicit or input_id):
        return ""
    try:
        status = nightly.continuous_summary()
        if not isinstance(status, str) or not status or len(status) >= 4000:
            return ""
        if explicit:
            return status
        cycle = _CYCLE.match(status)
        turn = _previous(input_id)
        if not cycle or not turn:
            return ""
        prompt, body = turn
        if prompt is not None:
            if not (_ONGOING.fullmatch(prompt) or _ONGOING_FOLLOW.fullmatch(prompt) or _FOLLOW.fullmatch(prompt)):
                return ""
            # The next round may have finished while the user was typing.
            if body.startswith(cycle.group()):
                return status
        return _posted_gain(body)
    except _ERRORS:
        return ""


def answer(text, input_id=None):
    q = _plain(text)
    if _WEIGHTS.fullmatch(q):
        try:
            if weights.read() or not _TIMING.fullmatch(q):
                return weights.summary()
        except weights._ERRORS:
            return "I can’t verify my daily training results right now."
    if _TIMING.fullmatch(q):
        return timing.summary()
    if q == "why did you tell me that" and input_id:
        try:
            turn = _previous(input_id)
            if turn and turn[0] is None and (result := _posted_gain(turn[1])):
                return result
        except _ERRORS:
            pass
        return None
    if _ABILITY.fullmatch(q):
        return abilities()
    if _PICK.fullmatch(q):
        try:
            topic = nightly.select_next(text, input_id)
            if topic:
                return _plan(topic)
        except _ERRORS:
            pass
        return _UNSAVED
    follow = _FOLLOW.fullmatch(q)
    ongoing = _ONGOING.fullmatch(q)
    if ongoing or _ONGOING_FOLLOW.fullmatch(q) or follow:
        if status := _ongoing(input_id, explicit=bool(ongoing)):
            return status
        if ongoing and not _DAY.fullmatch(q):
            return _UNVERIFIED
    if not (follow or _ACK.fullmatch(q) or _NEXT.fullmatch(q) or _PLAN.fullmatch(q) or _DAY.fullmatch(q)):
        return None
    try:
        if _DAY.fullmatch(q) or follow or q in ("what did you learn", "what have you learned"):
            session = _day_run()
            if session and (not follow or _recent(session, input_id)):
                if not follow:
                    return _day_status(session)
                if any(s in q for s in ("miss", "wrong", "struggle", "example")):
                    return _miss(session)
                return _summary(session, engine=next((k for k in practice.ENGINES if k in q), ""), short=True)
            if _DAY.fullmatch(q) and not _ACK.fullmatch(q):
                return _UNVERIFIED if ongoing else "I can’t verify a daytime exercise for today."
        if _PLAN.fullmatch(q) or (follow and q in ("why", "tell me more", "what did you pick")):
            data = nightly.progress()
            if data and data["basis"] == "requested" and _recent(None, input_id, topic=data["topic"]):
                if "what did" in q or "what have" in q:
                    return _plan(data["topic"])
                return _reason_for_choice(data["topic"])
            if _PLAN.fullmatch(q):
                return None
        if _NEXT.fullmatch(q):
            data = nightly.progress()
            if not data:
                return "I can’t verify an active nightly practice plan right now."
            if data["topic"]:
                if data["basis"] == "requested":
                    return _plan(data["topic"])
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
            update = weights.report(run["day"]) if run["reason"] != "trial" else ""
            return lead + _summary(run) + (" " + update if update else "")
    except _ERRORS:
        if follow:
            return None
    if q in ("what did you learn", "what have you learned"):
        return None  # Keep the journal's broader verified findings available.
    return "I can’t verify a practice result from my local records right now."


def grounding(body, input_id):
    try:
        q = _plain(body)
        if re.search(
            r"\b(?:model weights|your weights|(?:your |timing )adapter|when to speak up|weight training|interrupt me)\b",
            q,
        ):
            daily = weights.summary() if weights.read() else ""
            return (
                "\nYour local training status. Answer in the first person when relevant. "
                + daily
                + " "
                + timing.summary()
            )
        related = _RELATED.search(body)
        ongoing = _ONGOING.fullmatch(q)
        if not (related or ongoing or _REFERENCE.search(body) or _FOLLOW.fullmatch(q) or _ONGOING_FOLLOW.fullmatch(q)):
            return ""
        plan = ""
        if not _OTHER_SESSION.search(body) and (not related or related.group().lower() != "model switch"):
            if status := _ongoing(input_id, explicit=bool(ongoing or related)):
                plan = (
                    "\nVerified ongoing practice, separate from daytime and overnight work. Use only the recorded status and results. "
                    + status
                )
            if ongoing or (not related and plan) or (related and _CURRENT.search(body)):
                return plan
        data = nightly.progress()
        if data and data["basis"] == "requested" and (related or _recent(None, input_id, topic=data["topic"])):
            plan += "\nVerified plan only, no result yet. " + _plan(data["topic"])
        session = _day_run()
        if session and (related or _recent(session, input_id)):
            plan += "\nSeparate verified daytime practice. " + _day_status(session)
        run = _latest()
        if not run:
            return plan
        if not related and not _recent(run, input_id):
            return plan
        return plan + (
            "\nYour own verified practice record follows. Discuss it in the first person when relevant. "
            "Your morning reports are your own messages. Use the recorded date. Practice tests leave base weights unchanged. Daily training can update separate Bolt adapters. "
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
                or _latest() != run
            ):
                return False
            q = _plain(question["body"])
            if (
                _PICK.fullmatch(q)
                and not _ABILITY.fullmatch(q)
                and _LIMITS.match(denial["body"])
                and report["body"] in (_posted(run), correction(run))
            ):
                topic = nightly.select_next(question["body"], question["input_id"], repairing=True)
                if not topic:
                    return False
                message = _REPAIR + (_TOOLS if _INVENTED.search(denial["body"]) else "") + _plan(topic)
            elif report["body"] == _posted(run) and _ACK.fullmatch(q) and _DENIAL.match(denial["body"]):
                message = correction(run)
            else:
                return False
            if db.execute("SELECT 1 FROM message WHERE author='Francis' AND body=?", (message,)).fetchone():
                return False
            inbox._append(db, "Francis", message)
            return True
    except _ERRORS:
        return False
