"""Compare an exact local recommendation with the current source and advice.

A decision can still answer the same request after the evidence changes. That
match alone says nothing about the original advice or the result of the choice.
No write, worker, message or unrequested history text in the summary.
"""

from dataclasses import dataclass
from datetime import date, datetime
import time

import francis_decisions as decisions
import francis_workspace as workspace

LIMIT = 120
_CHANGED = "The saved advice or source changed. Refresh before comparing."


def _require(ok):
    if not ok:
        raise ValueError(_CHANGED)


def _date(stamp):
    return datetime.fromtimestamp(stamp).strftime("%b %-d, %Y  ·  %-I:%M %p")


@dataclass(frozen=True, slots=True, repr=False)
class Comparison:
    source_changed: bool | None
    advice_changed: bool
    reason_changed: bool
    request: str
    due: bool
    expired: bool
    headline: str
    note: str


def compare(view, row, advice):
    """Compare hashes under the original words, and compare advice separately."""
    key = row["case_id"]
    item = view["items"][key]
    now = view["read_at"]
    _require(
        view["state"] == "current"
        and advice["state"] == "current"
        and 0 < row["created_at"] <= row["updated_at"] <= now
        and (not row["choice"] or row["created_at"] <= row["decided_at"] <= row["updated_at"])
        and item["board"] == view["scope"]
        and decisions.current(view, row)
    )
    basis = row.get("basis")
    changed = workspace.decision_basis(view, key, row["recommendation"], row["reason"])[1] != basis if basis else None
    different = row["recommendation"] != advice["recommendation"]
    reason = row["reason"] != advice["reason"]
    request = "none"
    if row["choice"] and (item.get("request") or row.get("request")):
        request = "unknown"
        if item.get("request") and row.get("request") and 0 < item["requested_at"] <= row["decided_at"]:
            if item["request"] == row["request"]:
                request = "same"
            elif row["request"] in item.get("request_aliases", ()):
                request = "paired"
            else:
                request = "different"
        elif item.get("request") and item["requested_at"] > row["decided_at"]:
            request = "different"
    due = bool(
        row["choice"] and item["status"] != "done" and not workspace.covers_due(item, row, date.fromtimestamp(now))
    )
    expired = bool(
        not row["choice"]
        and (
            row["superseded"]
            or item["status"] == "done"
            or not row.get("binding")
            or row["binding"] != advice["binding"]
            or row["revision"] != advice["revision"]
            or row.get("basis") != advice["basis"]
        )
    )
    if item["status"] == "done":
        headline = "This item is now marked done."
    elif due:
        headline = "Your decision predates the due date. Review today’s work."
    elif request == "different":
        headline = "The current request needs its own review."
    elif different:
        headline = "Francis would suggest something different now."
    elif reason:
        headline = "The advice is the same. The reason changed."
    elif expired:
        headline = "Review this proposal again before deciding."
    elif changed:
        headline = "The source reading changed. The advice is the same."
    elif changed is None:
        headline = "The earlier evidence cannot be compared."
    else:
        headline = "The recorded evidence and advice still match."
    notes = []
    if changed is None:
        notes.append("The original record has no evidence comparison.")
    elif changed:
        notes.append("The item, its prerequisites or its coverage record changed.")
    else:
        notes.append("The tracked item, prerequisites and coverage match the saved reading.")
    if due:
        notes.append("You cover the item due " + item["due"] + ".")
    if request == "same":
        notes.append("Your choice still belongs to this request. Follow-through is unconfirmed.")
    elif request == "paired":
        notes.append("A run and event may refer to the same request. Check the source.")
    elif request == "different":
        notes.append("The earlier choice does not answer the current request.")
    elif request == "unknown":
        notes.append("The original request cannot be matched with certainty.")
    if expired and item["status"] != "done":
        notes.append("Use Shadow Mode to review the current recommendation.")
    if item.get("coverage_state") == "stale":
        notes.append("The saved coverage note needs confirmation.")
    return Comparison(changed, different, reason, request, due, expired, headline, " ".join(notes))


