"""One journal for verified records, model hypotheses and bounded private work."""

import json
import os
import re
import signal
import sqlite3
import time

import francis_life_state as state
import francis_journal_work as work
import francis_models as models
import francis_nightly as nightly
import francis_practice as practice
import francis_private_model as pm
import francis_routes as routes
from francis_warm import STOP

_ERRORS = (*state._ERRORS, pm.PrivateUnavailable)
_COMMAND = re.compile(
    r"/(?:life|journal)(?: (start|pause|resume|journal|next|help|time|forget|system|goals|coach(?: on| off)?|timing(?: on| off)?|weights(?: on| off)?|tuning(?: on| off)?|work(?: on| off)?|archive|learning(?: forget| on| off| always| nights| goals)?))?[.!?]?",
    re.I,
)
_GOALS = re.compile(
    r"(?:(?:show me|what are|tell me about) (?:your |the )?(?:learning|practice|improvement|growth|self-improvement) goals"
    r"|what (?:goals (?:did you set|have you set) for yourself|are you (?:trying to improve|working on improving)(?: right now)?))[.!?]?",
    re.I,
)
_COACH = re.compile(
    r"(?:are you (?:using|working with|getting help from) codex|what did codex suggest|how is (?:the )?(?:codex )?coaching going)[.!?]?",
    re.I,
)
_SYSTEM = re.compile(
    r"(?:how(?:'s| is) (?:the |my |your )?(?:dgx(?: spark)?|spark)(?: doing| running)?"
    r"|what (?:can|could|would|did) you improve (?:on|in|about) (?:the |my |your )?(?:dgx(?: spark)?|spark|systems?)"
    r"|(?:did you find|have you found|do you see) anything to (?:fix|improve)(?: (?:on|in) (?:the |my |your )?(?:dgx(?: spark)?|spark|systems?))?"
    r"|(?:show me|what are) (?:your |the )?(?:dgx|system) (?:checks|review|findings))[.!?]?",
    re.I,
)
_ASK = re.compile(
    r"(?:what (?:have you learned|did you learn)(?: overnight| last night)?|"
    r"how (?:was|is) your day|what (?:did you do|have you done)(?: today| while i was away)?|"
    r"(?:show me|what(?:'s| is) in|tell me about) your (?:life|(?:life )?journal)|"
    r"what (?:time|day) is it (?:for you|on your review clock)|what are you considering)[.!?]?",
    re.I,
)
_HELP = (
    "Use /journal for records and proposed checks, /life time for both clocks, /life next for an early review "
    "of new evidence, /life pause or /life resume for background work, and /life forget to clear my proposals. "
    "Use /life work on for ATOM public reads, local evidence checks and private files, /life work off to stop those "
    "actions and /life work to see results. Use /life learning for verified lessons and preload timing. "
    "Use /life tuning to check the encrypted training archive. Use /life weights to see my daily skill training, /life weights on or off to control it and /life timing to check how I decide when to speak up. Use /life learning always for ongoing practice, /life learning nights for scheduled lessons only, /life learning off to pause, /life goals for practice goals, /life system for DGX checks and /life archive to verify the latest encrypted copy."
)
_ROLE = (
    "You are Francis, a local AI assistant in an Orb. Stay strictly within the supplied record. "
    "Help the owner make verified progress toward their aims. Prefer a useful check that could change a decision. "
    "This is an evidence review, never a roleplay. Use ordinary English. No invented people, events, "
    "causes, quantities, action claims, feelings or assumptions of success. No numbers, names, markup or tools. "
    "Use one short sentence per value, at most 160 characters. Return JSON only."
)


def watch_lock():
    return state.lock("watch.lock")


def paused():
    try:
        data = state.read()
        return not data or data["paused_at"] or STOP.exists()
    except _ERRORS:
        return True


def _ready(data):
    return bool(
        data
        and not data["paused_at"]
        and not STOP.exists()
        and not state.current(data)
        and state.clock.slot(data["start"], time.time()) > data["slot"]
    )


