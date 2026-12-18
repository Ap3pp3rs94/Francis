"""One in-memory view of the owner's saved decisions in the selected workspace.

Search reads only the already selected snapshot. Only explicit guidance may
reach current work. A link describes provenance and confers no authority.
"""

import time
import unicodedata

from francis_decisions import Group, group_rows
import francis_decisions as _decisions

# A running pre-upgrade controller may load this panel on demand.
# Leave its history readable with no inferred links until a normal relaunch.
current = getattr(_decisions, "current", lambda view, row: False)
from francis_guidance import _distances  # noqa: E402


_FIELDS = ("title", "recommendation", "reason", "choice", "choice_reason", "principle", "outcome")
_STALE = "This workspace or its decisions changed. Refresh before continuing."
_MODES = ("all", "guidance", "choices", "proposals", "outcomes")
_ERRORS = (ValueError, OSError, RuntimeError, TypeError, KeyError, AttributeError)


def _require(value):
    if not value:
        raise ValueError(_STALE)


def _fold(text):
    # Treat canonical equivalents and ordinary whitespace alike. A query
    # is always a literal substring within a single visible text field.
    return " ".join(unicodedata.normalize("NFC", text.casefold()).split())


def _guidance(row):
    return bool(row["choice"] and not row["superseded"] and row["principle"])


def _include(row, mode):
    if mode == "all":
        return True
    if mode == "guidance":
        return _guidance(row)
    if mode == "proposals":
        return not row["choice"]
    if mode == "choices":
        return bool(row["choice"])
    return bool(row["choice"] and row["outcome"])


def _future(rows):
    # Keep dated history available. An edit ahead of the local clock
    # cannot establish guidance for current work until its date is valid.
    now = time.time()
    return frozenset(r["id"] for r in rows if _guidance(r) and r["updated_at"] > now)


def _destinations(view, rows, future=None):
    if view["state"] != "current":
        return {}
    # Invert the exact same shortest paths as Shadow Mode, once per open
    # item, independent of the number of decisions on a prerequisite.
    if future is None:
        future = _future(rows)
    eligible = [r for r in rows if _guidance(r) and r["id"] not in future and current(view, r)]
    wanted = {r["case_id"] for r in eligible}
    if not wanted:
        return {}
    by_source = {}
    for item in view["open"]:
        target = item["id"]
        for source, distance in _distances(view, target).items():
            if source in wanted:
                by_source.setdefault(source, []).append((target, distance))
    # Stable sort preserves the owner's Focus order for ties.
    links = {k: tuple(sorted(dest, key=lambda p: p[1])) for k, dest in by_source.items()}
    # Two entries for a reused ID may have different destinations.
    return {r["id"]: links.get(r["case_id"], ()) for r in eligible}


def _identity(model, view):
    return (model.root, view["scope"], view["name"], view["key"], view["state"])


def _projection(view):
    # A new read gives Hermes rows a new observation timestamp even when
    # the source revision, order and every displayed fact stayed the same.
    def fields(item):
        return {k: v for k, v in item.items() if k != "observed"}

    return ({k: fields(r) for k, r in view["items"].items()}, [fields(r) for r in view["open"]])


def _read(model, view):
    fresh = model.fresh(view)
    _require(_identity(model, fresh) == _identity(model, view) and _projection(fresh) == _projection(view))
    history = model.memory.history(fresh["scope"])
    _require(all(r["scope"] == fresh["scope"] for r in history) and len({r["id"] for r in history}) == len(history))
    return fresh, history


class Book:
    """Short-lived panel state. No shared cache, user text in repr or write path."""

    def __init__(self, model, view):
        fresh, history = _read(model, view)
        self._identity = _identity(model, fresh)
        self.rows = tuple(history)  # ShadowStore writes newest first
        self._original = {r["id"]: r.copy() for r in history}
        self._future = _future(history)
        self._dest = _destinations(fresh, history, self._future)
        self._text = tuple("\0".join(_fold(r[key]) for key in _FIELDS) for r in history)

        # Each decision has one source case. All guidance saved with it
        # reaches the same set of current items, independent of filtering.
        self._groups = tuple(
            Group(
                g.entries,
                g.entries,
                next((self._dest[r["id"]] for r in g.entries if r["id"] in self._dest), ()),
                g.advice,
            )
            for g in group_rows(self.rows)
        )

    def groups(self, query="", mode="all"):
        """Match both filters on one entry, then show the complete decision."""
        selected = self.select(query, mode)
        if len(selected) == len(self.rows):
            return self._groups
        if not selected:
            return ()
        visible = {r["id"] for r in selected}
        results = []
        for g in self._groups:
            matches = tuple(r for r in g.entries if r["id"] in visible)
            if matches:
                results.append(Group(g.entries, matches, g.links, g.advice))
        return tuple(results)

    def select(self, query="", mode="all"):
        if type(query) is not str or "\0" in query or type(mode) is not str or mode not in _MODES:
            raise ValueError("Check the search or filter.")
        term = _fold(query)
        return tuple(r for r, text in zip(self.rows, self._text) if _include(r, mode) and term in text)

    def _record(self, row):
        _require(type(row) is dict and type(row.get("id")) is str and self._original.get(row["id"]) == row)
        return self._original[row["id"]]

    def links(self, row):
        """Return (open item id, shortest distance) pairs at snapshot time."""
        original = self._record(row)
        return self._dest.get(original["id"], ()) if _guidance(original) else ()

    def _checked(self, model, view):
        try:
            _require(self._identity == _identity(model, view))
            _, history = _read(model, view)
            _require(tuple(self._original.values()) == tuple(history) == self.rows)
            _require(self._future == _future(history))
            return history
        except _ERRORS:
            raise ValueError(_STALE) from None

    def current(self, model, view):
        """Verify source, workspace and exact current history, including an empty one."""
        self._checked(model, view)
        return True

    def verify(self, model, view, row):
        """Re-read the complete scoped snapshot before an owner interaction.

        Never substitute a newer decision. Writes must still use the store's
        expected_version guard inside its lock.
        """
        original = self._record(row)
        history = self._checked(model, view)
        return next(r for r in history if r["id"] == original["id"])


def load(model, view):
    try:
        return Book(model, view)
    except _ERRORS:
        raise ValueError("Couldn’t verify saved decisions for this workspace. Refresh to try again.") from None