@dataclass(frozen=True, slots=True, repr=False)
class Pin:
    scope: str
    name: str
    key: str
    reading: str
    identity: str
    row_id: str
    observed: float
    started: float
    change: Comparison


def _identity(rows, row, tip):
    return workspace.digest(
        [
            row,
            [(r["id"], r["version"], r["revision"]) for r in rows],
            tip["binding"],
            tip["revision"],
            tip["basis"],
            tip["recommendation"],
            tip["reason"],
        ]
    )


def pin(model, view, key, *, selected=None, history=None, advice=None):
    """Pin one occurrence. Grouped choices must pass the entry being inspected."""
    # A previously running controller may import a new panel on demand.
    # Keep the original panel available without making unverifiable links.
    if (
        view["state"] != "current"
        or key not in view["items"]
        or not hasattr(decisions, "current")
        or not hasattr(workspace, "decision_basis")
    ):
        return None
    started = time.monotonic()
    rows = history if history is not None else model.memory.history(view["scope"])
    _require(all(r["scope"] == view["scope"] for r in rows))
    for row in rows:
        if row["case_id"] != key or (row != selected if selected is not None else row["superseded"]):
            continue
        if not decisions.current(view, row):
            continue
        if row["updated_at"] > view["read_at"]:
            return None
        tip = advice if advice is not None else model._review(view, key, rows)
        info = compare(view, row, tip)
        return Pin(
            view["scope"],
            view["name"],
            key,
            view["key"],
            _identity(rows, row, tip),
            row["id"],
            view["read_at"],
            started,
            info,
        )
    return None


def inspect(model, view, link):
    """Resolve the exact saved entry only when the owner opens the comparison."""

    def valid():
        _require(
            type(link) is Pin
            and view["state"] == "current"
            and (view["scope"], view["name"], view["key"], view["read_at"])
            == (link.scope, link.name, link.reading, link.observed)
            and 0 <= time.monotonic() - link.started < LIMIT
            and 0 < link.observed <= time.time()
            and date.fromtimestamp(link.observed) == date.today()
        )

    valid()
    fresh = model.fresh(view)
    rows = model.memory.history(link.scope)
    row = next((r for r in rows if r["id"] == link.row_id), None)
    _require(row and row["case_id"] == link.key and decisions.current(fresh, row))
    tip = model._review(fresh, link.key, rows)
    _require(_identity(rows, row, tip) == link.identity and compare(fresh, row, tip) == link.change)
    events = []
    item = fresh["items"][link.key]
    if not item["local"]:
        from francis_evidence import trace

        reading = trace(model.home, item)
        _require(reading["state"] in ("current", "limited"))
        after = row["decided_at"] if row["choice"] else row["created_at"]
        events = [(e["stamp"], e["label"]) for e in reading["rows"] if after < e["stamp"] <= fresh["read_at"]]
    _require(model.memory.history(link.scope) == rows)
    model.fresh(fresh)
    valid()
    return row, tip, fresh, tuple(events[-3:])


def offer(home, parent, view, key, *, selected=None, history=None, advice=None):
    """A short, content-free comparison in Focus or Shadow. Never start a prompt."""
    from francis_home_view import box, btn, txt

    try:
        link = pin(home.model, view, key, selected=selected, history=history, advice=advice)
    except (KeyError, TypeError, ValueError, RuntimeError, OSError, OverflowError):
        return
    if not link:
        return
    tab = home.tab
    info = link.change
    update = (
        info.source_changed is not False
        or info.advice_changed
        or info.reason_changed
        or info.expired
        or info.due
        or info.request in ("different", "unknown")
    )
    if tab == "focus" and not update:
        return
    line = box(parent)
    txt(line, info.headline, "ice" if update else "meta", True, limit=42)

    def open_it():
        _require(
            not home.closed
            and not home.dialog
            and home.tab == tab
            and home.scope == link.scope
            and home.view is view
            and (tab == "memory" or home.selected == link.key)
        )
        row, tip, current, events = inspect(home.model, view, link)
        _display(home, view, link, row, tip, current, info, events)

    btn(line, "Compare advice", lambda: home.guard(open_it), "minimal")


