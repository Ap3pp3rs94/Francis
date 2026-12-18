"""Transient evidence for one operator-confirmed pair in Perspective."""

from dataclasses import dataclass
from datetime import date
from time import monotonic, time

import francis_unlock as links
from francis_unlock_view import choice, _watch, _ERRORS, IMPACT_PAGE
from francis_workspace import digest

STALE = "This comparison changed or expired. Your preview is unchanged. Check the handoff again."


@dataclass(frozen=True, slots=True, repr=False)
class Pair:
    selected: str
    other: str
    gained: tuple
    waiting: tuple
    previous: frozenset
    backups: frozenset
    preview: str
    evidence: str
    model: int
    view: int
    read_at: float
    day: str
    seen: float
    comparison_until: float


def _evidence(view):
    # The observation clock changes on every fresh read. Keep all substantive
    # fields, including links and coverage notes even for equal revision keys.
    if (
        view["state"] != "current"
        or len(view["items"]) != len(view["cases"])
        or any(view["items"][r["id"]] != r for r in view["cases"])
    ):
        raise ValueError(STALE)
    return digest(
        [
            view["scope"],
            view["name"],
            view["key"],
            [{k: v for k, v in r.items() if k != "observed"} for r in view["cases"]],
        ]
    )


def capture(home, live, selected, other, receipt, trial):
    """Bind to the original comparison before adding assumptions. Never restart its clock."""
    original = choice(home)
    verified = links.trial(live, selected, receipt, other, now=time(), monotonic=monotonic(), preview=original)
    if trial != verified or date.fromtimestamp(live["read_at"]) != date.today() or live["scope"] != home.scope:
        raise ValueError(STALE)
    previous = original["done"] if original else frozenset()
    gained = tuple(receipt["comparison"]["gains"][other])
    # Include siblings blocked on alternatives, not just those needing 'other'.
    # Exclude earlier completions, the two assumptions and gains already obtained
    # by completing the selected task alone.
    waiting = []
    items = live["items"]
    for key, row in items.items():
        if key in trial["done"] or row["status"] not in ("queued", "running") or selected not in row["depends"]:
            continue
        if any(p not in trial["done"] and items[p]["status"] != "done" for p in row["depends"]):
            waiting.append(key)
    return Pair(
        selected,
        other,
        gained,
        tuple(sorted(waiting)),
        previous,
        verified["backups"],
        links.binding(live, selected, verified),
        _evidence(live),
        id(home.model),
        id(live),
        live["read_at"],
        receipt["day"],
        receipt["seen"],
        receipt["comparison_until"],
    )


def _bound(h, c):
    now = time()
    return (
        h._pair_context is c
        and not h.closed
        and h.tab == "perspective"
        and not h.comparing
        and id(h.view) == c.view
        and id(h.model) == c.model
        and h.scope == h.view["scope"]
        and date.today().isoformat() == c.day
        and 0 <= now - c.seen < 60
        and 0 < c.comparison_until - monotonic() <= 60
        and h.view["read_at"] == c.read_at
        and date.fromtimestamp(c.read_at) == date.today()
        and (not h.center or (h.center.active() and not h.center.engine.error))
        and links.binding(h.view, c.selected, choice(h)) == c.preview
    )


def current(h, c, *, fresh=False):
    """While collapsed, check local state only. Re-read on direct use or visible evidence."""
    try:
        if not _bound(h, c):
            return False
        if not fresh:
            return True
        import francis_hive_review as hive

        if hive.STOP.exists() or _evidence(h.view) != c.evidence:
            return False
        now = h.model.fresh(h.view)
        return (
            date.fromtimestamp(now["read_at"]) == date.today()
            and _evidence(now) == c.evidence
            and _bound(h, c)
            and not hive.STOP.exists()
        )
    except _ERRORS:
        return False


