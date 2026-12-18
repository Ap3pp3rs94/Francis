"""A short-lived review for the owner in Francis Home, separate from map packets.

A saved lesson can be inspected at its source. Names, decisions, guidance,
workspace identifiers and worker responses never become conversation text.
"""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
import time

from francis_discussion import MAX_AGE
from francis_guidance import index
from francis_hive_review import review as independent, PROBLEM
from francis_workspace import digest, rehearse

STALE = "This decision or preview changed. Clear the draft and review it again in Home."
PAUSED = "Review stopped. The draft is still local."
_NOW = {"blocked": "blocked", "queued": "planned", "running": "in progress", "unknown": "unverified"}
_FUTURE = {
    "restored": "completion assumed only for this preview",
    "blocked": "still blocked",
    "unknown": "the evidence is incomplete",
    "waiting": "waiting on a prerequisite",
    "away": "needs you if the work falls in this window",
    "later": "due after your return, with preparation time unknown",
    "covered": "an owner is listed, but delivery is unconfirmed",
}


def _check(value):
    if not value:
        raise ValueError(STALE)


@dataclass(frozen=True, slots=True)
class Scenario:
    days: int
    away: bool
    done: frozenset
    backups: frozenset

    def check(self, view):
        _check(
            type(self.days) is int
            and self.days in (7, 30, 90)
            and type(self.away) is bool
            and type(self.done) is frozenset
            and type(self.backups) is frozenset
            and self.done.isdisjoint(self.backups)
        )
        eligible = {r["id"] for r in view["open"]}
        _check(
            self.done | self.backups <= eligible
            and all(view["items"][k]["owner"] in ("", "self") for k in self.backups)
        )


BASE = Scenario(30, True, frozenset(), frozenset())


def _reading(model, view, key, choice):
    row = view["items"][key]
    _check(
        view["state"] == "current"
        and row in view["open"]
        and row["status"] in _NOW
        and row["board"] == view["scope"]
        and row["id"] == key
        and type(choice) is Scenario
    )
    choice.check(view)
    history = model.memory.history(view["scope"])
    advice = model._review(view, key, history)
    guidance = index(view, key, history)
    linked = guidance.linked
    # Bind even corrections that leave the same text, including a correction
    # followed by undo. No lesson text goes into the ticket.
    versions = [(ref.decision_id, ref.version) for ref in linked]
    selected = [(r["id"], r["version"]) for r in history if r["case_id"] == key]
    signature = digest(
        [
            key,
            view["key"],
            advice["binding"],
            advice["revision"],
            versions,
            selected,
            choice.days,
            choice.away,
            sorted(choice.done),
            sorted(choice.backups),
        ]
    )
    return signature, advice, guidance.linked_count


@dataclass(frozen=True, slots=True, repr=False)
class Plan:
    scope: str
    name: str
    key: str
    version: str
    origin: str
    choice: Scenario
    signature: str
    read_at: float
    deadline: float

    @classmethod
    def open(cls, model, view, key, origin, choice=BASE, expected=None):
        _check(origin in ("focus", "shadow", "outlook") and (origin == "outlook" or choice == BASE))
        stamp = min(view["read_at"], view["observed"])
        age = time.time() - stamp
        _check(0 <= age < MAX_AGE and date.fromtimestamp(stamp) == date.today())
        fresh = model.fresh(view)
        signature, tip, _ = _reading(model, fresh, key, choice)
        if expected is not None:
            _check(expected == tip["binding"])
        return cls(
            view["scope"],
            view["name"],
            key,
            view["key"],
            origin,
            choice,
            signature,
            stamp,
            time.monotonic() + MAX_AGE - age,
        )

    def remaining_ms(self):
        return max(1, int((self.deadline - time.monotonic()) * 1000))

    def _current(self):
        _check(
            0 <= time.time() - self.read_at < MAX_AGE
            and date.fromtimestamp(self.read_at) == date.today()
            and time.monotonic() < self.deadline
        )

    def read(self, model):
        self._current()
        fresh = model.fresh(dict(scope=self.scope, name=self.name, key=self.version))
        signature, tip, count = _reading(model, fresh, self.key, self.choice)
        _check(signature == self.signature)
        self._current()
        return fresh, tip, count

    def validate(self, model):
        self.read(model)
        return True

    @property
    def text(self):
        if self.origin == "outlook":
            return (
                f"How does this {self.choice.days}-day scenario change the selected item? "
                "Compare it with the recorded plan. Local review only."
            )
        return "What would you check before I decide on this item? Include the 30-day outlook. Local review only."

    @property
    def title(self):
        return "Scenario" if self.origin == "outlook" else "Decision"

    @property
    def source(self):
        return (
            "Return to this preview in Living Future" if self.origin == "outlook" else "Review this item in Shadow Mode"
        )

    def matches(self, home):
        if (
            not home
            or home.closed
            or home.dialog
            or not home.view
            or home.scope != self.scope
            or home.selected != self.key
            or home.tab != self.origin
            or home.view["key"] != self.version
        ):
            return False
        return self.origin != "outlook" or (not home.comparing and self.choice == scenario(home))


