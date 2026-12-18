"""Owner-only, scoped local search and grounded comparisons in Francis Home."""

from datetime import datetime
from collections import deque
from dataclasses import dataclass

from gi.repository import Gtk
from francis_home_view import box, btn, combo, pack, rule, txt
from francis_recall import load
import francis_decisions as _decisions

# A running pre-upgrade controller may load this panel on demand.
# Leave its history readable with no inferred links until a normal relaunch.
belongs = getattr(_decisions, "current", lambda view, row: False)
from francis_workspace import CHANGED  # noqa: E402

_MODES = {
    "all": "All records",
    "guidance": "Saved guidance",
    "choices": "Your decisions",
    "proposals": "Proposals",
    "outcomes": "With outcomes",
}
_PAGE = 6


def _when(t):
    try:
        return datetime.fromtimestamp(t).strftime("%b %-d, %Y")
    except (ValueError, OverflowError, OSError):
        return "Date unavailable"


def _short(text, limit):
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _label(row):
    if row["principle"]:
        return "Saved guidance"
    if row["choice"]:
        return "Decision only"
    return "Superseded proposal" if row["superseded"] else "Proposal"


def _path(view, origin, target, length):
    """One shortest recorded prerequisite path, from the remembered item to today."""
    seen = {target: None}
    todo = deque([target])
    while todo and origin not in seen:
        node = todo.popleft()
        for parent in view["items"][node]["depends"]:
            if parent in view["items"] and parent not in seen:
                seen[parent] = node
                todo.append(parent)
    if origin not in seen:
        raise ValueError(CHANGED)
    keys = [origin]
    while seen[keys[-1]] is not None:
        keys.append(seen[keys[-1]])
    if len(keys) != length + 1:
        raise ValueError(CHANGED)
    return keys


def _count(n, kind):
    plural = {"entry": "entries", "match": "matches", "search match": "search matches"}
    return f"{n} " + (kind if n == 1 else plural.get(kind, kind + "s"))


def _dated(row):
    t = row["decided_at"] or row["created_at"]
    try:
        return datetime.fromtimestamp(t).strftime("%b %-d, %Y at %-I:%M %p")
    except (ValueError, OverflowError, OSError):
        return "Date unavailable"


def _distinct(entries, section):
    # These buckets retain separate provenance in History even when several
    # entries share exactly the same wording. Never infer consent from a reason.
    buckets = {}
    for i, row in enumerate(entries):
        if section == "Why":
            text = row["choice_reason"] or (row["recommendation"], row["reason"])
        else:
            text = row["principle" if section == "Guidance" else "outcome"]
            if not text:
                continue
        buckets.setdefault(text, []).append(i)
    return tuple(buckets.values())


@dataclass(frozen=True, slots=True, repr=False)
class UpdatedEntry:
    """One successful Memory edit. Discard on navigation or refresh."""

    row: dict