def _display(home, view, link, row, tip, current, info, events):
    from gi.repository import Gtk
    from francis_home_view import txt, pack, box, rule, btn, combo

    origin = home.tab

    def fill(p, field):
        item = current["items"][row["case_id"]]
        modal = home.dialog
        routes = []

        def resolve():
            _require(
                not home.closed
                and home.dialog is modal
                and home.tab == origin
                and home.scope == link.scope
                and home.view is view
                and home.selected == link.key
            )
            return inspect(home.model, view, link)

        def stale():
            for w in routes:
                w.set_sensitive(False)
            txt(p, _CHANGED, "warn", limit=48).show()

        txt(p, current["name"] + "    /    " + item["title"], "ice", limit=48)
        txt(p, info.headline, "sub", limit=48)
        scroller = pack(p, Gtk.ScrolledWindow())
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(360)
        body = box(v=True, gap=8)
        body.set_margin_end(14)
        scroller.add(body)
        txt(body, info.note, "meta", limit=47)
        rule(body)
        txt(body, "Saved advice    /    " + _date(row["created_at"]), "ice", limit=49)
        txt(body, row["recommendation"], "body", limit=47)
        txt(body, row["reason"], "meta", limit=49)
        if row["choice"]:
            txt(body, "Your decision    /    " + _date(row["decided_at"]), "ice", limit=49)
            txt(body, row["choice"], "body", limit=47)
            if origin in ("focus", "shadow") and hasattr(home, "open_decision"):

                def history():
                    try:
                        saved, _, _, _ = resolve()
                    except (KeyError, ValueError, RuntimeError, OSError, TypeError, OverflowError):
                        stale()
                        return
                    modal.destroy()
                    home.open_decision(saved)

                view_choice = btn(body, "View saved choice", history, "minimal")
                view_choice.set_halign(Gtk.Align.START)
                routes.append(view_choice)
        else:
            txt(body, "No decision recorded for this proposal.", "meta", limit=46)
        rule(body)
        txt(body, "Current advice    /    " + _date(current["read_at"]), "ice", limit=49)
        txt(body, tip["recommendation"], "body", limit=47)
        txt(body, tip["reason"], "meta", limit=49)
        pending = [
            k
            for k in item["depends"]
            if k != item["id"] and k in current["items"] and current["items"][k]["status"] != "done"
        ]
        if pending and origin in ("focus", "shadow") and item["status"] != "done":
            line = box(body)
            selector = None
            if len(pending) == 1:
                txt(line, current["items"][pending[0]]["title"], "ice", True, limit=24)
            else:
                choices = {"": f"{len(pending)} open prerequisites"}
                choices.update({k: f"{i} · {current['items'][k]['title']}" for i, k in enumerate(pending, 1)})
                selector = combo(line, choices, "", 23)

            def visit():
                try:
                    key = selector.get_active_id() if selector else pending[0]
                    _require(key in pending)
                    _, _, fresh, _ = resolve()
                    _require(key in fresh["items"][link.key]["depends"] and fresh["items"][key]["status"] != "done")
                except (KeyError, ValueError, RuntimeError, OSError, TypeError, OverflowError):
                    stale()
                    return
                modal.destroy()
                home.focus_record(view, key)

            jump = btn(line, "Review prerequisite", visit)
            routes.append(jump)
            if selector:
                routes.append(selector)
                jump.set_sensitive(False)
                selector.connect("changed", lambda w: jump.set_sensitive(bool(w.get_active_id())))
        if events:
            txt(body, "Later milestones in Hermes", "ice")
            for stamp, label in events:
                txt(body, _date(stamp) + "    " + label, "meta", limit=47)
        txt(body, "This comparison does not change the plan or approve work.", "meta", limit=48)

    home.form("Advice comparison", None, fill)
