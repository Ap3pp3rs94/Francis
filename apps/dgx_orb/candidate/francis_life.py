"""One journal for real Orb records and conditional questions. Reviews have no tools."""

import json
import os
import re
import signal
import time

import francis_life_state as state
import francis_models as models
import francis_private_model as pm
from francis_warm import STOP

_ERRORS = (*state._ERRORS, pm.PrivateUnavailable)
_COMMAND = re.compile(r"/(?:life|journal)(?: (start|pause|resume|journal|next|help|forget|time))?[.!?]?", re.I)
_ASK = re.compile(
    r"(?:how (?:was|is) your day|what (?:did you do|have you done)(?: today| while i was away)?|"
    r"(?:show me|what(?:'s| is) in|tell me about) your (?:life|(?:life )?journal)|"
    r"what (?:time|day) is it (?:for you|on your review clock)|what are you considering)[.!?]?",
    re.I,
)
_HELP = (
    "Use /journal for records and proposed checks, /life time for both clocks, /life next for an early review "
    "of new evidence, /life pause or /life resume for background reviews, and /life forget to clear my proposals."
)
_ROLE = (
    "You are Francis, a local AI assistant in an Orb. Stay strictly within the supplied record. "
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
        return _ready(data) and bool(state.candidates(data))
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


def _perform(ticket, mode, deadline, source):
    evidence = dict(verified_completed_work=source["fact"])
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
        if source not in state.candidates(data):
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
        mode = models.read("mode")
        key = "qwen" if mode == "auto" else mode
        if key not in pm.MIN_MIB or pm._available() < pm.MIN_MIB[key] + 12288:
            return False
        with state.edit() as data:
            if not _ready(data):
                raise ValueError
            pid = os.getpid()
            ticket = data["turn"] = dict(
                pid=pid, start=state._started(pid), at=time.time(), phase="preparing", engine=key
            )
            source = next(iter(state.candidates(data)), None)
            if source is None:
                raise ValueError
        _perform(ticket, mode, time.monotonic() + 110, source)
        ticket = None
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
        re.match(r"^/(?:life|journal)(?:\s|$)", text, re.I) or _COMMAND.fullmatch(text) or _ASK.fullmatch(text)
    )


def private_turn(text):
    return is_command(text) or bool(isinstance(text, str) and re.search(r"\byour simulated (?:life|day)\b", text, re.I))


def _entry(row):
    parts = [f"Recorded · {row['date']}", row["fact"]]
    if row["outcome"]:
        parts.append(row["outcome"])
    if row["possibility"]:
        parts.extend((f"What if · {row['reviewed']}", row["possibility"], f"Proposed check · {row['check']}"))
    return "\n".join(parts)


def handle(text):
    if not is_command(text):
        return None
    request = _COMMAND.fullmatch(text)
    if not request and not _ASK.fullmatch(text):
        return _HELP
    command = request[1].lower() if request and request[1] else "show"
    try:
        if command == "help":
            return _HELP
        if command != "start" and not state.read():
            return "My journal is not running. Use /life start to enable reviews of recorded work."
        if command in ("pause", "resume", "start", "next", "forget"):
            with state.edit() as data:
                if command == "forget":
                    state.set_paused(data, True)
                    data.update(history=[], slot=-1, turn=None)
                    return "I cleared my proposals and paused reviews. Original Reply and judgment records remain."
                if command == "next":
                    if data["paused_at"]:
                        return "My reviews are paused. Use /life resume first."
                    if state.current(data):
                        return "I’m already reviewing a record."
                    if not state.candidates(data):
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
        pages = [title]
        if "while i was away" in text.lower():
            pages.append("I don’t know when you left. These are the retained records I can verify.")
        for row in view["entries"]:
            if ("today" in text.lower() or "your day" in text.lower()) and row["date"] != time.strftime("%Y-%m-%d"):
                continue
            page = _entry(row)
            if sum(len(p) + 2 for p in pages) + len(page) > 3800:
                break
            pages.append(page)
        if len(pages) == 1:
            pages.append("I can’t verify any retained records yet.")
        return "\n\n".join(pages)
    except _ERRORS:
        return "I can’t verify my journal right now."
