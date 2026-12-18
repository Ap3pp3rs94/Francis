"""Local decision provenance. No advice generation, agent calls or storage.

Only a recorded choice with explicitly saved guidance can enter this index.
A link means the same case or a recorded prerequisite. It does not establish
that the earlier decision applies now or that its outcome has been verified.
"""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
import time

from francis_decisions import key as decision_key
import francis_decisions as _decisions


# A running pre-upgrade controller may load this panel on demand.
# Leave its history readable with no inferred links until a normal relaunch.
def current(view, row):
    return row.get("updated_at", row.get("decided_at", 0)) <= time.time() and getattr(
        _decisions, "current", lambda view, row: False
    )(view, row)


@dataclass(frozen=True)
class Receipt:
    scope: str
    view_key: str
    selected: str
    decision_id: str
    version: int
    distance: int | None
    decided_at: float

    @property
    def relation(self):
        if self.distance is None:
            return "Other guidance in this workspace"
        if not self.distance:
            return "This item"
        if self.distance == 1:
            return "Direct prerequisite"
        return f"Prerequisite · {self.distance} links away"

    @property
    def date(self):
        try:
            return datetime.fromtimestamp(self.decided_at).strftime("%b %-d, %Y")
        except (OverflowError, ValueError, OSError):
            return "Date unavailable"


@dataclass(frozen=True)
class Index:
    linked: tuple[Receipt, ...]
    other: tuple[Receipt, ...]
    excerpt: str
    # Keep only the repeated receipt sets. Choice text is used to build
    # these transient groups but must never be stored as a group key here.
    _repeats: tuple[tuple[Receipt, ...], ...] = field(default=(), repr=False)

    @property
    def linked_count(self):
        return len(self.linked) - sum(len(g) - 1 for g in self._repeats if g[0].distance is not None)

    @property
    def other_count(self):
        return len(self.other) - sum(len(g) - 1 for g in self._repeats if g[0].distance is None)

    def related(self, ref):
        """Guided occurrences of this decision, newest decision first."""
        if type(ref) is not Receipt or ref not in (self.other if ref.distance is None else self.linked):
            raise ValueError("Saved guidance changed. Refresh before continuing.")
        return next((g for g in self._repeats if ref in g), (ref,))


def _distances(view, selected):
    """Shortest path through the current workspace. Never infer links by title."""
    scope, items = view["scope"], view["items"]
    if selected not in items:
        raise ValueError("Select a current item first.")
    queue = deque([selected])
    distances = {selected: 0}
    while queue:
        key = queue.popleft()
        row = items[key]
        if row["id"] != key or row["board"] != scope:
            raise ValueError("Refresh this workspace before inspecting its guidance.")
        if view["state"] != "current":
            continue  # even an apparently short link may be stale
        for parent in row["depends"]:
            if parent in items and parent not in distances:
                distances[parent] = distances[key] + 1
                queue.append(parent)
    return distances


def index(view, selected, history):
    distances = _distances(view, selected)
    scope = view["scope"]
    linked, other = [], []
    by_id = {}
    for row in history:
        if row["scope"] != scope or row["id"] in by_id:
            raise ValueError("Refresh this workspace before inspecting its guidance.")
        by_id[row["id"]] = row
        if (
            not row["choice"]
            or row["superseded"]
            or not row["principle"]
            or row.get("updated_at", row["decided_at"]) > time.time()
        ):
            continue
        distance = distances.get(row["case_id"]) if current(view, row) else None
        group = other if distance is None else linked
        group.append(Receipt(scope, view["key"], selected, row["id"], row["version"], distance, row["decided_at"]))
    linked.sort(key=lambda item: (item.distance, -item.decided_at))
    other.sort(key=lambda item: -item.decided_at)
    # Keep unrelated text out of the selected item's summary. The full text
    # of one decision is read again only on deliberate inspection.
    excerpt = ""
    if linked:
        text = " ".join(by_id[linked[0].decision_id]["principle"].split())
        excerpt = text[:83].rstrip() + "…" if len(text) > 84 else text
    # All decisions from one case have the same distance. Group after
    # sorting and filtering so one-time choices cannot enter a group and
    # each original receipt remains directly inspectable and editable.
    groups = {}
    for ref in (*linked, *other):
        identity = decision_key(by_id[ref.decision_id])
        groups.setdefault(identity, []).append(ref)
    repeats = tuple(tuple(g) for g in groups.values() if len(g) > 1)
    return Index(tuple(linked), tuple(other), excerpt, repeats)


def inspect(view, selected, history, ref):
    """A receipt can only open a still-current version in its original scope."""
    book = index(view, selected, history)
    if type(ref) is not Receipt or ref not in (book.other if ref.distance is None else book.linked):
        raise ValueError("Saved guidance changed. Refresh before continuing.")
    return next(row.copy() for row in history if row["id"] == ref.decision_id)