def due():
    try:
        data = state.read()
        return _ready(data) and bool(work.pending(data) or state.candidates(data))
    except _ERRORS:
        return False


def _generate(model, instruction, facts, fields, deadline):
    properties = {key: {"type": "string"} for key in fields}
    schema = dict(type="object", properties=properties, required=list(fields), additionalProperties=False)
    messages = [
        {"role": "system", "content": _ROLE + " " + instruction},
        {"role": "user", "content": json.dumps(facts, ensure_ascii=False, separators=(",", ":"))},
    ]
    remaining = deadline - time.monotonic()
    if remaining < 1:
        raise ValueError
    reply = model.generate(
        messages,
        max_tokens=320,
        temperature=0.25,
        timeout=remaining,
        response_format={"type": "json_object", "schema": schema},
    )
    (row,) = reply["choices"]
    message = row["message"]
    if (
        row.get("finish_reason") != "stop"
        or message.get("role") != "assistant"
        or any(message.get(key) for key in ("tool_calls", "function_call", "refusal"))
        or type(message.get("content")) is not str
        or len(message["content"]) > 3500
    ):
        raise ValueError
    answer = json.loads(message["content"])
    if (
        type(answer) is not dict
        or set(answer) != set(fields)
        or not all(state.valid_text(v) for v in answer.values())
        or any(re.search(r"[\d$%]", text) for text in answer.values())
    ):
        raise ValueError
    return {k: v.strip() for k, v in answer.items()}


def _interrupt(*_):
    raise SystemExit(1)


def _check(data, ticket, mode, deadline):
    if (
        data["turn"] != ticket
        or data["paused_at"]
        or STOP.exists()
        or models.read("mode") != mode
        or time.monotonic() >= deadline
    ):
        raise ValueError


def _prior_work(data, source):
    """Match the most recent retained check on this subject, without importing any report prose."""
    saved = [n for n in reversed(data["history"]) if n.get("work", {}).get("status") == "saved"]
    if not saved or source["kind"] not in state.sources._FACT:
        return None
    subjects = {}
    rows = state.sources._reviews(subjects=subjects)
    subject = subjects.get(source["key"])
    if not subject or source not in rows:
        return None
    related = {state.version(row): row for row in rows if row != source and subjects.get(row["key"]) == subject}
    for note in saved:
        row = related.get(note["source"])
        result = note["work"]
        if not row or not state.work_file(result):
            continue
        finding = _finding(row, result, source)
        if finding:
            return finding, note
    return None


def _finding(row, result, source):
    # Reconstruct only a fixed, narrowly scoped observation. Never send
    # identifiers, file names, proposals or user-controlled text to the model.
    observed = result["observed"]
    if result["artifact"].startswith("atom-access-"):
        old, new = work._NOTICE.search(row["fact"]), work._NOTICE.search(source["fact"])
        if not old or not new or old[1] != new[1]:
            return None
        if observed.startswith(f"The homepage still lists {old[1]} as closed."):
            finding = "The earlier public wording still indicated closure. Actual access was not tested."
        elif observed.startswith("The homepage did not confirm the previous closure."):
            finding = "A past wording check could not confirm closure. Actual access was not tested."
        else:
            return None
    elif result["artifact"].startswith("review-"):
        match = re.fullmatch(r"Local forecast comparison · (confirmed|missed|pending|inconclusive)\.", observed)
        if match:
            finding = "An earlier forecast comparison was " + match[1] + "."
        elif (
            settled := re.fullmatch(r"The retained forecast was marked (confirmed|missed|inconclusive)\.", observed)
        ) and row["outcome"].startswith(state.sources._FORECAST[settled[1]]):
            finding = "The recorded forecast was " + settled[1] + ". This was a review of the same sample."
        elif observed == "The current local records still identify the same subject.":
            finding = "A prior check still found the subject on the shortlist. The underlying test was unresolved."
        elif observed == "The earlier subject was absent from the current shortlist.":
            finding = "A prior check did not find the subject on the shortlist. Resolution was not established."
        else:
            return None
    else:
        return None
    return finding


