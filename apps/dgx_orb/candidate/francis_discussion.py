"""A short-lived, local reading for an explicitly sent, discussion-only turn.

Only Ticket.text is intended for sharing. The selection, source label, version
and clock stay on the DGX. A ticket never authorizes a send or an action.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
import re
import time

from francis_workspace import BOARDS, MAX_CASES, digest

MAX_AGE = 120
STALE = "Clear the draft, refresh in Focus and choose Discuss on a card marked Blocked or In review."
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_VERSION = re.compile(r"[0-9a-f]{64}")
_TOPICS = {}
_STATUS = {
    "done": "marked done",
    "blocked": "marked blocked",
    "running": "marked running",
    "queued": "listed as queued",
    "unknown": "unverified",
}
_PREREQUISITES = {**_STATUS, "review": "in review"}
_COVERAGE = {
    "": "Coverage is unconfirmed.",
    "self": "I'm listed for coverage.",
    "delegate": "A delegate is listed for coverage.",
}
_FAILURES = (AttributeError, KeyError, OSError, OverflowError, RuntimeError, TypeError, ValueError)


def _check(ok):
    if not ok:
        raise ValueError(STALE)


def _age(stamp):
    _check(type(stamp) in (int, float))
    age = time.time() - stamp
    _check(0 <= age < MAX_AGE and datetime.fromtimestamp(stamp).date() == date.today())
    return age


def _dependencies(states):
    counts = Counter(states)
    if not counts:
        return "No direct prerequisites are recorded."

    def clause(n, label):
        return f"{n} {'is' if n == 1 else 'are'} {label}"

    parts = [clause(counts[k], v) for k, v in _PREREQUISITES.items() if counts[k]]
    total = sum(counts.values())
    if len(parts) == 1:
        return f"{total} direct prerequisite{'s' if total != 1 else ''} " + parts[0].split(" ", 1)[1] + "."
    return f"Of {total} direct prerequisites, " + ", ".join(parts[:-1]) + " and " + parts[-1] + "."


def _describe(view, key):
    scope, items, cases = view["scope"], view["items"], view["cases"]
    _check(
        type(scope) is str
        and scope in ("default", "artcraft-repairs")
        and view["name"] == BOARDS[scope]
        and view["state"] == "current"
        and view["live"] is True
        and _VERSION.fullmatch(view["key"])
        and type(key) is str
        and _ID.fullmatch(key)
    )
    _age(view["read_at"])
    _age(view["observed"])
    _check(
        view["observed"] <= view["read_at"]
        and len(items) == len(cases) <= MAX_CASES
        and items == {c["id"]: c for c in cases}
    )
    selected = items[key]
    state = selected["raw_status"]
    # Horizon groups several queue states. Only the explicit review state
    # permits this route, never ready, scheduled, triage or an ordinary todo.
    _check(
        type(state) is str
        and (state, selected["status"]) in (("blocked", "blocked"), ("review", "queued"))
        and selected in view["open"]
    )
    links = selected["depends"]
    _check(type(links) is list and len(links) == len(set(links)) and key not in links)
    records = []
    for k in [key, *links]:
        r = items[k]
        _check(
            type(k) is str
            and _ID.fullmatch(k)
            and r["id"] == k
            and r["board"] == scope
            and r["local"] is False
            and r["observed"] == view["observed"]
            and _VERSION.fullmatch(r["revision"])
            and r["status"] in _STATUS
        )
        # A fresh snapshot stamps a new observation time. Everything else on
        # this card and its direct prerequisites must still match the preview.
        records.append({name: value for name, value in r.items() if name != "observed"})
    owner = selected["owner"]
    _check(owner in _COVERAGE and (not owner or selected["coverage_state"] == "current"))
    title = _TOPICS.get((scope, key), "Blocked work" if state == "blocked" else "In review")
    observed = "Hermes marks it blocked." if state == "blocked" else "Hermes shows it in review."
    topic = title if (scope, key) in _TOPICS else "this item"

    def dependency(k):
        item = items[k]
        if item["raw_status"] == "review":
            _check(item["status"] == "queued")
            return "review"
        return item["status"]

    deps = _dependencies(dependency(k) for k in links)
    text = (
        f"Help me review {topic}. {observed} {deps} {_COVERAGE[owner]} "
        "What should I verify first? Discussion only. Do not act or grant access."
    )
    _check(len(text) <= 360)
    return state, title, text, digest([scope, key, view["key"], records])


@dataclass(frozen=True, slots=True, init=False, repr=False)
class Ticket:
    scope: str
    key: str
    state: str
    title: str
    source: str
    text: str
    revision: str
    read_at: float
    _version: str
    _stamp: str
    _deadline: float

    def __init__(self, model, view, key):
        try:
            state, title, text, stamp = _describe(view, key)
            # A new ticket does not restart the age of the evidence.
            deadline = time.monotonic() + MAX_AGE - _age(view["observed"])
            for field, value in dict(
                scope=view["scope"],
                key=key,
                state=state,
                title=title,
                source=f"Hermes card {key}",
                text=text,
                revision=view["items"][key]["revision"],
                read_at=view["read_at"],
                _version=view["key"],
                _stamp=stamp,
                _deadline=deadline,
            ).items():
                object.__setattr__(self, field, value)
            self.validate(model)
        except _FAILURES:
            raise ValueError(STALE) from None

    @property
    def version(self):
        return self._version

    def remaining_ms(self):
        return max(1, int(1000 * (self._deadline - time.monotonic())))

    def _check_view(self, view):
        _check(
            view["scope"] == self.scope
            and view["key"] == self._version
            and view["items"][self.key]["revision"] == self.revision
            and self.source == f"Hermes card {self.key}"
            and _describe(view, self.key) == (self.state, self.title, self.text, self._stamp)
        )

    def validate(self, model):
        self.checked_view(model)
        return True

    def checked_view(self, model):
        """Re-read before each release and on return. An expired ticket cannot renew itself."""
        try:
            _age(self.read_at)
            _check(time.monotonic() < self._deadline)
            view = model.fresh(dict(scope=self.scope, name=BOARDS[self.scope], key=self._version))
            self._check_view(view)
            _age(self.read_at)
            _check(time.monotonic() < self._deadline)
            return view
        except _FAILURES:
            raise ValueError(STALE) from None
