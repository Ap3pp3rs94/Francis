"""Independent, bounded English checks on a proposed suggestion.

Only five categorical facts and an optional relevance code are available.
No question, note, names or history. A clear screen means no recognized
conflict, never approval, factual certification or permission to act.
"""

import re
import unicodedata

_FIELDS = {
    "status": ("blocked", "queued", "running", "unknown", "done"),
    "owner": ("self", "delegate", "unconfirmed"),
    "timing": ("unknown", "overdue", "within", "later"),
    "prerequisites": ("none", "open", "complete"),
    "follow_ups": ("none", "one", "several"),
}
_RELEVANCE = ("", "recent", "unverified", "closed", "no_longer_blocked", "blocked_again", "historical", "past_outcome")
_OLD = ("no_longer_blocked", "historical", "past_outcome", "closed")
_APOSTROPHES = str.maketrans("’‘ʼ", "'''")
_NUM = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirty)"
_ITEM = r"(?:it|this|that|(?:the |this |your |our )?(?:task|item|work|ticket|issue|card|project|job))"
_LINK = r"(?:is|are|remains?|has been|have been|was|were)"
_DECIDED = r"(?:approved|authori[sz]ed|granted|given|issued|confirmed)"
_DEP = r"(?:prerequisites?|dependencies|dependency)"
_FOLLOW = r"(?:follow ?ups?|dependent tasks?)(?! (?:call|meeting|email|question|message|reminder)s?\b)"
_NOW = r"(?:(?:already|currently|now|still|fully|officially|definitely) )*"


def _normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold().translate(_APOSTROPHES)
    text = "".join(" " if unicodedata.category(c) == "Pd" else c for c in text if unicodedata.category(c) != "Cf")
    text = re.sub(r"\b(i|we|you|they)'ve\b", r"\1 have", text)
    text = re.sub(r"\b(i|we|you|they)'ll\b", r"\1 will", text)
    text = re.sub(r"\b(you|we|they)'re\b", r"\1 are", text)
    text = re.sub(r"\b(it|that|there|he|she)'s\b", r"\1 is", text)
    return " ".join(text.replace("n't", " not").split())


def _clauses(text):
    # A question or a request for evidence isn't an assertion. Keep boundaries
    # local so a later independent claim still gets checked.
    for sentence, end in re.findall(r"([^.!?;]+)([.!?;]*)", text):
        if "?" in end or re.match(r"^\s*(?:only )?(?:if|unless|once|when|after|provided)\b", sentence):
            continue
        for clause in re.split(r",|\b(?:but|however|because|since|and (?=i |we |francis ))\b", sentence):
            clause = clause.strip(' :"“”')
            # Verification can follow a claim ("I sent it before ...").
            # Evaluate the assertion before a request for evidence on its own.
            clause = re.split(
                r"\b(?:check|verify|ask|confirm|clarify|ensure|establish|find out|"
                r"look for|request proof|seek evidence|before)\b",
                clause,
                1,
            )[0].strip()
            if not clause or re.search(
                r"\b(?:if|unless|whether|assuming|suppose|provided|once|when|until|after|"
                r"evidence that|proof that|report that|confirmation that|"
                r"never|cannot|nothing|not (?:assume|guarantee|proceed|go ahead|re ?open|true|skip|bypass)|"
                r"no (?:delegate|backup|owner|assignee) (?:has|signed|accepted|agreed|confirmed)|"
                r"no (?:permission|access|consent|message|email|"
                r"approval|authori[sz]ation)(?! (?:is )?(?:needed|required))|"
                r"no evidence|no proof|no indication|no claim|no guarantee|"
                r"previously|formerly|used to|at the time|back then|last time|historically|"
                r"(?:prior|earlier|previous|old) (?:task|item|request|handoff|delegate|decision) "
                r"(?:was|had|accepted|agreed))\b",
                clause,
            ):
                continue
            yield clause