def scenario(home):
    return Scenario(home.days, home.away, frozenset(home.assume), frozenset(home.covering))


def _projection(view, key, choice, day):
    rows = rehearse(view, choice.days, choice.away, choice.done, day, covering=choice.backups)
    from francis_scenario_check import verify

    verify(view, rows, day, days=choice.days, away=choice.away, completed=choice.done, covering=choice.backups)
    selected = rows[key]
    label = _FUTURE[selected["state"]]
    prior = selected["without_assumptions"]
    if selected["coverage_assumed"]:
        if selected["state"] == "covered":
            label = "a backup is assumed, with no change to the assignment"
        elif selected["state"] == "blocked":
            label += " even with a backup"
        else:
            label += ". A backup is assumed for this item only"
    if selected["state"] != prior:
        label = f"{_FUTURE[prior]} → {label}"
    if selected["coverage_dependency"]:
        label += ". A prerequisite has a simulated backup"
    if not selected["due"] and selected["state"] != "restored":
        label += ". No verified due date"
    return selected, label


_CHANGE = {
    "away": "you may need to step in",
    "covered": "the plan would list an owner",
    "unknown": "the outcome would be uncertain",
    "later": "its deadline falls after the window",
    "blocked": "it would be blocked",
    "waiting": "it would wait on a prerequisite",
    "restored": "completion would still be assumed",
}


def _stress(choice, answer):
    lines = []
    for keys, kind, field in ((choice.backups, "backup", "no_backups"), (choice.done, "completion", "no_completions")):
        if not keys:
            continue
        outcome = answer[field]
        if outcome == answer["state"]:
            continue
        effect = _CHANGE[outcome]
        name = kind if len(keys) == 1 else kind + "s"
        lines.append(f"Without the assumed {name}, {effect}.")
    if not lines and (choice.done or choice.backups):
        lines.append(
            "Removing either group alone leaves this status unchanged."
            if choice.done and choice.backups
            else "The assumption does not change this status."
            if len(choice.done | choice.backups) == 1
            else "Removing the assumptions leaves this status unchanged."
        )
    return " ".join(lines)


def _preview(view, key, choice, day, answer):
    selected, label = _projection(view, key, choice, day)

    def state(option):
        return _projection(view, key, option, day)[0]["state"]

    # Both workers cover the selected chain. The separate whole-plan verifier
    # must also agree, including when an assumption is on an unrelated branch.
    expected = dict(
        state=selected["state"],
        period=selected["period"],
        path=selected["path"],
        prior=selected["without_assumptions"],
        no_backups=state(replace(choice, backups=frozenset())) if choice.backups else selected["state"],
        no_completions=state(replace(choice, done=frozenset())) if choice.done else selected["state"],
    )
    _check(answer == expected)
    assumptions = []
    if choice.backups:
        assumptions.append(f"{len(choice.backups)} assumed backup" + ("s" if len(choice.backups) > 1 else ""))
    if choice.done:
        assumptions.append(f"{len(choice.done)} assumed completion" + ("s" if len(choice.done) > 1 else ""))
    suffix = " · " + ", ".join(assumptions) if assumptions else ""
    end = day + timedelta(days=choice.days - 1)
    return (
        f"**Preview only** · {day:%d %b} – {end:%d %b %Y} · "
        f"{'away' if choice.away else 'available'}{suffix}\n{label[0].upper() + label[1:]}. " + _stress(choice, answer)
    )