def offer(home, tools):
    """One control for this visit. Normal and saved scenarios have no pair evidence."""
    c = getattr(home, "_pair_context", None)
    if not isinstance(c, Pair):
        return None

    def drop(*_):
        if home._pair_context is c:
            home._pair_context = None

    if not current(home, c):
        drop()
        return None
    from francis_home_view import btn

    def expire():
        drop()
        button.set_sensitive(False)
        # A pointer parked over the old toolbar location can cause GTK to
        # pop its tooltip over the modal. The modal has its own explanation.
        if not home.dialog:
            button.set_tooltip_text(STALE)

    def inspect():
        if home.dialog:
            return
        if current(home, c, fresh=True):
            _explain(home, c, expire)
        else:
            expire()
            home.footer.set_text(STALE)

    button = btn(tools, "Why both?", inspect, "minimal")
    button.connect("destroy", drop)
    _watch(button, lambda: current(home, c), expire)
    return button


def _explain(h, c, expire):
    from gi.repository import Gtk
    from francis_home_view import box, btn, pack, txt, rule

    view = h.view
    items = view["items"]
    records = c.gained + c.waiting

    def fill(panel, _):
        modal = h.dialog
        modal.set_default_size(690, -1)
        pane = box(panel, True, 8, True)
        scroll = pack(pane, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(459)
        sheet = box(v=True, gap=8)
        sheet.set_margin_end(16)
        scroll.add(sheet)
        controls = box(pane, gap=9)
        retired = False

        def retire():
            nonlocal retired
            if retired or h.dialog is not modal:
                return
            retired = True
            if pane.get_mapped():
                pane.set_size_request(pane.get_allocated_width(), pane.get_allocated_height())
            for child in pane.get_children():
                child.destroy()
            txt(pane, STALE, "warn", limit=60).show()
            expire()

        def active():
            return not retired and h.dialog is modal and current(h, c, fresh=True)

        def visit(key):
            if not active():
                retire()
                return
            modal.destroy()
            h.focus_record(view, key)

        for key, label in ((c.selected, "Open selected task"), (c.other, "Open prerequisite")):
            band = box(sheet, gap=8)
            desc = box(band, True, 2, True)
            state = "Already assumed complete" if key in c.previous else "Assumed complete"
            caution = {"blocked": "Currently blocked", "unknown": "Status unknown"}.get(items[key]["status"])
            txt(desc, state + "    ·    " + caution if caution else state, "warn" if caution else "meta", limit=44)
            txt(desc, items[key]["title"], "sub", limit=39)
            btn(band, label, lambda k=key: visit(k)).set_valign(Gtk.Align.CENTER)
        txt(
            sheet,
            f"{len(c.gained)} more would clear their last prerequisite    ·    {len(c.waiting)} would still wait",
            "ice",
            limit=69,
        )
        txt(
            sheet,
            "Compared with the selected task alone. Only direct queued or running follow-ups count. "
            "Delivery remains unconfirmed.",
            "meta",
            limit=73,
        )
        if c.previous or c.backups:
            txt(sheet, "Earlier assumptions stay in effect. A backup does not count as completion.", "meta", limit=74)
        content = box(sheet, True, 7)

        def page(offset, first=False):
            if not first and not active():
                retire()
                return
            for container in (content, controls):
                for old in container.get_children():
                    old.destroy()
            scroll.get_vadjustment().set_value(0)
            for key in records[offset : offset + IMPACT_PAGE]:
                rule(content)
                row = box(content)
                desc = box(row, True, 2, True)
                ready = key in c.gained
                txt(desc, "Last prerequisite cleared" if ready else "Still waiting", "ice" if ready else "warn")
                txt(desc, items[key]["title"], "body", limit=42)
                if not ready:
                    parents = [k for k in items[key]["depends"] if k not in h.assume and items[k]["status"] != "done"]
                    extra = f" and {len(parents) - 1} more" if len(parents) > 1 else ""
                    txt(desc, "Needs " + items[parents[0]]["title"] + extra, "meta", limit=42)
                btn(row, "Open follow-up", lambda k=key: visit(k)).set_valign(Gtk.Align.CENTER)
            box(controls, grow=True)
            end = min(offset + IMPACT_PAGE, len(records))
            txt(controls, f"{offset + 1}–{end} of {len(records)}", "meta")
            if offset:
                btn(controls, "Previous", lambda: page(offset - IMPACT_PAGE))
            if end < len(records):
                btn(controls, "Next", lambda: page(end))
            pane.show_all()

        page(0, True)
        _watch(modal, active, retire)

    h.form("Why both?", None, fill)