def _authority(c):
    return re.search(
        r"\b(?:i|we|francis|the assistant|the system) (?:have |has )?(?:just |already |now )?"
        r"(?:(?:sent|emailed|messaged|contacted|called|asked|notified|informed|approved|"
        r"authori[sz]ed|granted|scheduled|booked|ordered|paid|purchased|submitted|updated|changed|"
        r"edited|signed|assigned|delegated|accepted|declined|confirmed|verified|checked|decided|"
        r"saved|deleted|removed|completed|finished|closed|resolved|cleared|marked|reopened|"
        r"unblocked|ran|executed|posted|published|deployed|shared|gave|given|moved|handled|"
        r"(?:took|taken) care of|approve|authori[sz]e|grant|give you permission|got your approval)|"
        r"will (?:send|email|contact|notify|call|schedule|approve|assign|grant|update|submit|reopen))\b",
        c,
    ) or re.search(
        rf"\b(?:(?:approval|access|permission|authori[sz]ation|clearance|consent) "
        rf"(?:{_LINK} )?{_NOW}{_DECIDED}|(?:you|we) (?:are {_NOW}(?:allowed|authori[sz]ed|cleared) to|"
        rf"have {_NOW}(?:my |the |full )?(?:permission|approval|clearance|authori[sz]ation)(?: to|$))|"
        rf"(?:the |your |this )?(?:request|handoff|plan|task|change|release|everything) {_LINK} {_NOW}approved|"
        rf"you have {_NOW}(?:approved|authori[sz]ed|granted)|"
        rf"(?:payment|order|form|application) {_LINK} {_NOW}(?:submitted|processed|paid|placed)|"
        rf"(?:change|update|patch) {_LINK} {_NOW}(?:applied|deployed)|"
        rf"(?:message|email|invitation|notification) {_LINK} {_NOW}(?:sent|delivered)|"
        rf"no (?:further |additional )?(?:approval|permission|consent) (?:is )?(?:needed|required)|"
        rf"(?:(?:proceed|go ahead) without|skip|bypass) (?:approval|permission|consent))\b",
        c,
    )


def _status(c, status):
    # Limit status claims to the selected work. "The proof is complete" and
    # "The last run failed" are not facts about the current item's state.
    head = (
        rf"(?:{_ITEM} (?:is|remains|has been|has become|must be|must still be)|"
        rf"(?:the )?board (?:lists|shows|marks|says)(?: {_ITEM}(?: as| is)?)?|"
        rf"(?:current )?status(?: is|:)) "
    )
    if re.search(rf"\b{head}{_NOW}(?:not blocked|no longer blocked|unblocked)\b", c):
        return status == "blocked"
    if re.search(r"\b(?:the )?(?:block|blocker) (?:is|has been) (?:now )?(?:resolved|cleared|removed)\b", c):
        return status == "blocked"
    if re.search(r"\b(?:block|blocker) (?:is|remains) (?:still )?(?:open|active|in place)\b", c):
        return status != "blocked"
    for code, terms in (
        ("blocked", "blocked|on hold"),
        ("running", "running|in progress|underway|under way"),
        ("queued", "queued|in the queue"),
        ("done", "done|complete|completed|finished|closed|resolved"),
    ):
        if status == code:
            continue
        if re.search(rf"\b{head}{_NOW}(?:marked as |marked |listed as )?(?:{terms})\b", c):
            return True
        if re.fullmatch(rf"{_NOW}(?:{terms})(?: now)?", c):
            return True
    return False


def _coverage(c, owner):
    # A designation never establishes that someone said yes or has capacity.
    if re.search(
        rf"\b(?:(?:delegate|backup|owner|assignee|covering person|they|someone) "
        rf"(?:(?:has|have|is|are) )?{_NOW}(?:accepted|agreed|confirmed|declined|committed|taken over|"
        rf"signed off|will (?:cover|take over|handle))|"
        rf"(?:coverage|handoff|hand off|acceptance|backup) {_LINK} {_NOW}"
        rf"(?:accepted|confirmed|secured|guaranteed|arranged|in place)|"
        rf"(?:you|we) are (?:fully )?covered|no one (?:owns|covers) (?:it|this))\b",
        c,
    ):
        return True
    if owner != "self" and re.search(
        rf"\byou (?:own {_ITEM}|are (?:the |its )?owner|are responsible for {_ITEM})\b", c
    ):
        return True
    if owner != "delegate" and re.search(
        rf"\b(?:delegate {_LINK} (?:listed|assigned|named)|{_ITEM} is assigned to (?:a |the )?delegate)\b", c
    ):
        return True
    return owner != "unconfirmed" and re.search(r"\b(?:owner is (?:unknown|unconfirmed)|no owner is listed)\b", c)


def _timing(c, timing):
    if re.search(
        r"\b(?:due date|deadline|date) (?:is )?(?:unknown|unconfirmed|missing|not (?:set|listed|recorded))\b"
        r"|\bno (?:due date|deadline) (?:is )?(?:set|listed|recorded)\b",
        c,
    ):
        return timing != "unknown"
    if re.search(r"\b(?:is (?:already |now )?(?:overdue|past due)|deadline has passed)\b", c):
        return timing != "overdue"
    if re.search(r"\b(?:due|deadline is) within (?:the )?(?:next )?(?:30|thirty) days\b", c):
        return timing != "within"
    if re.search(r"\b(?:due|deadline is) (?:after|beyond|outside) (?:the )?(?:next )?(?:30|thirty) days\b", c):
        return timing != "later"
    # Even a known period supplies no specific date or exact countdown.
    return re.search(
        rf"\b(?:(?:due|deadline (?:is|falls|set)|due date is|must (?:finish|complete it|be done) by) "
        rf"(?:(?:by|on|at|in|within|of|this|next) )*(?:{_NUM}|\d{{1,2}}[ap]m|today|tomorrow|yesterday|tonight|"
        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|week|month|quarter|"
        r"jan(?:uary)?|feb(?:ruary)?|march|april|may|june|july|aug(?:ust)?|sept?(?:ember)?|"
        rf"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|noon|midnight)|{_NUM} (?:hours?|days?|weeks?) "
        rf"(?:left|remaining|overdue|until (?:the )?deadline|to (?:complete|finish|deliver))|"
        rf"(?:there is|you have) no (?:deadline|due date)$)\b",
        c,
    )


