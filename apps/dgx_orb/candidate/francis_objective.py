"""A working goal for one verified Home review. No actions or saved preferences."""

from datetime import date


def objective(ticket, view):
    """Use only structured evidence. The item title stays in its existing Home label.

    The coordinator verifies freshness before publication and on every inspection.
    Refuse mismatched readings here as well. No model prose or task text is a goal.
    """
    if (
        not ticket
        or view["state"] != "current"
        or ticket.scope != view["scope"]
        or ticket.view_key != view["key"]
        or ticket.day != date.fromtimestamp(view["read_at"])
        or ticket.status not in ("agree", "uncertain")
    ):
        return ""
    item = view["items"].get(ticket.key)
    if (
        not item
        or item["board"] != ticket.scope
        or item["id"] != ticket.key
        or item["status"] == "done"
        or item not in view["open"]
    ):
        return ""
    if any(
        k not in view["items"]
        or view["items"][k]["board"] != ticket.scope
        or view["items"][k]["status"] not in ("queued", "running")
        or ticket.key not in view["items"][k]["depends"]
        for k in ticket.released
    ):
        return ""
    finding = ticket.finding
    if finding is not None and (
        finding.authority_claim is not False
        or finding.source != ticket.key
        or finding.scope != ticket.scope
        or finding.version != ticket.view_key
        or finding.day != ticket.day
    ):
        return ""
    if ticket.trial == "diagnostic":
        if item.get("unverified_parent"):
            return (
                "I want to pin down what has to happen first. The original prerequisite is unverified. "
                "I’d check whether the linked record still describes the work this depends on."
            )
        return (
            "I want a sequence we can trust. The plan has conflicting prerequisite records. "
            "I’d first compare the links with what’s actually marked complete."
        )
    if not finding or ticket.trial not in ("completion", "backup"):
        return ""
    if ticket.limited or ticket.status == "uncertain" or item["status"] == "unknown":
        why = (
            "The timeline is incomplete."
            if ticket.limited
            else "The current status is unknown."
            if item["status"] == "unknown"
            else "The independent review found a gap in the evidence."
        )
        return (
            f"I want to establish where this work stands. {why} "
            "I’d look for a dated update that confirms the last completed step."
        )

    count = len(ticket.released)
    impact = (
        "This is the last open prerequisite for one follow-up."
        if count == 1
        else f"This is the last open prerequisite for {count} follow-ups."
    )
    if item["status"] == "blocked":
        why = impact if count else "This item is still marked blocked."
        return (
            f"I want to find a way past this block. {why} "
            "I’d first identify what would clear it and who can verify that."
        )
    if count:
        if any(view["items"][k]["owner"] != "delegate" for k in ticket.released):
            return (
                f"I want the next steps covered if you’re away. {impact} "
                "I’d start with the work that still depends on you or has no confirmed owner."
            )
        return (
            f"I want the next steps ready when this work finishes. {impact} "
            "I’d check whether each delegate can start when needed."
        )
    if finding.choice == "dependency":
        return (
            "I want a clear starting point. An unfinished prerequisite stands in the way. "
            "I’d trace the chain to the first step that can move independently."
        )
    days = (date.fromisoformat(item["due"]) - ticket.day).days if item["due"] else None
    if days is not None and days < 0:
        return (
            "I want a realistic finish date. The deadline has passed and the work is still open. "
            "I’d first check what remains and how long it should take."
        )
    if days is not None and days <= 7:
        when = "today" if not days else "tomorrow" if days == 1 else f"in {days} days"
        return (
            f"I want to keep this work on schedule. It’s due {when}. "
            "I’d check who can finish the remaining steps in time."
        )
    if ticket.trial == "backup" or finding.choice == "backup":
        why = "The plan depends on you." if item["owner"] == "self" else "There’s no confirmed owner."
        return f"I want this work covered if you’re away. {why} I’d check who can take it on and when they can start."
    if item["owner"] == "delegate":
        return (
            "I want a handoff we can count on. The plan names a delegate. "
            "I’d check whether they accepted the work and have time to finish it."
        )
    if days is not None:
        return (
            f"I want to keep this work on schedule. It’s due in {days} days. "
            "I’d compare the time left with the preparation still needed."
        )
    return (
        "I want a clear finish line. This work is open with no confirmed deadline. "
        "I’d first identify what would count as complete and when it’s needed."
    )
