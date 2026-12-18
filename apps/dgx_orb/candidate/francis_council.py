"""Local, on-demand decision checks. No dispatch, model, polling or persistence.

Use one workspace's snapshot and confirmed principles. Only structured fields
affect recommendations. User text is never interpreted or copied to findings.
A scenario informs the challenge, never the observed state of a task.
"""

from datetime import date
import math
import os

MAX_CASES = 256
MAX_LINKS = 1024
_MODE = "Local checks"
_STATES = {"blocked", "queued", "running", "done", "unknown"}
_FORECAST = {
    "blocked": "The scenario keeps this blocked.",
    "waiting": "The scenario depends on earlier work.",
    "away": "The scenario depends on you if this work is needed.",
    "covered": "The scenario identifies an owner.",
    "done": "The scenario uses the recorded completion.",
    "restored": "Completion is hypothetical in this scenario.",
    "later": "The scenario places this after the absence.",
    "unknown": "The scenario has unresolved evidence.",
}


# No installation-specific card aliases in the public build.
_BLOCKERS = {}


def _valid_key(value):
    return type(value) is str and 0 < len(value) <= 256 and value.isprintable() and bool(value.strip())


def _index(selected, rows):
    """Decline any ambiguous or mixed workspace rather than choose by title."""
    if (
        type(selected) is not dict
        or type(rows) not in (tuple, list)
        or not 0 < len(rows) <= MAX_CASES
        or not _valid_key(selected.get("board"))
        or not _valid_key(selected.get("id"))
    ):
        return None
    by_id = {}
    links = 0
    for item in rows:
        if type(item) is not dict or item.get("board") != selected["board"]:
            return None
        key, deps = item.get("id"), item.get("depends")
        if (
            not _valid_key(key)
            or key in by_id
            or not _valid_key(item.get("revision"))
            or type(deps) not in (tuple, list)
        ):
            return None
        links += len(deps)
        if links > MAX_LINKS or any(not _valid_key(k) for k in deps) or len(set(deps)) != len(deps):
            return None
        by_id[key] = item
    current = by_id.get(selected["id"])
    if current is None or any(
        current.get(k) != selected.get(k)
        for k in (
            "revision",
            "title",
            "owner",
            "reason",
            "due",
            "status",
            "raw_status",
            "local",
            "unverified_parent",
            "depends",
        )
    ):
        return None
    return by_id


def _scenario(selected, forecast):
    if (
        type(forecast) not in (tuple, list)
        or len(forecast) > MAX_CASES
        or any(type(r) is not dict or r.get("board") != selected["board"] for r in forecast)
    ):
        return None
    rows = [r for r in forecast if r.get("id") == selected["id"]]
    if len(rows) == 1 and rows[0].get("revision") == selected["revision"]:
        state = rows[0].get("state")
        if type(state) is str and state in _FORECAST:
            return state
    return None


def _due(text):
    if type(text) is str and len(text) == 10:
        try:
            if date.fromisoformat(text).isoformat() == text:
                return text
        except ValueError:
            pass
    return ""


def _next(status, owner, missing, open_deps, due):
    if status == "unknown":
        return "Check the source before planning work.", "The current status is unconfirmed."
    if status == "done":
        return "Compare the recorded result with the original goal.", "The record is marked done."
    if missing:
        return "Find the missing prerequisite records first.", "Some linked work is outside this reading."
    if open_deps:
        return "Review the unfinished prerequisites first.", "At least one linked prerequisite is unconfirmed or open."
    if status == "blocked":
        return "Check the latest evidence to see what would clear the blocker.", "The record is marked blocked."
    if owner == "self":
        return "Prepare a handoff and name a backup.", "You are responsible for this open item."
    if owner != "delegate":
        return "Confirm who owns the next step.", "Coverage is unconfirmed."
    if status == "running":
        return "Check the latest progress with the delegate.", "The record reports work in progress."
    if not due:
        return "Agree on a check-in date with the delegate.", "No due date is confirmed."
    return "Confirm that the delegate can cover the due date.", "A date and a delegate are recorded."


def _challenge(scenario, status, open_deps, missing, due):
    if scenario == "restored":
        return "Check the real result before relying on the simulated completion."
    if status == "done":
        if open_deps or missing:
            return "Some prerequisites are unconfirmed. Verify the reported completion."
        return "A completion flag alone cannot confirm the outcome."
    if scenario == "waiting" and not open_deps:
        return "Trace the full chain before assuming a direct blocker."
    if scenario == "covered":
        return "Assignment alone does not establish capacity or acceptance."
    if scenario == "away" and not due:
        return "Without a date, this may fall outside your absence."
    if missing or scenario in (None, "unknown"):
        return "Missing evidence could change this recommendation."
    if open_deps:
        return "Verify the dependency still applies before delaying related work."
    if status == "blocked":
        return "Check whether a more recent result has already resolved the blocker."
    if scenario == "later":
        return "Check for preparation deadlines before the recorded due date."
    return "Validate the timing and backup plan with the person responsible."


def _role(name, finding, evidence):
    return dict(role=name, finding=finding, evidence=evidence)


