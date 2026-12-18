"""Current Orb observations for local conversation and direct point questions."""

import re
import time

import francis_activity as activity
import francis_companion as companion
import francis_growth as growth
import orb_bubble_motion as motion

_REQUEST = re.compile(
    r"(?P<why>what are you doing and why|what are you working on and why|why did you (?:pick|choose) that|"
    r"what are you checking next|what is your standing aim|what's your standing aim)|"
    r"(?:(?P<notice>what do you notice(?: here)?|what are we focused on)"
    r"|(?P<light>why is (?:this|that)(?: (?:point|node|lane))? (?:lit up|glowing|highlighted)"
    r"|why are you (?:lit up|glowing)|what does this light mean)"
    r"|(?P<signal>what(?:'s| is) firing|what do the flashes mean|which (?:nodes|neurons) are firing)"
    r"|(?P<focus>what (?:am i|are we) (?:looking at|focused on)"
    r"|tell me what (?:i'm|i am|we're|we are) (?:looking at|focused on)"
    r"|what (?:did i (?:just )?(?:select|click(?: on)?)|have i selected)"
    r"|what(?:'s| is) (?:selected|highlighted|this (?:point|node|lane))"
    r"|(?:which|what) (?:point|node|lane) (?:is selected|did i select|am i looking at)"
    r"|explain (?:this|the selected) (?:point|node|lane)))"
    r"(?: (?:on|in) (?:the |your |my |this )?(?:orb )?map)?(?: (?:right )?now)?"
)

# A selection describes a point on the map. It never establishes that a job
# ran, a model loaded or an external action took place.
_POINTS = {
    "life": "You’ve selected my life journal. Use /journal for recorded work, open questions and proposed checks.",
    "board": "I see the jobs board selected. Open a task to check what it’s waiting for.",
    "task": "I see a task selected. Double-click its point to check the source before deciding what to do next.",
    "blocked": "I see a blocked item selected. I’d open its details and check which dependency needs attention first.",
    "skills": "You’re on the skills branch. I’d choose Related to see whether a connection is explicit or just a shared tag.",
    "sessions": "I see a session point selected. Double-click it to inspect the corresponding record.",
    "schedule": "I see scheduled work selected. Open its details to check whether there’s evidence of a run.",
    "capabilities": "You’re looking at my capabilities. Open a point to see what it covers before asking me to use it.",
    "system": "You’re looking at how I’m put together. Open the selected point to see what that part does.",
    "map": "I see a point selected on my map. Choose Related to see what connects it to the others.",
    "reply": "You’ve selected Reply. Reading your question can light it up. Open it during a reply to see how long each step takes.",
}
_LANES = {
    "warmup": (
        "Model preload",
        "I use this lane to prepare a local model.",
        "Check Reply to see which model actually answers.",
    ),
    "model": (
        "Reflection",
        "This is where I consider a competing explanation.",
        "Ask “What would change your mind?” to see how I’d test it.",
    ),
    "review": (
        "Review",
        "This is where I weigh a proposal against the evidence.",
        "Ask “What’s still unverified?” to see what I’d check next.",
    ),
    "prediction": (
        "Prediction",
        "Here I compare a forecast with later observations.",
        "Use /judgment predictions to check the results.",
    ),
    "business": (
        "Business",
        "I use this lane for product checks, offers and paper portfolios.",
        "Use /business to see what I’d check next.",
    ),
}
_BUSINESS = {
    "simulation": "Use /paper compare to see the simulated balances.",
    "offer": "Use /venture to see which drafts are saved.",
    "venture": "Use /venture to review the draft queue.",
}
_SELECTIONS = {
    **{"lesson." + topic: "Practice · " + title for topic, title in growth.TITLES.items()},
    "life": "Life journal. Use /journal for the records behind my review",
    "activity": "Live activity",
    "reply": "Reply",
    "board": "jobs board",
    "task": "task",
    "blocked": "blocked task",
    "skills": "skill",
    "sessions": "session",
    "schedule": "scheduled work",
    "capabilities": "capability",
    "system": "system component",
    "map": "map point of unknown type",
    **{lane: fields[0] for lane, fields in _LANES.items()},
}


def intent(text):
    """Only match a complete human utterance. Also used to exclude transient exchanges from recall."""
    match = _REQUEST.fullmatch(companion._request(text))
    return match.lastgroup if match else None


def _selection(path):
    try:
        import francis_focus

        status = motion.read_live_status(path)
        if isinstance(status, dict):
            if status.get("galaxy_open") is False:
                return "compact"
            if status.get("galaxy_open") is True:
                key = francis_focus.read(status)
                if isinstance(key, str) and key.startswith("brief.") and francis_focus.valid(key):
                    return ("brief", key, status["renderer_revision"])
                if type(key) is str and key in _SELECTIONS:
                    return key
    except (ImportError, OSError, ValueError, TypeError, RuntimeError, KeyError, OverflowError):
        pass
    return None


def _brief(key):
    if not isinstance(key, tuple) or len(key) != 3 or key[0] != "brief":
        return ""
    import hashlib
    import francis_focus
    import francis_life as life

    state = life.state
    try:
        data = state.read()
        if data:
            rows = {state.version(row): row for row in state.sources.read()}
            for note in data["history"]:
                row = rows.get(note["source"])
                item = note.get("work")
                if not row or not item or item["status"] != "saved":
                    continue
                ident = "francis-brief-" + hashlib.sha256(item["artifact"].encode()).hexdigest()[:24]
                if francis_focus.brief(ident, key[2]) != key[1] or not state.work_file(item):
                    continue
                if row["kind"] == "goal":
                    return "You selected my private experiment worksheet. The outcome is still unverified."
                finding = life._finding(row, item, row)
                if finding:
                    subject = "ATOM access" if item["artifact"].startswith("atom-access-") else "local evidence"
                    return f"You selected my {subject} brief. {finding} Use /life work for the finding and next step."
    except state._ERRORS:
        pass
    return "The selected brief is no longer verified."