def lessons(body=None):
    """A historical lesson is admissible only while the source and original work still agree."""
    if body is not None and not re.search(r"\bATOM\b", body, re.I):
        return []
    try:
        data = state.read()
        if not data or not data["work_enabled"] or data["paused_at"] or STOP.exists():
            return []
        saved = [n for n in reversed(data["history"]) if n.get("work", {}).get("status") == "saved"]
        if not saved:
            return []
        rows = {state.version(r): r for r in state.sources._reviews()}
        findings = []
        for note in saved:
            row = rows.get(note["source"])
            if not row or not state.work_file(note["work"]):
                continue
            subject = next((label for label in state.sources._TOPICS.values() if label in row["fact"]), None)
            if not subject or (body is not None and "ATOM" not in subject):
                continue
            if body is not None and not note["work"]["artifact"].startswith("atom-access-"):
                continue
            if lesson := _finding(row, note["work"], row):
                topic = work._NOTICE.search(row["fact"])
                title = "ATOM " + topic[1] if topic else subject
                if body is not None and topic and topic[1] != "signup" and topic[1] not in body.lower():
                    continue
                summary = title + " · " + lesson
                if summary not in findings:
                    findings.append(summary)
                if body is not None or len(findings) >= 3:
                    break
        return findings
    except _ERRORS:
        return []


def grounding(body):
    rows = lessons(body)
    previous = (
        ("\nEarlier verified work, historical only. Recheck before claiming any current status. " + " ".join(rows))
        if rows
        else ""
    )
    if isinstance(body, str) and re.search(
        r"\b(?:dgx|my spark|your system performance|your system checks)\b", body, re.I
    ):
        import francis_improvement

        previous += (
            "\nLast local review. Distinguish measured facts from proposed tests. Never infer a repair or a cause.\n"
            + francis_improvement.summary()
        )
    return previous


def _update(row, item):
    """Only code-defined observations can enter the owner's local Reply inbox."""
    finding = _finding(row, item, row)
    if not finding:
        if row["kind"] == "goal" and item["artifact"].startswith("goal-") and work.goals.worksheet(row):
            return "I saved a private first experiment with a success test. There’s no result yet."
        return ""
    if item["artifact"].startswith("atom-access-"):
        topic = work._NOTICE.search(row["fact"])[1]
        if item["observed"].startswith("The homepage still lists"):
            return f"I checked ATOM’s homepage. It still lists {topic} as closed. I couldn’t confirm why. I saved a private access brief."
        return f"I checked ATOM’s homepage. It didn’t confirm the earlier {topic} closure. Actual access is still unverified."
    subject = next((s for s in state.sources._TOPICS.values() if s in row["fact"]), "a private review")
    if state.sources._REPORT["refuted"] in row["outcome"]:
        return (
            f"I revisited {subject} because you reported that the test refuted the proposal. "
            "I saved a private brief. I’d test a competing explanation before trying the same approach again."
        )
    if "pending" in finding or "inconclusive" in finding:
        return ""
    if "missed" in finding:
        return (
            f"I revisited {subject}. The forecast missed. I saved a private brief. "
            "I’d check which original assumption changed before relying on it again."
        )
    return "I checked " + subject + ". " + finding