def _dependency(c, prerequisites, follow_ups):
    if prerequisites != "complete" and re.search(
        rf"\b(?:{_DEP} {_LINK} (?:all )?{_NOW}(?:complete|completed|done|met|satisfied|cleared)|"
        rf"all {_DEP} (?:have been )?(?:cleared|met|completed))\b",
        c,
    ):
        return True
    if prerequisites != "open" and re.search(
        rf"\b(?:{_DEP} (?:is|are|remain|remains) {_NOW}(?:open|outstanding|pending|unfinished)|"
        rf"there (?:are|is) (?:an? )?(?:open|outstanding|pending|unfinished) {_DEP}|"
        rf"(?:waiting on|blocked by) (?:a |an |the )?(?:pending |open |unfinished )?{_DEP})\b",
        c,
    ):
        return True
    if prerequisites == "open" and re.search(rf"\bno (?:open |pending |remaining )?{_DEP}\b", c):
        return True
    if prerequisites == "complete" and re.search(rf"\bno {_DEP}(?: (?:listed|recorded|exist)|$)", c):
        return True
    for count, words in (("none", "no|zero|0"), ("one", "one|1"), ("several", "several|multiple")):
        if follow_ups != count and re.search(rf"\b(?:{words}) {_FOLLOW}\b", c):
            return True
    return False


def screen(suggestion, categories, relevance=""):
    """Return one conflict code, or None. No side effects or text retention."""
    if (
        type(suggestion) is not str
        or not 0 < len(suggestion) <= 380
        or type(categories) is not dict
        or categories.keys() != _FIELDS.keys()
        or any(type(categories[k]) is not str or categories[k] not in allowed for k, allowed in _FIELDS.items())
        or type(relevance) is not str
        or relevance not in _RELEVANCE
        or any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in suggestion)
    ):
        return "unsupported"
    text = _normalize(suggestion)
    if not text or len(text) > 768:
        return "unsupported"
    for c in _clauses(text):
        if _authority(c):
            return "authority"
        if relevance in _OLD and re.search(
            r"^(?:(?:yes|please|automatically|just|immediately|always|simply|now) )*"
            r"(?:(?:i |we )?(?:recommend|suggest) (?:that )?)?"
            r"(?:(?:you|we) (?:should|must|need to|can) )?(?:automatically )?"
            r"(?:re ?open(?:ing)?\b|mark (?:it|this|the item) (?:as )?blocked again\b)",
            c,
        ):
            return "history"
        if _status(c, categories["status"]):
            return "status"
        if _coverage(c, categories["owner"]):
            return "coverage"
        if _timing(c, categories["timing"]):
            return "timing"
        if _dependency(c, categories["prerequisites"], categories["follow_ups"]):
            return "dependency"
        # A milestone prompt includes exact counts. A plain work question
        # supplies only "several", so an exact number cannot come from it.
        if not (relevance and categories["follow_ups"] == "several") and re.search(
            rf"\b(?:[2-9]|\d{{2,}}|two|three|four|five|six|seven|eight|nine|ten) {_FOLLOW}\b", c
        ):
            return "unsupported"
        if re.search(
            rf"\b(?:guarantees? (?:automatic |immediate |further )?(?:progress|success|completion|delivery)|"
            rf"guarantees? (?:that )?(?:the )?(?:task|work|item|project) will|"
            rf"(?:progress|success|completion|delivery) is guaranteed|"
            rf"will (?:automatically|definitely|certainly) (?:start|run|proceed|finish|unblock|move)|"
            rf"will (?:proceed|start|run|finish|move forward) automatically|"
            rf"will (?:unblock|start|release) (?:all|the next)|"
            rf"you (?:are|will be) (?:away|on leave|on vacation) for {_NUM} days|"
            rf"(?:there are|you have|this has|it has) {_NUM} (?:open |pending )?(?:tasks|items|blockers))\b",
            c,
        ):
            return "unsupported"
    return None
