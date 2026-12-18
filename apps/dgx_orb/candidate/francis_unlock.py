"""Local, read-only comparison of ONE additional prerequisite.

Finish the selected task hypothetically, retaining explicit preview completions.
For each remaining prerequisite ask how many *additional* direct queued or
running follow-ups would then have no unfinished recorded prerequisites.
This is a structural comparison. It grants no authority and predicts no delivery.
"""

from datetime import date
import hashlib
import json
import re
from typing import NamedTuple

from francis_horizon import MAX_CASES, MAX_LINKS


_ERROR = "A complete current reading of the selected workspace is required."
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_STATES = ("queued", "running", "blocked", "unknown", "done")


def _need(ok):
    if not ok:
        raise ValueError(_ERROR)


def _index(view, selected, done):
    """Do not silently turn truncated, unbound or missing links into zeroes."""
    _need(type(view) is dict and view.get("state") == "current")
    scope, rows, cards = view.get("scope"), view.get("cases"), view.get("items")
    _need(
        type(scope) is str
        and scope
        and type(cards) is dict
        and type(rows) is list
        and 0 < len(cards) == len(rows) <= MAX_CASES
        and type(selected) is str
        and selected in cards
    )
    edges = 0
    seen = set()
    for row in rows:
        _need(type(row) is dict)
        key = row.get("id")
        _need(
            type(key) is str
            and _ID.fullmatch(key)
            and key not in seen
            and row == cards.get(key)
            and row.get("board") == scope
            and row.get("status") in _STATES
            and row.get("owner") in ("", "self", "delegate")
            and not row.get("unverified_parent")
        )
        seen.add(key)
        due = row.get("due")
        _need(type(due) is str and (not due or date.fromisoformat(due).isoformat() == due))
        deps = row.get("depends")
        _need(
            type(deps) in (list, tuple)
            and len(deps) <= MAX_LINKS - edges
            and all(type(k) is str and k in cards for k in deps)
            and len(set(deps)) == len(deps)
        )
        edges += len(deps)
    _need(
        type(done) is frozenset
        and len(done) <= MAX_CASES
        and all(type(k) is str and k in cards and cards[k]["status"] != "done" for k in done)
    )
    return cards


def compare(view, selected, done=frozenset()):
    """Check exact sets on the original scoped IDs, without reading either worker.

    'leaders' ranks recorded links only. A blocked or unknown prerequisite can
    have many dependents. Keep those flags and upstream work in the result.
    Coverage and dates refer to current records, even in a backup scenario.
    """
    cards = _index(view, selected, done)
    assumed = done | {selected}
    before, omitted, many, loops = [], [], [], []
    gains = {}
    if cards[selected]["status"] != "done":
        for k in sorted(cards):
            row = cards[k]
            if k == selected or row["status"] not in ("queued", "running") or selected not in row["depends"]:
                continue
            if k in done:
                omitted.append(k)
                continue
            missing = [p for p in row["depends"] if p not in assumed and cards[p]["status"] != "done"]
            if not missing:
                before.append(k)
                continue
            for p in missing:
                if p != k:
                    gains.setdefault(p, [])
            if k in missing:
                loops.append(k)
            elif len(missing) == 1:
                gains[missing[0]].append(k)
            else:
                many.append(k)
    top = max(map(len, gains.values()), default=0)
    pool = sorted(gains)
    impacted = sorted(child for p in pool for child in gains[p])
    return dict(
        baseline=before,
        assumed=omitted,
        multiple=many,
        self_links=loops,
        gains={p: gains[p] for p in pool},
        leaders=[p for p in pool if top and len(gains[p]) == top],
        blocked=[p for p in pool if cards[p]["status"] == "blocked"],
        unknown=[p for p in pool if cards[p]["status"] == "unknown"],
        upstream=[
            p for p in pool if any(k not in assumed and cards[k]["status"] != "done" for k in cards[p]["depends"])
        ],
        unowned=[k for k in impacted if not cards[k]["owner"]],
        undated=[k for k in impacted if not cards[k]["due"]],
    )


def agrees(expected, aliases, *reports):
    """A count, first place, or equality of worker replies alone is insufficient."""
    if len(reports) != 2:
        return False

    def wire(keys):
        return sorted(aliases[k] for k in keys)

    encoded = {k: wire(v) for k, v in expected.items() if k != "gains"}
    encoded["gains"] = {aliases[k]: wire(v) for k, v in expected["gains"].items()}
    return all(type(r) is dict and r == encoded for r in reports)