def announce():
    """Post new findings once, locally. Never answer an outstanding question or replay old work."""
    from francis_initiative import Initiative, _quiet
    from orb_message_store import OrbMessages

    try:
        data = state.read()
        if not data or not data["work_enabled"] or data["paused_at"] or STOP.exists() or state.current(data):
            return False
        saved = next((n for n in reversed(data["history"]) if n.get("work", {}).get("status") == "saved"), None)
        if not saved or data.get("announced") == saved["work"]["digest"]:
            return False
        item = saved["work"]
        path = state.work_file(item)
        now = time.time()
        if not path or not 0 <= now - path.stat().st_mtime < 86400:
            return False
        chat = state.sources.CHAT
        state.sources._snapshot(chat)
        settings = Initiative(chat.parent)
        prefs = settings.prefs
        if settings.error or not prefs.chat_context or prefs.muted or now < prefs.snoozed_until or _quiet(prefs, now):
            return False
        row = next((r for r in state.sources.read() if state.version(r) == saved["source"]), None)
        if not row or not (message := _update(row, item)):
            return False
        message += " Open Life journal on the map or ask me what I learned."
        inbox = OrbMessages(chat.parent.parent)
        if inbox.file != chat:
            return False
        with inbox._transaction() as db:
            if (
                inbox._open_question(db)
                or db.execute("SELECT 1 FROM message WHERE status='sending' LIMIT 1").fetchone()
            ):
                return False
            duplicate = db.execute(
                "SELECT 1 FROM message WHERE author='Francis' AND reply_to IS NULL AND body=? LIMIT 1", (message,)
            ).fetchone()
            with state.edit() as latest:
                if latest != data or STOP.exists() or not state.work_file(item):
                    raise ValueError
                if not duplicate:
                    inbox._append(db, "Francis", message)
                latest["announced"] = item["digest"]
        return not duplicate
    except (*_ERRORS, sqlite3.Error, RuntimeError):
        return False


def _same(left, right):
    return re.findall(r"\w+", left.casefold()) == re.findall(r"\w+", right.casefold())


def _perform(ticket, mode, deadline, source):
    evidence = dict(verified_completed_work=source["fact"], purpose=work.intent(source))
    if source["outcome"]:
        evidence["subsequent_outcome"] = source["outcome"]
    if "The public notice listed" in source["fact"]:
        evidence["limit"] = (
            "The notice describes a public route. Its purpose and actual availability remain unknown. "
            "Consider how to tell an intentional restriction from a problem with the public route."
        )
    with pm.PrivateModel(ticket["engine"], deadline) as model:
        with state.edit() as data:
            _check(data, ticket, mode, deadline)
            prior = _prior_work(data, source)
            if prior:
                evidence["prior_verified_work"] = prior[0]
                evidence["scope"] = "This is historical context only. Seek an independent signal beyond that check."
            ticket = data["turn"] = dict(ticket, phase="choosing")
        question = _generate(
            model,
            "The recorded work is complete. Consider what it cannot tell us about the subject. "
            "Never speculate about missing records or whether the work happened. In field possibility ask a conditional "
            "question starting with Could, Would, Might or What if. End it with a question mark.",
            evidence,
            ("possibility",),
            deadline,
        )["possibility"]
        if not re.fullmatch(r"(?:Could|Would|Might|What if) [^?]+\?", question, re.I) or re.search(
            r"\b(?:review|record|log|timestamp|completion|incomplete|completed|recorded)\b", question, re.I
        ):
            raise ValueError
        with state.edit() as data:
            _check(data, ticket, mode, deadline)
            if prior and (_same(question, prior[1]["possibility"]) or _prior_work(data, source) != prior):
                raise ValueError
            ticket = data["turn"] = dict(ticket, phase="reflecting")
        check = _generate(
            model,
            "In field check suggest one observation that could distinguish alternatives. "
            "Do not assume any logs, documents, people, databases or tools exist. Begin with "
            "Compare, Check, Inspect, Review, Verify or Look for. Do not imply the check happened.",
            dict(evidence, open_question=question),
            ("check",),
            deadline,
        )["check"]
        if not re.match(r"(?:Compare|Check|Inspect|Review|Verify|Look for) ", check, re.I) or re.search(
            r"\b(?:logs?|databases?|timestamps?|analytics|completion marker)\b", check, re.I
        ):
            raise ValueError
    with state.edit() as data:
        _check(data, ticket, mode, deadline)
        if source not in state.candidates(data) or (
            prior and (_same(check, prior[1]["check"]) or _prior_work(data, source) != prior)
        ):
            raise ValueError
        now = time.time()
        entry = dict(source=state.version(source), engine=ticket["engine"], at=now, possibility=question, check=check)
        data.update(
            history=(data["history"] + [entry])[-state.HISTORY :], slot=state.clock.slot(data["start"], now), turn=None
        )


