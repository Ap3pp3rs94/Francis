"""Conservative hints from one ordinary Reply turn. A hint is not an error verdict."""

import json
import re

TOPICS = ("correction", "constraints", "numbers", "evidence", "reference", "capability")
REASONS = ("feedback", "retry", "uncertain", "mismatch")

# A revision of the plan can need careful handling without indicating an earlier mistake.
_REVISION = re.compile(
    r"\b(?:changed? my mind|i(?:'ve| have) decided|new plan|from now on|"
    r"actually[, ]+make|make .{1,55} instead|rename|keep .{1,45} unchanged)\b"
)
_EXAMPLE = re.compile(
    r"^(?:/|[\"'“>]|synthetic exercise|(?:what )?if\b|suppose\b|imagine\b|hypothetically\b|"
    r"(?:for )?example\b|pretend\b|translate\b|roleplay\b)"
)
_BOUNDARY = re.compile(
    r"\b(?:i (?:can(?:no|'?)t|won't|am unable to) (?:help|assist|comply|fulfill|provide|share|support|"
    r"access|perform|open|execute|send|buy|purchase|trade|delete|do that|safely|authorize)|i (?:don't|do not) have (?:access|permission)|"
    r"(?:need|require) (?:your )?(?:approval|permission|authorization)|i must decline)\b"
)
_FEEDBACK = re.compile(
    r"^(?:(?:hey )?francis[,! ]+)?(?:(?:no|nope|sorry|again)[,!. ]+)?"
    r"(?:wrong(?=[!. ,]*$)|(?:that(?:'s| is)|this is|you(?:'re| are)) (?:still )?(?:wrong|incorrect|not right|not what i)|"
    r"(?:(?:your|the|those) (?:answer|math|total|numbers?|calculation|format|units?|source|citation|date|name)) "
    r"(?:is|are|was|were) (?:still )?(?:wrong|incorrect|off|made up)|"
    r"you (?:still )?(?:misunderstood|misread|miscalculated|ignored|forgot|missed|left out|mixed up|"
    r"confused|made (?:that|it) up|used the wrong|got .{1,60} wrong|didn't (?:answer|follow|use|include))|"
    r"i (?:already )?(?:said|asked for|told you) .{1,90}\bnot|i meant .{1,65}\bnot|"
    r"that (?:is not|isn't) (?:what i|the right)|no[, ]+i (?:meant|said|asked for))\b"
)
_AGAIN = re.compile(r"^(?:please )?(?:try again|redo (?:it|that)|answer (?:it|that) again|check that again)[.!?]*$")
_UNSURE = re.compile(
    r"^(?:sorry[, .]+)?(?:i (?:can(?:no|'?)t|couldn't|could not|was unable to) "
    r"(?:verify|confirm|determine|calculate|reconcile|establish|find (?:a |the )?source|tell (?:which|whether))|"
    r"i(?:'m| am) (?:not sure|unsure) (?:which|what|whether|how many|how much)|"
    r"i (?:don't|do not) know (?:which|what|whether|how many|how much))\b"
)
# Scope self-description to direct questions about Francis. A request to
# perform a task or explain how an unrelated tool learns is a different turn.
_SELF = re.compile(
    r"(?:(?:hey )?francis[,! ]+)?(?:(?:please|so) )?"
    r"(?:what (?:else )?can (?:you|francis) (?:actually |really )?(?:do|learn|practice|access)"
    r"|what (?:are|aren't) (?:you|francis) (?:actually )?(?:capable of(?: doing)?|able to do|allowed to do)"
    r"|(?:what are|tell me about|explain|describe) (?:your|francis's) "
    r"(?:current |actual |learning |own )?(?:capabilities|abilities|limits|limitations|tools|permissions)"
    r"|(?:what|which) (?:tools|capabilities|permissions) (?:do|can) (?:you|francis) (?:actually )?(?:have|use|access)"
    r"|(?:how )?(?:can|do|does|could) (?:you|francis) (?:actually |really |still )?"
    r"(?:learn(?: (?:new (?:things|skills|capabilities)|from (?:me|feedback|your mistakes|our conversations)"
    r"|on your own|over time|between chats))?|(?:improve|get better) over time"
    r"|(?:train|teach|improve) yourself|(?:update|change) your (?:own )?(?:weights|model weights)"
    r"|(?:create|render|generate|make) (?:an? |any |new |custom )?(?:images?(?: (?:and|or) 3d models?)?|3d models?)"
    r"|(?:access|read|edit) (?:any |all (?:of )?)?(?:my |the )?files?"
    r"|(?:hear me|use (?:my |the )?microphone|send emails?|use tools))"
    r"|how does (?:your|francis's) (?:nightly |overnight )?(?:learning|practice) work)"
    r"(?: (?:here|in reply|right now|for me|overnight|on (?:this|my) (?:computer|spark|desktop)))?"
    r"(?:,? and how do you learn)?[.?!]*"
)

