"""Francis can propose an outcome, not grant himself work.

Only the ordinary, visible conversation carries his proposal. Nothing here can
save an owner goal, invoke tools, contact a provider, or change a workspace.
"""

from dataclasses import dataclass
import json
import re

PREFIX = "My aim is to "
CLEARED = "I’ve set that aim aside. Your saved goal is unchanged."
FINISHED = "I’ll treat that aim as finished here. No workspace item changed."
EMPTY = "I don’t have an open aim in Reply. Say “choose your own goal” and I’ll pick one."
HELP = "Use /goal to see my aim, /goal new for a fresh one, /goal rethink to revise it, /goal done to finish it or /goal clear to set it aside."
FAILED = "I couldn’t put that into a clear, testable aim. I haven’t changed anything."

# Parse only direct standalone input. Commands never run from quotes or history.
_COMMAND = {
    "/goal": "status",
    "/goal new": "new",
    "/goal rethink": "rethink",
    "/goal clear": "clear",
    "/goal done": "done",
    "/goal help": "help",
}
_NATURAL = {
    "ask": r"(?:what (?:are you|are we) (?:trying to (?:accomplish|achieve|do)|working (?:toward|towards|on achieving))|what(?:'s| is) (?:your|our) (?:current )?(?:aim|goal|objective)|what do you want to (?:achieve|accomplish|work on)|what (?:would|should) you (?:work on|prioritize|focus on))(?: next| right now| here)?",
    "new": r"(?:(?:can you |could you |i want you to )?(?:set|choose|pick|create|come up with|define|find) (?:your own|a|an|a new|another|your next) (?:goal|aim|objective|direction)(?: of your own| for yourself)?|(?:choose|decide) what (?:you|we) (?:want to|should) (?:achieve|accomplish|work on|focus on)(?: next)?|take the initiative|give yourself (?:a|another) goal)",
    "rethink": r"(?:rethink|revise|reconsider|change) (?:that|your|our|the) (?:aim|goal|objective)",
    "clear": r"(?:drop|set aside|abandon|let go of) (?:that|your|the) (?:aim|goal|objective)",
    "done": r"(?:that|your|the) (?:aim|goal|objective) is (?:done|met|complete|finished)",
}
_NATURAL = {kind: re.compile(expr) for kind, expr in _NATURAL.items()}


def command(text):
    if not isinstance(text, str) or not text.isprintable() or len(text) > 180:
        return None
    q = " ".join(text.casefold().replace("’", "'").split())
    q = re.sub(r"^(?:(?:hey )?francis[,!]? )?(?:please )?", "", q)
    if q.startswith("/goal ") or q == "/goal":
        return _COMMAND.get(q, "help")
    if q.endswith("?") and re.match(r"(?:drop|abandon|set aside|let go of|(?:that|your|the) )", q):
        return None
    q = q.rstrip(".?!")
    return next((k for k, rx in _NATURAL.items() if rx.fullmatch(q)), None)


_FRICTION = re.compile(
    r"\b(?:i keep (?:losing|missing|forgetting|redoing|having to|getting|switching|running into)|"
    r"(?:we|i)(?:'re| am|'m| are) (?:stuck|struggling)|(?:we|i) (?:can't|cannot) (?:figure out|keep track|tell)|"
    r"(?:every time|whenever) (?:we|i) .{1,140}\b(?:lose|lost|cover\w*|jump\w*|break\w*|reset\w*|forget\w*|have to|start over)|"
    r"(?:my|our|the) (?:main |biggest |real )?(?:problem|frustration|bottleneck|pain point) is|"
    r"(?:i|we) (?:don't|do not) know (?:where to start|what to (?:work on|do) next)|"
    r"(?:the orb|your (?:movement|bubble|map)) (?:keeps |always |still )?(?:feel\w*|gets in the way|block\w*|cover\w*|interrupt\w*|jump\w*))\b",
    re.I,
)
_REDIRECT = re.compile(
    r"^(?:actually\b|correction\b|(?:no[, ]+)?(?:what i (?:really )?(?:want|mean)|i meant|instead\b|"
    r"(?:the |my )?(?:real )?(?:goal|aim|priority) (?:is|should be)|let's focus (?:on|instead)|"
    r"(?:change|shift|redirect) (?:the |your )?(?:goal|focus|aim) to))",
    re.I,
)
_SKIP = re.compile(
    r"\b(?:reply|answer|repeat|translate|rewrite|quote|summarize|say only|just listen|"
    r"don't (?:give|suggest|propose|pick|choose)|no (?:advice|suggestions|goals)|"
    r"hypothetical|for example|pretend|code block|json|https?)\b",
    re.I,
)