class Memory:
    """One view only. The query, index and selection do not survive navigation."""

    def __init__(self, home, requested=None):
        self.h, self.view = home, home.view
        self.book = load(home.model, self.view)
        self.offset = 0
        self.closed = False
        self.query = ""
        self.mode = "all"
        updated = None
        if type(requested) is UpdatedEntry:
            # Keep the searchable list after a save. Never use a group title
            # or a row number to locate a particular occurrence.
            if home.scope == self.view["scope"] and requested.row in self.book.rows:
                updated = requested.row
            requested = None
        if requested is not None:
            if home.scope != self.view["scope"]:
                raise ValueError(CHANGED)
            self.book.verify(home.model, self.view, requested)
            selected = next(((i, g) for i, g in enumerate(self.book.groups()) if requested in g.entries), None)
            if not selected:
                raise ValueError(CHANGED)
            position, group = selected
            self.offset = (position // _PAGE) * _PAGE
        self.container = box(home.body, True, 13)
        self.container.connect("destroy", self._drop)
        if requested is None:
            self.listing(updated)
        else:
            self.detail(group, "History", group.entries.index(requested))

    def _drop(self, *_):
        if self.h is not None:
            self.h.memory_search = None
        self.closed = True
        self.query = ""
        self.book = self.view = self.h = None

    def _reset(self):
        self.h.memory_search = None
        for child in self.container.get_children():
            child.destroy()
        self.h.scroll.get_vadjustment().set_value(0)

    def _safe(self, action, row=None):
        if self.closed:
            return
        h = self.h
        if h.closed or h.dialog or h.tab != "memory" or h.view is not self.view:
            return
        try:
            if h.scope != self.view["scope"]:
                raise ValueError(CHANGED)
            if row is None:
                self.book.current(h.model, self.view)
            else:
                self.book.verify(h.model, self.view, row)
            action()
        except (ValueError, KeyError, OSError, RuntimeError):
            if not self.closed:
                self._reset()
                txt(self.container, "The plan or saved records changed. Refresh before continuing.", "warn")
                self.container.show_all()
                self._drop()

    def _verify(self, row):
        if self.closed or self.h.view is not self.view or self.h.scope != self.view["scope"]:
            raise ValueError(CHANGED)
        return self.book.verify(self.h.model, self.view, row)

    def listing(self, updated=None):
        self._reset()
        h, book = self.h, self.book
        choices = book.groups(mode="choices")
        saved = [g for g in choices if g.advice]
        linked = {key for group in saved for key, _ in group.links}
        summary = h.card(self.container, hero=True)
        stats = [_count(len(choices), "decision"), f"{len(saved)} with guidance"]
        if self.view["state"] == "current":
            stats.append(_count(len(linked), "linked open item"))
        else:
            stats.append("Links unavailable")
        line = box(summary)
        txt(line, "     ·     ".join(stats), "sub", True, 50)
        from francis_moment_view import access

        access(h, line)
        txt(
            summary,
            "Repeated choices on the same item share one history. Only saved guidance can inform other work. Search stays on this DGX.",
            "body",
        )
        if updated is not None:
            row = box(summary)
            txt(row, "Saved in this workspace.", "ice", True)
            btn(row, "View updated entry", lambda: self._safe(lambda: h.open_decision(updated), updated), "strong")
        if getattr(getattr(h.center, "coordinator", None), "awareness", None):
            from francis_now_view import memory

            memory(h, self.container)
        if not book.rows:
            txt(
                self.container,
                "Save a recommendation in Shadow Mode before you decide. You can then record your choice and choose what Francis should remember.",
                "body",
            )
            btn(box(self.container), "Open Shadow Mode", lambda: self._safe(lambda: h.visit("shadow")), "strong")
            self.container.show_all()
            return
        tools = box(self.container)
        entry = pack(tools, Gtk.SearchEntry(), True)
        entry.set_placeholder_text("Search decisions, guidance and outcomes")
        self.h.memory_search = entry
        entry.set_max_length(200)
        entry.get_accessible().set_name("Search this workspace")
        entry.set_text(self.query)
        filters = combo(tools, _MODES, self.mode, 20)
        filters.get_accessible().set_name("Filter memories")

        def apply(*_):
            if self.closed or not entry.get_mapped():
                return
            self.query, self.mode = entry.get_text(), filters.get_active_id()
            self._safe(lambda: self.results(0))

        entry.connect("activate", apply)
        entry.connect("stop-search", lambda *_: entry.set_text(""))
        filters.connect("changed", apply)
        btn(tools, "Search", apply)
        self.panel = box(self.container, True, 9)
        self.results(self.offset)
        # A short query must not trigger repeated full board reads. Explicit
        # Search or Return validates the plan once. Clearing restores the list.
        entry.connect("changed", lambda e: apply() if not e.get_text() and self.query else None)
        self.container.show_all()

    def _pager(self, parent, total, offset, callback, *, size=_PAGE, suffix="", prefix=""):
        line = box(parent)
        end = min(total, offset + size)
        span = str(end) if end == offset + 1 else f"{offset + 1}–{end}"
        label = f"{prefix}{span} of {total}" if total else "No matches"
        txt(line, label + ("    ·    " + suffix if suffix and total else ""), "meta", True)
        if total > size:
            for title, delta in (("Previous", -size), ("Next", size)):
                b = btn(line, title, lambda n=offset + delta: self._safe(lambda: callback(n)))
                b.set_sensitive(0 <= offset + delta < total)

    def results(self, offset):
        groups = self.book.groups(self.query, self.mode)
        for w in self.panel.get_children():
            w.destroy()
        self.offset = offset
        self._pager(self.panel, len(groups), offset, self.results, suffix="Most recent proposals first")
        if not groups:
            txt(self.panel, "Try another phrase or change the filter.", "body")
        else:
            p = self.h.card(self.panel)
            for i, g in enumerate(groups[offset : offset + _PAGE]):
                if i:
                    rule(p)
                r = g.entries[0]
                line = box(p)
                notes = box(line, True, 4, True)
                meta = [_when(r["created_at"]), _count(len(g.entries), "entry") if r["choice"] else _label(r)]
                if len(g.matches) != len(g.entries):
                    meta.append(_count(len(g.matches), "match"))
                if g.advice:
                    meta.append("Saved guidance")
                if any(entry["outcome"] for entry in g.entries):
                    meta.append("Outcome recorded")
                if g.links:
                    meta.append(_count(len(g.links), "open link"))
                txt(notes, "   ·   ".join(meta), "meta", limit=68)
                txt(notes, _short(r["title"], 110), "sub", limit=52)
                txt(notes, _short(r["choice"] or r["recommendation"], 145), "ice", limit=64)
                b = btn(
                    line,
                    "Inspect",
                    lambda group=g: self._safe(lambda: self.open_group(group), group.matches[0]),
                    "minimal",
                )
                b.set_valign(Gtk.Align.CENTER)
        self.panel.show_all()
        self.h.scroll.get_vadjustment().set_value(0)

    def open_group(self, g):
        # Search should land on the exact match even when an earlier entry
        # has a different title or is the only one with a recorded outcome.
        if self.query.strip() or not g.entries[0]["choice"]:
            self.detail(g, "History", g.entries.index(g.matches[0]))
        else:
            self.detail(g, {"guidance": "Guidance", "outcomes": "Outcomes"}.get(self.mode, "Why"))

    def detail(self, g, section="Why", offset=0):
        self._reset()
        h, view = self.h, self.view
        rows = g.entries
        r = rows[0]
        top = box(self.container)
        btn(top, "Back to results", lambda: self._safe(self.listing), "minimal")
        box(top, grow=True)
        if belongs(view, r):
            btn(top, "Open in Focus", lambda: self._safe(lambda: h.focus_record(view, r["case_id"]), r), "minimal")
        hero = h.card(self.container, hero=True)
        if not belongs(view, r):
            txt(hero, "Saved history · No verified link to current work", "meta")
        if r["choice"]:
            dates = _when(rows[-1]["decided_at"])
            if dates != _when(r["decided_at"]):
                dates += " – " + _when(r["decided_at"])
            meta = [_count(len(rows), "entry"), dates]
            if len(g.matches) != len(rows):
                meta.append(_count(len(g.matches), "search match"))
            txt(hero, "    /    ".join(meta).upper(), "kicker")
            txt(hero, _short(r["choice"], 190), "lead")
            txt(hero, _short(r["title"], 145), "ice")
            tabs = box(self.container, gap=6)
            for name in ("Why", "Guidance", "Outcomes", "Linked work", "History"):
                btn(
                    tabs,
                    name,
                    lambda target=name: self._safe(lambda: self.detail(g, target), r),
                    "strong" if section == name else "minimal",
                )
        else:
            txt(hero, _label(r).upper(), "kicker")
            txt(hero, _short(r["title"], 145), "lead")
        if section == "History":
            self.history(g, offset)
        elif section == "Linked work":
            self.linked(g, offset)
        else:
            self.notes(g, section, offset)
        self.container.show_all()

    def history(self, g, pos):
        rows = g.entries
        row = rows[pos]
        line = box(self.container)
        self._pager(line, len(rows), pos, lambda n: self.detail(g, "History", n), size=1, prefix="Entry ")
        box(line, grow=True)
        if row["choice"] and self.view["state"] == "current" and belongs(self.view, row):

            def compare_dates():
                from francis_since_view import show

                show(self, g, pos)

            btn(line, "Since this decision", lambda: self._safe(compare_dates, row), "strong")
        if len(rows) > 1:
            btn(line, "Forget all entries", lambda: self._safe(lambda: self.forget_group(g), row), "danger")
        p = self.h.card(self.container)
        info = _dated(row)
        if len(g.matches) < len(rows) and row in g.matches:
            info += "    ·    Search match"
        header = box(p, gap=8)
        txt(header, info, "meta", True, limit=42)
        txt(p, row["title"], "sub")
        txt(p, "Francis suggested   ·   " + row["recommendation"])
        txt(p, row["reason"], "meta")
        if belongs(self.view, row):
            from francis_reconsider import offer

            offer(self.h, p, self.view, row["case_id"], selected=row)
        if row["choice"]:
            txt(p, "Your decision   ·   " + row["choice"], "ice")
            if row["choice_reason"]:
                txt(p, "Your reason   ·   " + row["choice_reason"])
            txt(p, "Guidance   ·   " + (row["principle"] or "None saved"), "good" if row["principle"] else "meta")
            txt(p, "Outcome   ·   " + (row["outcome"] or "None recorded"))
        buttons = box(p, gap=7)

        def edit(field):
            def open_editor():
                def verify():
                    return self._verify(row)

                if field == "forget":
                    self.h.forget(row, verify=verify, single_entry=len(rows) > 1)
                elif field == "choice":
                    self.h.correct_choice(row, verify)
                else:
                    self.h.revise(row, field, verify=verify)

            self._safe(open_editor, row)

        if row["choice"]:
            # A controller started before this update can import this view
            # on demand. Keep History readable until its next normal launch.
            import francis_shadow

            if (
                hasattr(self.h, "correct_choice")
                and hasattr(self.h.model, "correct_decision")
                and hasattr(francis_shadow, "_correct_record")
            ):
                btn(header, "Correct decision", lambda: edit("choice"), "minimal")
            btn(buttons, "Update guidance" if row["principle"] else "Add guidance", lambda: edit("principle"))
            btn(buttons, "Update outcome" if row["outcome"] else "Add outcome", lambda: edit("outcome"))
        btn(buttons, "Forget entry", lambda: edit("forget"), "danger")
        if len(rows) > 1:
            txt(p, "Edits and Forget entry affect only the entry shown here.", "meta")
            txt(p, "Suggested " + _when(row["created_at"]) + "   ·   Updated " + _when(row["updated_at"]), "meta")
        else:
            btn(
                buttons,
                "Decision details",
                lambda: self._safe(lambda: self.h.history_detail(self.h.scope, self.view["name"], row), row),
                "minimal",
            )

    def forget_group(self, g):
        rows = g.entries
        r = rows[0]

        def fill(p, field):
            txt(p, self.view["name"] + "    /    " + _short(r["title"], 88), "meta", limit=44)
            txt(p, _short(r["choice"], 150), "body", limit=44)
            txt(
                p,
                f"Remove all {len(rows)} entries for this decision, including every recommendation, reason, saved lesson and outcome?",
                "warn",
                limit=46,
            )
            if len(g.matches) < len(rows):
                txt(p, f"This includes {len(rows) - len(g.matches)} outside your search results.", "warn", limit=44)
            txt(p, "Other decisions and the source item stay intact.", "meta", limit=44)

        def remove(_):
            self._verify(r)
            self.h.model.forget_decision(self.view, rows)

        self.h.form("Forget this whole decision?", f"Forget all {len(rows)} entries", fill, remove, danger=True)

    def notes(self, g, section, offset):
        bucket = _distinct(g.entries, section)
        if not bucket:
            if section == "Guidance":
                txt(
                    self.container,
                    "No guidance was saved for this decision. Choose an entry in History to add guidance.",
                    "meta",
                )
            else:
                txt(self.container, "No outcome recorded. Choose an entry in History to add an outcome.", "meta")
            return
        captions = {
            "Why": "Reasons and recommendations",
            "Guidance": "Only guidance you chose to save",
            "Outcomes": "Recorded by you",
        }
        self._pager(self.container, len(bucket), offset, lambda n: self.detail(g, section, n), suffix=captions[section])
        for indices in bucket[offset : offset + _PAGE]:
            pos = indices[0]
            row = g.entries[pos]
            p = self.h.card(self.container)
            band = box(p)
            stamp = _dated(row)
            if len(indices) > 1:
                stamp = "Latest of " + _count(len(indices), "entry") + "   ·   " + stamp
            txt(band, stamp, "meta", True, 42)
            btn(band, "View entry", lambda n=pos: self._safe(lambda: self.detail(g, "History", n)), "minimal")
            txt(p, row["title"], "ice")
            if section == "Why":
                txt(p, row["choice_reason"] or "No personal reason recorded.", "sub")
                label = "Most recent suggestion" if len(indices) > 1 else "Francis suggested"
                txt(p, label + "   ·   " + row["recommendation"])
                txt(p, row["reason"], "meta")
            else:
                txt(
                    p,
                    row["principle"] if section == "Guidance" else row["outcome"],
                    "good" if section == "Guidance" else "body",
                )

    def linked(self, g, offset):
        if not g.advice:
            txt(self.container, "No guidance was saved with these entries.", "meta")
        elif self.view["state"] != "current":
            txt(self.container, "Refresh the source before checking linked work.", "warn")
        elif not g.links:
            txt(self.container, "No open item in this reading is linked to this guidance.", "meta")
        else:
            self._pager(
                self.container,
                len(g.links),
                offset,
                lambda n: self.detail(g, "Linked work", n),
                suffix="Open items connected to saved guidance",
            )
            p = self.h.card(self.container)
            for i, (key, distance) in enumerate(g.links[offset : offset + _PAGE]):
                if i:
                    rule(p)
                line = box(p)
                notes = box(line, True, 3, True)
                label = (
                    "Same item"
                    if not distance
                    else "Direct follow-up"
                    if distance == 1
                    else f"{distance} links from the decision"
                )
                txt(notes, label, "meta")
                txt(notes, self.view["items"][key]["title"], "body", limit=50)
                btn(line, "Compare", lambda k=key, d=distance: self._safe(lambda: self.compare(g, k, d, offset)))

    def compare(self, g, key, distance, offset, advice=0, step=0):
        h, view = self.h, self.view
        # Matching choices can have different edit dates. Select only
        # eligible examples before deduplicating their saved guidance.
        eligible = tuple(r for r in g.entries if (key, distance) in self.book.links(r))
        sources = _distinct(eligible, "Guidance")
        if not 0 <= advice < len(sources) or view["state"] != "current":
            raise ValueError(CHANGED)
        row = eligible[sources[advice][0]]
        path = _path(view, row["case_id"], key, distance)
        case = view["items"][key]
        tip = h.model._review(view, key, list(self.book.rows))
        self._reset()
        top = box(self.container)
        btn(top, "Back to memory", lambda: self._safe(lambda: self.detail(g, "Linked work", offset), row), "minimal")
        box(top, grow=True)

        def question():
            ref = next(
                (
                    r
                    for r in h.model.guidance(view, key).linked
                    if r.decision_id == row["id"] and r.version == row["version"] and r.distance == distance
                ),
                None,
            )
            if ref is None:
                raise ValueError(CHANGED)
            h.ask_guidance(view, key, ref)

        btn(top, "Ask with guidance", lambda: self._safe(question, row), "strong")
        btn(top, "Review decision", lambda: self._safe(lambda: h.pick(key, "shadow"), row))
        hero = h.card(self.container, hero=True)
        txt(hero, "CURRENT RECOMMENDATION    /    " + case["status"].upper(), "kicker")
        txt(hero, case["title"], "lead")
        txt(hero, tip["recommendation"])
        txt(hero, tip["reason"], "meta")
        txt(hero, "Second opinion   ·   " + tip["dissent"], "ice")
        guide = h.card(self.container)
        self._pager(
            guide,
            len(sources),
            advice,
            lambda n: self.compare(g, key, distance, offset, n, step),
            prefix="Guidance ",
            size=1,
            suffix=_dated(row),
        )
        txt(guide, row["principle"], "sub")
        txt(
            guide,
            "From your decision on “"
            + row["title"]
            + "”. A link alone cannot establish that the same choice applies today.",
            "meta",
        )
        if len(path) == 1:
            txt(guide, "This is the same item. Check what has changed since your decision.", "ice")
        else:
            self._pager(
                guide,
                len(path),
                step,
                lambda n: self.compare(g, key, distance, offset, advice, n),
                suffix="One recorded path from that decision",
            )
            for i, node in enumerate(path[step : step + _PAGE], step + 1):
                txt(guide, f"{i}    {view['items'][node]['title']}", "body")
        self.container.show_all()