def step():
    """Called once by the isolated child. Never save a partial review."""
    if not due():
        return False
    prior = signal.signal(signal.SIGTERM, _interrupt)
    ticket = None
    try:
        data = state.read()
        if not _ready(data):
            return False
        row = work.pending(data)
        source = min(state.candidates(data), key=work.priority, default=None)
        if row and (source is None or work.priority(row) <= work.priority(source)):
            return work.run(row)
        mode = models.read("mode")
        key = "qwen" if mode == "auto" else mode
        if key not in pm.MIN_MIB or pm._available() < pm.MIN_MIB[key] + 12288:
            return work.run(row) if row else False
        with state.edit() as data:
            if not _ready(data) or not source or source != min(state.candidates(data), key=work.priority, default=None):
                raise ValueError
            pid = os.getpid()
            ticket = data["turn"] = dict(
                pid=pid,
                start=state._started(pid),
                at=time.time(),
                phase="preparing",
                engine=key,
                source=state.version(source),
            )
        deadline = time.monotonic() + 110
        _perform(ticket, mode, deadline, source)
        ticket = None
        if time.monotonic() + 9 < deadline and work.pending(state.read()) == source:
            work.run(source)
        return True
    except _ERRORS:
        return False
    finally:
        signal.signal(signal.SIGTERM, prior)
        if ticket:
            try:
                with state.edit() as data:
                    if not data["turn"] or data["turn"]["pid"] != ticket["pid"] or data["turn"]["at"] != ticket["at"]:
                        raise ValueError
                    data["turn"] = None
            except _ERRORS:
                pass


def is_command(text):
    return isinstance(text, str) and bool(
        re.match(r"^/(?:life|journal)(?:\s|$)", text, re.I)
        or _COMMAND.fullmatch(text)
        or _ASK.fullmatch(text)
        or _SYSTEM.fullmatch(text)
        or _GOALS.fullmatch(text)
        or _COACH.fullmatch(text)
    )


def private_turn(text, answer=None):
    import francis_learning_reply as learning

    return (
        is_command(text)
        or learning.direct(text)
        or learning.followup(text, answer)
        or bool(isinstance(text, str) and re.search(r"\byour simulated (?:life|day)\b", text, re.I))
    )


def _entry(row):
    parts = [f"Recorded · {row['date']}", row["fact"]]
    if row["outcome"]:
        parts.append(row["outcome"])
    if row["possibility"]:
        parts.extend(
            (
                f"Why · {work.intent(row)}",
                f"What if · {row['reviewed']}",
                row["possibility"],
                f"Proposed check · {row['check']}",
            )
        )
    if item := row.get("work"):
        parts.extend((f"Work · {item['when']} · {item['status']}", item["plan"], "Expected · " + item["expected"]))
        for key, label in (("observed", "Observed"), ("verdict", "Finding"), ("next", "Next step")):
            if item[key]:
                parts.append(f"{label} · {item[key]}")
        if item["artifact"]:
            parts.append("Saved privately · " + str(state.ROOT / "work" / item["artifact"]))
    return "\n".join(parts)