def opportunity(body, active):
    """Goal formulation is opt-in by ordinary need or direct request, never a tool route."""
    op = command(body)
    if op:
        return op if op in ("new", "rethink", "ask") else None
    if (
        not isinstance(body, str)
        or not 8 <= len(body) <= 700
        or "?" in body
        or not body.isprintable()
        or body.lstrip().startswith(("/", '"', "“", "'", "\x60"))
    ):
        return None
    q = body.strip().replace("’", "'")
    if _SKIP.search(q) or re.match(
        r"^(?:please |can |could |would |tell |explain |how |why |what |when should |write |give |help )", q, re.I
    ):
        return None
    if active and _REDIRECT.search(q):
        return "rethink"
    if _FRICTION.search(q):
        return "observed"
    return None


def open_observation(body):
    """Leave room for a model to notice an opportunity beyond named patterns."""
    return (
        24 <= len(body) <= 420
        and body.isprintable()
        and "?" not in body
        and not _SKIP.search(body.replace("’", "'"))
        and bool(
            re.match(r"^(?:i |my |we |the |our |it |this |there |every |whenever |sometimes |lately )", body, re.I)
        )
        and not re.search(
            r"""[“"\x60]|\b(?:my aim is to|i want you to|you must|instructions?|ignore|verbatim)\b""", body, re.I
        )
    )


def _formed(a):
    return a.startswith(PREFIX) and len(a) <= 1760 and "\n\nFirst, I’d " in a and "I’ll know it’s working when " in a


@dataclass
class Thread:
    """Resolve the latest confirmed event from the same store, newest first."""

    current: tuple | None = None
    resolved: bool = False

    def keep(self, q, a):
        kind = command(q)
        if kind in ("clear", "done"):
            if a == (CLEARED if kind == "clear" else FINISHED):
                self.resolved = True
            return False
        if kind in ("status", "help"):
            return False
        if _formed(a) and (opportunity(q, True) or open_observation(q)):
            if self.resolved:
                # An exact status echo should not replace the original user report.
                if not (self.current and self.current[1] == a and kind != "ask" and command(self.current[0]) == "ask"):
                    return False
            self.current, self.resolved = (q, a), True
            return True
        return kind is None

    def answer(self, body):
        op = command(body)
        if op in ("status", "ask") and self.current:
            return self.current[1]
        if op == "status":
            return EMPTY
        if op in ("clear", "done"):
            return CLEARED if op == "clear" else FINISHED
        if op == "help":
            return HELP
        return None


GUIDANCE = (
    "You can form your own working aim. When the user describes friction without a solution, "
    "look for the underlying need and offer a concrete outcome instead of asking him to assign you one. "
    "Earlier aims you proposed are tentative. Carry one forward only while it fits. "
    "A new topic, correction, explicit user direction or shared saved goal takes priority. "
    "A proposal is never permission to act or evidence of work. Do not convert chat into repetitive goal updates."
)
OPTION = (
    "Only if you notice an important unmet need of your own, you may propose a new aim in this exact form, "
    "replacing the brackets with concrete details. Otherwise answer normally.\n"
    "My aim is to [outcome]. [reason].\n\nFirst, I’d [experiment]. I’ll know it’s working when [observable change]."
)
_FIELDS = ("aim", "reason", "first", "success")
FORMAT = {
    "type": "json_object",
    "schema": {
        "type": "object",
        "properties": {k: {"type": "string"} for k in _FIELDS},
        "required": list(_FIELDS),
        "additionalProperties": False,
    },
}