def _recorded(view, key, day, origin):
    # Detect the specific reason before narrowing a recorded review. Never
    # accept a projection mismatch or relax a Living Future verification.
    from graphlib import TopologicalSorter, CycleError
    from francis_scenario_check import _index

    facts = _index(view)
    try:
        tuple(TopologicalSorter({k: r.parents for k, r in facts.items()}).static_order())
    except CycleError:
        if origin == "outlook":
            raise
        branch = set()
        frontier = [key]
        while frontier:
            k = frontier.pop()
            if k in branch:
                continue
            branch.add(k)
            frontier.extend(facts[k].parents)
        _check(all(not view["items"][k].get("unverified_parent") for k in branch))
        scoped = dict(scope=view["scope"], state="current", cases=[r for r in view["cases"] if r["id"] in branch])
        return (*_projection(scoped, key, BASE, day), True)
    return (*_projection(view, key, BASE, day), False)


def review(ticket, model, cancel):
    """Validate the recorded forecast independently and clearly separate the simulation."""
    try:
        if cancel.is_set():
            return False, PAUSED
        _check(type(ticket) is Plan)
        view, tip, links = ticket.read(model)
        choice = ticket.choice
        custom = ticket.origin == "outlook" and choice != BASE
        if custom:
            # Do not send an invalid scenario to a role, even for a partial check.
            _projection(view, ticket.key, choice, date.today())
            request = dict(days=choice.days, away=choice.away, done=choice.done, backups=choice.backups)
            result = independent(model, view, ticket.key, cancel, preview=request)
        else:
            result = independent(model, view, ticket.key, cancel)
        if cancel.is_set():
            return False, PAUSED
        if result["state"] not in ("agree", "uncertain"):
            return False, PROBLEM.get(result["state"], STALE)
        _check(
            result["authority_claim"] is False
            and result["scope"] == ticket.scope
            and result["selection"] == ticket.key
            and result["view_key"] == ticket.version
            and view["read_at"] <= result["observed"] <= result["seen"] <= time.time()
        )
        observed = datetime.fromtimestamp(result["observed"])
        day = observed.date()
        _check(day == date.today() and result["day"] == day.isoformat())
        row = view["items"][ticket.key]
        baseline, label, partial = _recorded(view, ticket.key, day, ticket.origin)
        _check(result["baseline"] == baseline["state"] and result["period"] == baseline["period"])
        now = "in review" if row["raw_status"] == "review" else _NOW[row["status"]]
        recorded = "Local plan" if row["local"] else "Hermes"
        check = "Both checks agree." if result["state"] == "agree" else "The independent check found missing evidence."
        if partial:
            check = "Selected chain only. A loop elsewhere prevents a full forecast."
        parts = [
            f"**{recorded}** · {observed:%d %b, %H:%M} · {now}\n{tip['recommendation']} {tip['reason']}",
            f"**30 days away** · {label}. {check}",
        ]
        if custom:
            parts.append(_preview(view, ticket.key, choice, day, result["preview"]).rstrip())
        if not partial:
            from francis_timing import notice

            warning = notice(view, ticket.key, day, choice.days, choice.done)
            if warning:
                parts.append(warning)
        parts.append("**Before deciding** · " + tip["dissent"])
        if links:
            parts.append(
                ("One linked decision has" if links == 1 else f"{links} linked decisions have")
                + " saved guidance. Review it in Home."
            )
        ticket.validate(model)
        if cancel.is_set():
            return False, PAUSED
        return True, "\n\n".join(parts)
    except (KeyError, ValueError, OSError, RuntimeError, TypeError, AttributeError, OverflowError):
        return False, STALE