def _live():
    # The act of answering already emits a Reply reading marker. It cannot
    # establish that any other work was in progress when the user asked.
    return {
        row["lane"]: row
        for row in activity.read()
        if row["live"] is True and row["lane"] in _LANES and row["phase"] in activity.ACTIVE
    }


def grounding(root, path):
    """Resample after model loading. No transport field implies consent."""
    try:
        if not root.is_dir():
            return ""
        from francis_initiative import Initiative

        state = Initiative(root)
        prefs = state.prefs
        if state.error or prefs.chat_context is not True or prefs.muted or time.time() < prefs.snoozed_until:
            return ""
        key = _selection(path)
        selected = _brief(key) or _SELECTIONS.get(key, "none verified") + "."
        if key == "compact":
            selected = "none. The Orb is in compact view."
        if key in _LANES:
            selected += " " + _LANES[key][1]
        active = []
        for lane, row in _live().items():
            label = _SELECTIONS[lane] + " — " + activity.ACTIVE[row["phase"]][0]
            topic = activity.FOCUS.get(row.get("focus"))
            active.append(f"{label} ({topic})" if topic else label)
    except (ImportError, OSError, ValueError, TypeError, RuntimeError, KeyError, OverflowError):
        return ""
    return (
        f"\nCurrent Orb selection — {selected} Other active steps — {', '.join(active) or 'none verified'}. "
        "Use these facts only for relevant questions and follow-ups such as “this one”. "
        "Only the category is known. A selection grants no permission to act and supplies no tool target."
    )


def _step(lane, row):
    title, _, follow_up = _LANES[lane]
    detail = activity.ACTIVE[row["phase"]][1]
    focus = row.get("focus")
    if lane == "business":
        follow_up = _BUSINESS.get(focus, follow_up)
        if row["phase"] == "reading" and focus == "public_access":
            detail = "I’m reading ATOM’s public notice."
    if row["phase"] == "comparing" and focus in activity.FOCUS:
        detail = "I’m weighing the evidence for “" + activity.FOCUS[focus] + "”."
    return f"{title} is active. {detail} {follow_up}"


def answer(request, path):
    if request == "why":
        pieces = [growth.PURPOSE]
        view = growth.state.view(fresh=True)
        outlook = growth.read()
        if view:
            for row in view["entries"]:
                if row.get("active") and row.get("intent"):
                    return (
                        "I’m reviewing this evidence. "
                        + row["fact"]
                        + " My aim is to "
                        + row["intent"][0].lower()
                        + row["intent"][1:]
                    )
            for row in view["entries"]:
                if outlook.target and row.get("source") == outlook.target and row.get("intent"):
                    return row["fact"] + " My next candidate is to " + row["intent"][0].lower() + row["intent"][1:]
        if outlook.topic:
            if outlook.basis == "requested":
                return "I picked " + growth.TITLES[outlook.topic].lower() + " for tonight’s practice at your request."
            return (
                growth.REASONS[outlook.basis]
                + " I’m considering a test on "
                + growth.TITLES[outlook.topic].lower()
                + " tonight."
            )
        return pieces[0] + " I don’t have another verified review to name right now."
    if request == "signal":
        live = _live()
        meaning = "The flashes mark changes in my work. I can’t see individual model neurons."
        if not live:
            return meaning + " I don’t see another active lane right now."
        return meaning + " " + _step(*next(iter(live.items())))
    key = _selection(path)
    if isinstance(key, str) and key.startswith("lesson."):
        topic = key.split(".", 1)[1]
        outlook = growth.read()
        if topic in outlook.topics:
            detail = " ".join(list(outlook.describe(topic))[:6])
            return f"You selected my practice on {growth.TITLES[topic].lower()}. {detail}"
        return "You selected a practice topic. The underlying result is unavailable right now."
    if brief := _brief(key):
        return brief
    if key in _POINTS:
        if request == "light" and key != "reply":
            return "My light turns toward the point you select. " + _POINTS[key]
        return _POINTS[key]
    if key in _LANES:
        row = _live().get(key)
        if row:
            return _step(key, row)
        title, purpose, follow_up = _LANES[key]
        if request == "light":
            purpose = "My light follows that selection even when the lane is quiet. I don’t see an active step there."
        return f"You’ve selected {title}. {purpose} {follow_up}"
    if key == "activity" or request in ("notice", "light"):
        live = _live()
        if live:
            lane = next(iter(live))
            lead = "You’re on Live activity. " if key == "activity" else ""
            if request == "light":
                lead += "A flash marks a change of step. "
            return lead + _step(lane, live[lane])
        if request == "light":
            return "The blue speech bubble follows chat focus. A brief flash marks a new step. Green means I’m working. In the map, the blue glint points toward your selection."
        if key == "activity":
            return "You’re on Live activity. I don’t see other work in progress. Open a lane while it’s active to see its timing."
    if key == "compact":
        return "I’m in compact view. Open my map and select a point so I can tell you what it represents."
    return "I can’t verify a selected point on my map right now. Select a point there and ask me again."