def summary(comparison):
    """Operator text for a validated receipt. Never choose arbitrarily among ties."""
    leaders = comparison["leaders"]
    if not leaders:
        if comparison["multiple"] or comparison["self_links"]:
            return "No single extra completion would clear another follow-up."
        return "No other prerequisites remain for these follow-ups."
    count = len(comparison["gains"][leaders[0]])

    def number(n):
        return (
            ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")[n]
            if n <= 10
            else str(n)
        )

    if len(leaders) == 1:
        lead = "The first option"
    else:
        lead = number(len(leaders)).capitalize() + " options tie. " + ("Either" if len(leaders) == 2 else "Each")
    end = "follow-up" if count == 1 else "follow-ups"
    return f"{lead} would clear the last prerequisite for {number(count)} more {end}."


def binding(view, selected, preview):
    """Bind the whole preview locally, including assumptions outside the worker slice."""
    scope = [view["scope"], view.get("name"), view["key"], selected]
    if preview is not None:
        _need(type(preview) is dict and set(preview) == {"days", "away", "done", "backups"})
        _need(type(preview["days"]) is int and preview["days"] in (7, 30, 90) and type(preview["away"]) is bool)
        for key in ("done", "backups"):
            _need(type(preview[key]) is frozenset and len(preview[key]) <= MAX_CASES)
            _need(
                all(
                    type(k) is str and k in view["items"] and view["items"][k]["status"] != "done" for k in preview[key]
                )
            )
        _need(
            preview["done"].isdisjoint(preview["backups"])
            and all(view["items"][k]["owner"] in ("", "self") for k in preview["backups"])
        )
        scope.extend([preview["days"], preview["away"], sorted(preview["done"]), sorted(preview["backups"])])
    return hashlib.sha256(json.dumps(scope, separators=(",", ":")).encode()).hexdigest()


def checked(view, selected, receipt, *, now, monotonic, preview=None):
    """Use a freshly read view after checking the active selection and controller.

    This is only a consistency check. The UI must also require its own current
    receipt by identity and cancel on navigation, stop or loss of the operator.
    """
    _need(
        type(receipt) is dict
        and receipt.get("state") in ("agree", "uncertain")
        and receipt.get("authority_claim") is False
        and receipt.get("scope") == view["scope"]
        and receipt.get("selection") == selected
        and receipt.get("view_key") == view["key"]
        and receipt.get("day") == date.fromtimestamp(now).isoformat()
        and type(receipt.get("seen")) in (int, float)
        and 0 <= now - receipt["seen"] < 60
        and type(receipt.get("comparison_until")) in (int, float)
        and 0 < receipt["comparison_until"] - monotonic <= 60
        and receipt.get("comparison_key") == binding(view, selected, preview)
    )
    result = compare(view, selected, preview["done"] if preview is not None else frozenset())
    _need(result == receipt.get("comparison"))
    return result


def trial(view, selected, receipt, candidate, *, now, monotonic, preview=None):
    """Build a reversible pair of assumptions only after a deliberate choice.

    Never drop an existing backup to make a completion fit. A zero-gain option
    is still inspectable from the comparison but does not get a shortcut.
    """
    result = checked(view, selected, receipt, now=now, monotonic=monotonic, preview=preview)
    _need(type(candidate) is str and result["gains"].get(candidate))
    previous = preview or dict(days=30, away=True, done=frozenset(), backups=frozenset())
    done = previous["done"] | {selected, candidate}
    _need(done.isdisjoint(previous["backups"]))
    return dict(previous, done=done)


class Option(NamedTuple):
    key: str
    follows: tuple
    leader: bool
    blocked: bool
    unknown: bool
    upstream: bool
    unowned: tuple
    undated: tuple


def options(comparison):
    """Present all alternatives, including zeros. Stable IDs break display ties only."""
    gains = comparison["gains"]
    flags = {k: set(comparison[k]) for k in ("leaders", "blocked", "unknown", "upstream", "unowned", "undated")}
    return tuple(
        Option(
            parent,
            tuple(gains[parent]),
            parent in flags["leaders"],
            parent in flags["blocked"],
            parent in flags["unknown"],
            parent in flags["upstream"],
            tuple(k for k in gains[parent] if k in flags["unowned"]),
            tuple(k for k in gains[parent] if k in flags["undated"]),
        )
        for parent in sorted(gains, key=lambda p: (-len(gains[p]), p))
    )