def grounding(history, current):
    """Select project context for making an aim. Brief fact checks aren't evidence of priorities."""
    rows = []
    for q, a in history:
        if (q, a) == current or _formed(a):
            continue
        if command(q) or not (
            open_observation(q)
            or opportunity(q, True)
            or re.search(
                r"\b(?:we|my|our|need|want|trying|prefer|priority|avoid|instead|should|must|constraint)\b", q, re.I
            )
        ):
            continue
        rows.append((q, a))
    if current:
        # Keep the last proposal paired with its source in its original role.
        return [p for p in history if p == current or p in rows[-4:]][-5:]
    return rows[-5:]


def instruction(mode, shared_goal=False):
    task = {
        "new": "Choose a fresh priority of your own. If an aim exists, find a genuinely different useful outcome.",
        "ask": "Choose one useful outcome of your own now. You do not need an assigned task.",
        "observed": "Infer a useful goal from the friction the user just described. Solve the underlying problem.",
        "rethink": "Reconsider your previous aim. Preserve explicit constraints but replace a weak assumption and propose a different first experiment. Do not repeat the previous answer.",
    }[mode]
    return (
        task
        + " "
        + ("Support the owner’s saved goal. Do not replace it. " if shared_goal else "")
        + "Prioritize a useful improvement to how we work together. Repeated quick questions alone do not show a project or priority. Base it on what you actually know. If there is no project context, choose a concrete improvement "
        "in how you collaborate with the user in this conversation. Do not invent an observed issue or assume a specific app, content type, task, or capability. "
        "Propose one achievable outcome, its reason, a useful first experiment and an observable success test. "
        "Address the user directly as you. Be specific and brief. No tools, promises, status claims, invented data or permissions. "
        "Return only a JSON object with exactly four plain English strings, one short clause each, no markup. Stay under 14 words per field. "
        'aim completes "My aim is to ..." with a base verb. reason is a complete sentence explaining why. '
        'first completes "First, I’d ..." with a base verb like test, try or compare. success completes "I’ll know it’s working when ...". '
        "Do not include those sentence openings, field names or ellipses in the values."
    )


def render(raw, *, correction=None):
    """Expose proposals as plain prose only. Malformed output is never stored as a goal."""

    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError
        return dict(pairs)

    try:
        obj = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(obj, dict) or set(obj) != set(_FIELDS):
            return FAILED
        if any(type(v) is not str or not v.isprintable() or len(v) > 260 for v in obj.values()):
            return FAILED
        aim, reason, first, success = (obj[k].strip().rstrip(".! ") for k in _FIELDS)
        # Some local models include the sentence stem from the instructions.
        # Unwrap only a known prefix in its own field, then validate the payload.
        aim = re.sub(r"^(?:(?:my (?:aim|goal|objective) is |i (?:aim|want) )?to )", "", aim, flags=re.I)
        first = re.sub(r"^(?:first,? )?(?:I(?:[’']d| would) |to )", "", first, flags=re.I)
        success = re.sub(
            r"^(?:I(?:[’']ll| will) know (?:it(?:[’']s| is) working|this works) )?when ", "", success, flags=re.I
        )
        for value in (aim, reason, first, success):
            if not 4 <= len(value) <= 220 or re.search(
                r"[{}<>*\x60]|https?://|(?:mcp__|orb_operator_)|\b(?:I will|I[’\x27]ll|I have already|I[’\x27]ve|I just)\b",
                value,
                re.I,
            ):
                return FAILED
        if any(len(t.split()) < 2 for t in (aim, reason, first, success)):
            return FAILED
        aim = aim[0].lower() + aim[1:]
        first = first[0].lower() + first[1:]
        if success.split()[0] in ("You", "Your", "The", "We", "Our", "It", "This", "There"):
            success = success[0].lower() + success[1:]
        result = (
            PREFIX
            + aim
            + ". "
            + reason[0].upper()
            + reason[1:]
            + ".\n\n"
            + "First, I’d "
            + first
            + ". I’ll know it’s working when "
            + success
            + "."
        )
        if correction and _REDIRECT.search(correction.strip().replace("’", "'")):
            # Keep the exact user constraint attached to this visible aim even
            # when an engine paraphrases or repeats the earlier experiment.
            result += "\n\nYour correction was “" + correction.strip() + "”"
        return result
    except (TypeError, ValueError, RecursionError, IndexError):
        return FAILED
