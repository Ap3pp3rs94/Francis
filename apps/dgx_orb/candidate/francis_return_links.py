"""Voluntary direct-prerequisite evidence for a single dated forecast.

The salted item fingerprints come from the existing lifetime-aware cohort.
Only their first 128 bits and one status code per edge leave memory. These
are pseudonyms, not encryption. A comparison describes two observations and
does not imply the time, cause, coverage or delivery of a change.
"""

from dataclasses import dataclass
import re

from francis_horizon import MAX_CASES, MAX_LINKS

_CODES = dict(queued="q", running="r", blocked="b", unknown="u", done="d")
_NAMES = {v: k for k, v in _CODES.items()}
_TOKEN = re.compile(r"[0-9a-f]{32}[qrbud]")


def _require(ok):
    if not ok:
        raise ValueError("The direct prerequisites could not be verified.")


def validate(rows):
    """Bound the entire graph and reconcile statuses with the saved open set."""
    states = {row["item"][:32]: _CODES[row["status"]] for row in rows}
    _require(len(states) == len(rows))
    total = 0
    for row in rows:
        links = row["links"]
        if links is None:
            continue
        _require(type(links) is list and len(links) <= MAX_CASES)
        total += len(links)
        _require(total <= MAX_LINKS)
        previous = ""
        for mark in links:
            _require(type(mark) is str and _TOKEN.fullmatch(mark))
            tag, code = mark[:-1], mark[-1]
            _require(previous < tag and states.get(tag, "d") == code)
            previous = tag
            states[tag] = code
        _require(len(states) <= MAX_CASES)


def snapshot(reading):
    """Never turn an unverifiable local-to-board reference into a removal."""
    known, labels, refs = {}, {}, {}
    for case, row in reading:
        key = case["id"]
        if (
            case.get("local") is True
            and "source_key" not in case
            or case.get("local") is False
            and type(case.get("source_key")) is str
            and re.fullmatch("[0-9a-f]{24}", case["source_key"])
        ):
            tag = row["item"][:32]
            _require(tag not in known)
            known[tag] = (key, case["status"])
            labels[key] = tag + _CODES[case["status"]]
    for case, _ in reading:
        key = case["id"]
        deps = case["depends"]
        if key not in labels or case.get("unverified_parent") or any(k not in labels for k in deps):
            refs[key] = None
        else:
            refs[key] = sorted(labels[k] for k in deps)
    return known, refs


@dataclass(frozen=True, slots=True, repr=False)
class Edge:
    key: str | None
    relation: str
    before: str | None
    now: str | None


@dataclass(frozen=True, slots=True, repr=False)
class Change:
    known: bool
    edges: tuple

    def guidance(self):
        if not self.known or any(e.relation == "unmatched" for e in self.edges):
            return "Check the original links before relying on the current plan."
        if any(e.relation == "added" and e.now == "blocked" for e in self.edges):
            return "A new prerequisite is blocked. Open it to check who can clear it and what they need."
        if any(e.relation != "removed" and e.now == "blocked" for e in self.edges):
            return "A prerequisite is blocked. Check what would clear it before moving on."
        if any(e.relation != "removed" and e.now != "done" for e in self.edges):
            return "Check the outstanding prerequisites. Only the current links affect today’s plan."
        return "No open direct prerequisites are listed now. Check the next step separately from delivery."

    def summary(self):
        if not self.known:
            return "Direct prerequisites unverified. The two readings cannot be matched reliably."
        counts = []
        for kind, label in (
            ("added", "added"),
            ("removed", "removed"),
            ("unmatched", "unmatched"),
            ("done", "now marked done"),
            ("open", "open again"),
            ("changed", "other status changes"),
        ):
            n = sum(e.relation == kind for e in self.edges)
            if n:
                counts.append("1 other status change" if kind == "changed" and n == 1 else f"{n} {label}")
        if not counts:
            return (
                "Direct prerequisites and their recorded statuses are unchanged."
                if self.edges
                else "No direct prerequisites in either reading."
            )
        return "Direct prerequisites    ·    " + "    ·    ".join(counts)


def compare(saved, now, known):
    """A removed edge needs a positive match to the same parent lifetime."""
    if now is None or saved is None:
        return Change(False, ())
    old = {v[:-1]: _NAMES[v[-1]] for v in saved}
    current = {v[:-1]: _NAMES[v[-1]] for v in now}
    result = []
    for tag in sorted(old.keys() | current.keys()):
        key, state = known.get(tag, (None, None))
        before = old.get(tag)
        if tag in current:
            _require(state == current[tag] and key is not None)
        if key is None:
            relation = "unmatched"
        elif tag not in current:
            relation = "removed"
        elif before is None:
            relation = "added"
        elif before == state:
            relation = "same"
        elif state == "done":
            relation = "done"
        elif before == "done" and state in ("queued", "running", "blocked"):
            relation = "open"
        else:
            relation = "changed"
        result.append(Edge(key, relation, before, state))
    order = ("unmatched", "added", "removed", "done", "open", "changed", "same")
    result.sort(key=lambda e: (order.index(e.relation), e.key or ""))
    return Change(True, tuple(result))