def handle(text):
    if not is_command(text):
        return None
    request = _COMMAND.fullmatch(text)
    if (request and request[1] and request[1].lower() in ("goals", "learning goals")) or _GOALS.fullmatch(text):
        return nightly.goal_summary()
    if not request and not _ASK.fullmatch(text) and not _SYSTEM.fullmatch(text) and not _COACH.fullmatch(text):
        return _HELP
    command = request[1].lower() if request and request[1] else "show"
    try:
        if command.startswith("tuning"):
            import francis_tuning as tuning

            if command != "tuning" and not tuning.configure(command == "tuning on"):
                return "I need daily training and permission for private work first."
            return tuning.status()
        if command.startswith("weights"):
            import francis_weights

            if command != "weights" and not francis_weights.configure(command == "weights on"):
                return "I need ongoing practice and permission for private work first."
            return francis_weights.summary()
        if command.startswith("timing"):
            import francis_discretion

            if command != "timing" and not francis_discretion.configure(command == "timing on"):
                return "I need ongoing practice and permission for private work first."
            return francis_discretion.summary()
        if command.startswith("coach") or _COACH.fullmatch(text):
            if command == "coach off":
                if nightly.coach.enable(False):
                    return "I stopped new coaching requests and cleared the queue. Any comparison already underway finishes under its original rules."
                return "No coaching session is enabled."
            if command == "coach on" and not nightly.coach.enable(True):
                return "Enable ongoing practice first with /life learning always."
            return nightly.coach.summary()
        if command == "help":
            return _HELP
        if command == "archive":
            return work.archive.summary()
        if command == "system" or _SYSTEM.fullmatch(text):
            import francis_improvement

            return francis_improvement.summary()
        if command.startswith("learning") or "learn" in text.lower():
            if command in ("learning always", "learning nights"):
                always = command == "learning always"
                if not nightly.set_continuous(always):
                    return "Enable practice with /life learning on first."
                return (
                    "I’ll check my systems and practice between chats while the Orb is running."
                    if always
                    else "I stopped ongoing checks and practice. Scheduled lessons remain enabled."
                )
            if command in ("learning on", "learning off"):
                nightly.configure(command == "learning on")
                if command == "learning off":
                    return "I paused nightly learning, ongoing practice and system checks. I kept the verified results."
                return "Nightly practice is enabled for the next day. It needs the local timer, private work and Auto mode."
            if command == "learning forget":
                removed = nightly.forget()
                cleared = practice.forget()
                return routes.forget() + (
                    " I cleared the practice records and stopped nightly learning." if removed or cleared else ""
                )
            lesson = nightly.summary() or practice.summary()
            if re.search(r"\b(?:overnight|last night)\b", text, re.I):
                return lesson or "I have no overnight lesson on record."
            return "\n".join(filter(None, [lesson, routes.summary(), *lessons()]))
        if command != "start" and not state.read():
            return "My journal is not running. Use /life start to enable reviews of recorded work."
        if command in ("pause", "resume", "start", "next", "forget", "work on", "work off"):
            with state.edit() as data:
                if command == "forget":
                    state.set_paused(data, True)
                    data.update(history=[], slot=-1, turn=None, work_enabled=False)
                    return "I cleared my proposals and paused reviews. Original records and saved private files remain."
                if command in ("work on", "work off"):
                    if command == "work on" and not data["work_enabled"]:
                        data["slot"] = -1
                    data["work_enabled"] = command == "work on"
                    if not data["work_enabled"] and data["turn"] and data["turn"]["phase"] in state.WORK_PHASES:
                        data["turn"] = None
                elif command == "next":
                    if data["paused_at"]:
                        return "My reviews are paused. Use /life resume first."
                    if state.current(data):
                        return "I’m already reviewing a record."
                    if not (work.pending(data) or state.candidates(data)):
                        return "I don’t have new evidence to review."
                    data["slot"] = -1
                else:
                    state.set_paused(data, command == "pause")
        view = state.view(fresh=True)
        if not view:
            raise ValueError
        title = (
            f"Life journal · {view['phase']}\nLocal time · {view['local_time']}\n"
            f"Review clock · Day {view['sim_day']} · {view['sim_time']} at 7×\n"
            "One real day covers a week of review time. Real events keep their local dates."
        )
        if command == "time":
            return title
        title += "\nPrivate work · " + ("enabled" if view["work_enabled"] else "off")
        pages = [title]
        if "while i was away" in text.lower():
            pages.append("I don’t know when you left. These are the retained records I can verify.")
        for row in view["entries"]:
            if command == "work" and not row.get("work"):
                continue
            if ("today" in text.lower() or "your day" in text.lower()) and row["date"] != time.strftime("%Y-%m-%d"):
                continue
            page = _entry(row)
            if sum(len(p) + 2 for p in pages) + len(page) > 3800:
                break
            pages.append(page)
        if len(pages) == 1:
            pages.append(
                "No verified work to show yet." if command == "work" else "I can’t verify any retained records yet."
            )
        return "\n\n".join(pages)
    except _ERRORS:
        return "I can’t verify my journal right now."