def review(case, cases, forecast, principles=()):
    """Review a single current row. Supply principles from its own scope only."""
    index = _index(case, cases)
    if index is None:
        return dict(
            mode=_MODE,
            state="unavailable",
            roles=[],
            recommendation="Refresh this workspace and select the current item.",
            reason="This selection could not be matched to one bounded snapshot.",
            dissent="Review paused until the source is clear.",
        )
    key = case["id"]
    status = case.get("status")
    if type(status) is not str or status not in _STATES:
        status = "unknown"
    owner = case.get("owner")
    deps = set(case["depends"])
    missing = len(deps.difference(index))
    open_deps = sum(index[d].get("status") != "done" for d in deps if d in index)
    children = [r for k, r in index.items() if k != key and key in r["depends"]]
    pending = sum(r.get("status") != "done" for r in children)
    due = _due(case.get("due"))
    saved = (
        len(principles)
        if type(principles) in (list, tuple)
        and len(principles) <= 1024
        and all(type(s) is str and s[:512].strip() for s in principles)
        else None
    )
    scenario = _scenario(case, forecast)
    recommendation, reason = _next(status, owner, missing, open_deps, due)
    dissent = _challenge(scenario, status, open_deps, missing, due)
    if case.get("local") and case.get("unverified_parent") and status == "unknown":
        recommendation = "Open Edit plan and choose the prerequisite again, or select Independent."
        reason = "The original Hermes prerequisite could not be verified. Your saved plan is unchanged."
        dissent = "Confirm the original work before linking a replacement with the same name."
        missing = 1
    topic = _BLOCKERS.get((case["board"], key))
    if topic and status == "blocked" and case.get("raw_status", status) == "blocked" and not missing and not open_deps:
        recommendation, reason, challenge = topic
        if scenario != "restored":
            dissent = challenge

    if owner == "self":
        ownership = "You own this item."
    elif owner == "delegate":
        ownership = "A delegate is recorded."
    else:
        ownership = "No confirmed backup or personal assignment."
    if missing:
        engineering = "Recover the missing links before assessing readiness."
    elif open_deps:
        engineering = "Check the linked work before relying on it."
    elif deps:
        engineering = "All recorded prerequisites are marked done."
    else:
        engineering = "No prerequisites appear in this reading."
    roles = [
        _role("Chief of Staff", recommendation, reason),
        _role(
            "Operations",
            "Check the impact on follow-up work." if pending else "No open follow-up is visible here.",
            f"Direct follow-ups in this reading · {len(children)} total · {pending} without a done mark",
        ),
        _role(
            "Engineering",
            engineering,
            f"Prerequisites · {len(deps)} total · {open_deps} unresolved · {missing} missing",
        ),
        _role("Personal Assistant", ownership, f"Due {due}" if due else "No verified due date"),
        _role(
            "Financial Analyst",
            "Check whether linked commitments carry delay costs."
            if pending
            else "Check costs before committing resources.",
            "No verified costs or budget in this reading",
        ),
        _role(
            "Research",
            "Compare your saved guidance with the current evidence."
            if saved
            else "Check the source for a precedent before generalizing.",
            f"Confirmed principles supplied · {saved}" if saved is not None else "Guidance unavailable",
        ),
        _role("Independent Reviewer", dissent, _FORECAST.get(scenario, "No matching scenario evidence")),
    ]
    return dict(mode=_MODE, state="current", recommendation=recommendation, reason=reason, dissent=dissent, roles=roles)


def _memory():
    fields = {}
    try:
        with open("/proc/meminfo", "rb") as stream:
            for row in stream.read(16384).splitlines():
                words = row.split()
                if words and words[0] in (b"MemTotal:", b"MemAvailable:"):
                    if len(words) != 3 or words[2] != b"kB" or not words[1].isdigit() or len(words[1]) > 18:
                        return None, None
                    fields[words[0]] = int(words[1])
        total, available = fields[b"MemTotal:"], fields[b"MemAvailable:"]
        if total >= 1024 and 0 <= available <= total:
            return total // 1024, available // 1024
    except (OSError, KeyError, ValueError):
        pass
    return None, None


def health():
    """One host reading. No GPU estimate, model probes, worker inspection or reservation."""
    total, available = _memory()
    try:
        cpus = os.cpu_count()
    except OSError:
        cpus = None
    try:
        load = os.getloadavg()[0]
        if load < 0 or not math.isfinite(load):
            load = None
    except (AttributeError, OSError):
        load = None
    stats = []
    if cpus:
        stats.append(f"{cpus} logical CPUs")
    if load is not None:
        stats.append(f"1 min load {load:.1f}")
    if total is not None:
        stats.append(f"{available / 1024:.1f} of {total / 1024:.1f} GiB available")
    state = "current" if len(stats) == 3 else "limited" if stats else "unavailable"
    budget = "7 checks on demand · one item at a time · no background workers"
    if (load is not None and cpus and load >= cpus) or (total and available < total * 0.10):
        budget += ". Defer heavy work while resources are tight."
    elif state != "current":
        budget += ". Host capacity is uncertain."
    return dict(
        state=state,
        summary=" · ".join(stats) or "Host readings unavailable",
        budget=budget,
        logical_cpus=cpus,
        load_1m=load,
        memory_total_mib=total,
        memory_available_mib=available,
    )