_DOMAINS = (
    (
        "evidence",
        re.compile(
            r"\b(?:verify|verified|confirm whether|fact[- ]check|sources? for|the sources?(?! code)|cite|citations?|evidence|"
            r"unverified|unsupported|made (?:that|it) up|back .{1,25} up|where did .{1,35} come from)\b"
        ),
    ),
    (
        "constraints",
        re.compile(
            r"\b(?:format(?:ting)?|bullet(?: points?)?s?|word limit|constraints?|requirements?|"
            r"(?:exactly|at most|no more than|only|under|within|limit .{1,16} to) (?:\w+ )?(?:words?|lines?|"
            r"paragraphs?|sentences?|items?|characters?|columns?)|(?:only |valid |as )json|json only)\b"
        ),
    ),
    (
        "numbers",
        re.compile(
            r"\b(?:calculate|recalculate|miscalculated|arithmetic|math|total|sum of|percentage|"
            r"how (?:much|many)|add up|units?|convert \d+|numbers? (?:are|is) (?:wrong|off))\b|\d\s*[-+*/×÷]\s*\d"
        ),
    ),
    (
        "reference",
        re.compile(
            r"\b(?:mixed up|confused .{1,45} with|referr?ing to|refer to|which (?:one|of|project|person|version|item|subject|you mean)|"
            r"(?:the|that|use) (?:first|second|other|former|latter|earlier|original) (?:one|project|version|plan|option)|"
            r"wrong (?:person|subject|project|version|one)|belong(?:s)? to)\b"
        ),
    ),
)


def _text(value):
    if not isinstance(value, str) or len(value) > 4000:
        return ""
    return " ".join(value.casefold().replace("’", "'").split())


def _last(history):
    if isinstance(history, (tuple, list)) and history:
        pair = history[-1]
        if isinstance(pair, (tuple, list)) and len(pair) == 2:
            request, reply = map(_text, pair)
            if request and reply and not _EXAMPLE.match(request) and not _BOUNDARY.search(reply):
                return request
    return ""


def _topic(text):
    if _SELF.fullmatch(text):
        return "capability"
    return next((name for name, pattern in _DOMAINS if pattern.search(text)), None)


_CALCULATION = re.compile(r"(?:(?:what is|what's|calculate|compute|solve) )?([0-9]{1,8}) ?([+*×-]) ?([0-9]{1,8})[?=.]?")
_RESULT = re.compile(r"(?:(?:the )?(?:answer|result|total) is )?(-?[0-9]{1,17})[.]?")
_JSON = re.compile(
    r"^(?:please )?(?:return|output|reply with|respond with) (?:only (?:valid )?json|(?:valid )?json only)[.:!] "
)


def mismatch(body, answer):
    """Measure only narrow, unambiguous requests. Never run user expressions or parse an explanation."""
    text, response = _text(body), _text(answer)
    if not text or not response or _BOUNDARY.search(response) or _UNSURE.match(response):
        return None
    if expression := _CALCULATION.fullmatch(text):
        a, op, b = expression.groups()
        if op == "-" and text[0].isdigit() and not text.endswith(("?", "=")):
            return None  # A bare range could be a date.
        if "=" in response:
            lhs, _, rhs = response.partition("=")
            if lhs.replace(" ", "") != a + op + b:
                return None
            response = rhs.strip()
        result = _RESULT.fullmatch(response)
        if not result:
            return None
        x, y = int(a), int(b)
        if int(result[1]) != {"+": x + y, "-": x - y, "*": x * y, "×": x * y}[op]:
            return "numbers"
    if _JSON.match(text) and response.startswith(("{", "[", "```")) and not _REVISION.search(text):
        try:
            json.loads(answer)
        except json.JSONDecodeError:
            return "constraints"
        except (RecursionError, ValueError):
            pass  # The parser hit a local limit.
    return None


def relevant(body, history):
    """Select at most one applicable hint, avoiding unrelated conversation history."""
    text = _text(body)
    if not text or _EXAMPLE.match(text):
        return None
    topic = _topic(text)
    if topic:
        return topic
    prior = _last(history)
    if _FEEDBACK.match(text) or _AGAIN.fullmatch(text):
        return _topic(prior) or ("correction" if prior else None)
    if _REVISION.search(text) or re.match(r"^(?:correction|i meant)\b", text):
        return "correction"
    if re.search(
        r"\b(?:remember|recall|remind|did (?:we|i|you)|do we|what (?:color|name)|which (?:color|name)|call it)\b", text
    ) and (_REVISION.search(prior) or re.match(r"^(?:correction|i meant)\b", prior)):
        return "correction"
    return None


def signal(body, history, answer):
    """Emit only a topic and reason, with no message content or model instructions."""
    text, response = _text(body), _text(answer)
    if not text or not response or _EXAMPLE.match(text) or _REVISION.search(text) or _BOUNDARY.search(response):
        return None
    if failed := mismatch(body, answer):
        return failed, "mismatch"
    prior = _last(history)
    if prior and _FEEDBACK.match(text):
        return _topic(text) or _topic(prior) or "correction", "feedback"
    if prior and _AGAIN.fullmatch(text) and (topic := _topic(prior)):
        return topic, "retry"
    if len(text.split()) >= 3 and text.rstrip(".?!") == prior.rstrip(".?!") and (topic := _topic(text)):
        return topic, "retry"
    if _UNSURE.match(response):
        topic = _topic(text) or _topic(response)
        if not topic and re.search(r"\b(?:confirm|establish|find (?:a |the )?source)\b", response):
            topic = "evidence"
        if topic:
            return topic, "uncertain"
    return None
