"""Operator-only comparison of one more completed prerequisite in Francis Home."""

from datetime import date
import time

import francis_unlock as links

RANK_PAGE = 3
IMPACT_PAGE = 4
STALE = "This comparison changed or expired. Close it and check the handoff again."
INVALID = "I couldn’t verify this scenario. Your current preview is unchanged."
_ERRORS = (AttributeError, KeyError, TypeError, ValueError, RuntimeError, OverflowError, OSError)
_STATUS = {"queued": "Queued", "running": "In progress", "unknown": "Status unknown", "blocked": "Blocked"}
_OWNERS = {"": "Coverage unknown", "self": "You", "delegate": "Delegate confirmed"}


def choice(home):
    """Read only the currently open scenario. Do not load a saved scenario."""
    done, backups = frozenset(home.assume), frozenset(home.covering)
    if home.days == 30 and home.away is True and not done and not backups:
        return None
    return dict(days=home.days, away=home.away, done=done, backups=backups)


def request(card):
    """Keep simple handoffs on their unchanged route when there is nothing to compare."""
    rows, key = card.view["items"], card.key
    if rows[key]["status"] != "done" and any(
        k != key
        and row["status"] in ("queued", "running")
        and key in row["depends"]
        and any(p != key and rows.get(p, {}).get("status") != "done" for p in row["depends"])
        for k, row in rows.items()
    ):
        return dict(compare=True, preview=choice(card.home))
    return {}


def validated(card, receipt, live):
    return links.checked(
        live, card.key, receipt, now=time.time(), monotonic=time.monotonic(), preview=choice(card.home)
    )


def _current(card, receipt):
    try:
        return card.receipt is receipt and card.current() and card.connected(receipt)
    except _ERRORS:
        return False


def _forget(card, receipt):
    if card.current() and card.receipt is receipt:
        card.invalidate()


def _scenario(card, receipt, key):
    """Double-check the complete hypothetical scenario, including its unaffected rows."""
    from francis_workspace import rehearse
    from francis_scenario_check import verify

    h = card.home
    if h.dialog or not card.current():
        raise ValueError(STALE)
    # Require the same history availability as a normal Perspective visit.
    h.model.memory.history(h.scope)
    live = card.reading(receipt)
    if not live:
        raise ValueError(STALE)
    trial = links.trial(live, card.key, receipt, key, now=time.time(), monotonic=time.monotonic(), preview=choice(h))
    days, away = trial["days"], trial["away"]
    done, backups = trial["done"], trial["backups"]
    today = date.today()
    rows = rehearse(live, days, away, done, today, covering=backups)
    verify(live, rows, today, completed=done, covering=backups, days=days, away=away)
    if date.today() != today or not card.current() or h.dialog or not card.valid(receipt):
        raise ValueError(STALE)
    return trial, live


def _watch(modal, current, retire):
    """One bounded monitor per open dialog. Every action rechecks independently."""
    from gi.repository import GLib

    source = 0

    def tick():
        nonlocal source
        if current():
            return True
        source = 0
        retire()
        return False

    def closed(*_):
        nonlocal source
        if source:
            GLib.source_remove(source)
            source = 0

    modal.connect("destroy", closed)
    source = GLib.timeout_add_seconds(1, tick)


def _preview(card, receipt, key):
    from francis_home_view import txt
    from francis_scenario_view import before_preview

    h = card.home
    if h.dialog or not _current(card, receipt):
        _forget(card, receipt)
        return

    def apply():
        if h.dialog:
            return
        try:
            from francis_pair_context import capture

            trial, live = _scenario(card, receipt, key)
            context = capture(h, live, card.key, key, receipt, trial)
        except _ERRORS:
            _forget(card, receipt)
            h.footer.set_text(INVALID)
            return
        # Draw that exact verified snapshot. visit() would read again,
        # potentially clearing unsaved work or substituting a different task.
        previous = h.view, h.tab, h.days, h.away, h.assume, h.covering, h.comparing
        old_context = getattr(h, "_pair_context", None)
        h._pair_context = context
        h.view, h.tab = live, "perspective"
        h.days, h.away = trial["days"], trial["away"]
        h.assume, h.covering = set(trial["done"]), set(trial["backups"])
        h.comparing = False
        try:
            if not h.draw():
                raise ValueError(INVALID)
        except _ERRORS:
            h._pair_context = old_context
            h.view, h.tab, h.days, h.away, h.assume, h.covering, h.comparing = previous
            try:
                h.draw()
            except _ERRORS:
                h.clear()
            h.footer.set_text(INVALID)

    if not h.assume and not h.covering:
        before_preview(h, apply)
        return

    # The ordinary replacement prompt promises to discard the old assumptions.
    # This action instead extends them, preserving backups or refusing conflict.
    def fill(panel, _):
        modal = h.dialog
        txt(panel, "Your current assumptions will stay in this preview.", "sub", limit=44)
        txt(panel, "Assume both tasks are complete", "ice")
        for task in (card.key, key):
            txt(panel, card.view["items"][task]["title"], "body", limit=47)
        txt(
            panel,
            "Only the preview in Perspective changes. Saved scenarios and real work stay as they are.",
            "meta",
            limit=48,
        )

        def retire():
            modal.destroy()
            _forget(card, receipt)

        _watch(modal, lambda: h.dialog is modal and _current(card, receipt), retire)

    def confirm(_):
        if not _current(card, receipt):
            raise ValueError(STALE)

    h.form("Extend this preview?", "Keep and preview", fill, confirm, desktop=True, then=apply)


def _impact(receipt, comparison, option):
    """Show both marginal gains and the specific rows that would still wait."""
    gained = list(option.follows)
    waiting = sorted(
        k for k in (*comparison["multiple"], *comparison["self_links"]) if option.key in receipt["waiting"][k]
    )
    return [(k, True) for k in gained] + [(k, False) for k in waiting]


def show(card, receipt):
    from gi.repository import Gtk
    from francis_home_view import box, btn, pack, txt, rule

    h = card.home
    if h.dialog:
        return
    if not _current(card, receipt):
        _forget(card, receipt)
        return
    comparison = receipt["comparison"]
    options = links.options(comparison)
    items = card.view["items"]

    def fill(panel, _):
        modal = h.dialog
        modal.set_default_size(690, -1)
        pane = box(panel, True, 8, True)
        scroll = pack(pane, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        # Scroll headings too, keeping long titles from pushing controls
        # past the work area.
        scroll.set_min_content_height(459)
        sheet = box(v=True, gap=9)
        sheet.set_margin_end(16)
        head = box(sheet, True, 5)
        content = box(sheet, True, 8)
        scroll.add(sheet)
        controls = box(pane, gap=9)
        retired = False

        def retire():
            nonlocal retired
            if retired or h.dialog is not modal:
                return
            retired = True
            # Clear every old name and action immediately. Keep the allocated
            # region so that Close stays stationary through the next GTK layout.
            if pane.get_mapped():
                pane.set_size_request(pane.get_allocated_width(), pane.get_allocated_height())
            for child in pane.get_children():
                child.destroy()
            txt(pane, STALE, "warn", limit=60).show()
            _forget(card, receipt)

        def active():
            return not retired and h.dialog is modal and _current(card, receipt)

        def valid():
            if active():
                return True
            retire()
            return False

        def visit(key):
            if valid():
                modal.destroy()
                h.focus_record(card.view, key)

        def preview(key):
            if not valid():
                return
            modal.destroy()
            _preview(card, receipt, key)

        def reset():
            for widget in (head, content, controls):
                for old in widget.get_children():
                    old.destroy()
            scroll.get_vadjustment().set_value(0)

        def pager(index, count, page, size):
            box(controls, grow=True)
            if count > size:
                txt(controls, f"{index + 1}–{min(index + size, count)} of {count}", "meta")
                if index:
                    btn(controls, "Previous", lambda: page(index - size))
                if index + size < count:
                    btn(controls, "Next", lambda: page(index + size))
            pane.show_all()

        def details(option, offset, back):
            if not valid():
                return
            reset()
            group = _impact(receipt, comparison, option)
            txt(head, "IF BOTH ARE COMPLETED", "kicker")
            txt(head, items[option.key]["title"], "sub", limit=60)
            txt(head, "With " + items[card.key]["title"], "body", limit=67)
            count = len(option.follows)
            txt(
                head,
                f"{count} more would clear their last prerequisite    ·    {len(group) - count} would still wait",
                "ice",
                limit=69,
            )
            txt(head, "Dates and coverage are from current records. Delivery remains unconfirmed.", "meta", limit=72)
            for child, cleared in group[offset : offset + IMPACT_PAGE]:
                item = items[child]
                row = box(content)
                desc = box(row, True, 3, True)
                txt(desc, "Last prerequisite cleared" if cleared else "Still waiting", "ice")
                txt(desc, item["title"], "body", limit=42)
                due = "Due " + item["due"] if item["due"] else "No due date"
                txt(desc, _OWNERS[item["owner"]] + "    ·    " + due, "meta", limit=42)
                btn(row, "Open follow-up", lambda k=child: visit(k)).set_valign(Gtk.Align.CENTER)
                rule(content)
            btn(controls, "Back to comparison", lambda: ranking(back))
            pager(offset, len(group), lambda n: details(option, n, back), IMPACT_PAGE)

        def ranking(offset):
            if not valid():
                return
            reset()
            txt(head, "IF YOU FINISH THIS TASK", "kicker")
            txt(head, items[card.key]["title"], "sub", limit=60)
            txt(head, links.summary(comparison), "body", limit=70)
            txt(head, "Direct queued and running follow-ups only. Delivery is unconfirmed.", "meta", limit=75)
            if h.covering or h.assume:
                txt(head, "Current preview included. Backups do not count as completion.", "ice", limit=72)
            if not options:
                txt(content, "No additional prerequisite to compare in this preview.", "meta")
            tied = len(comparison["leaders"]) > 1
            for option in options[offset : offset + RANK_PAGE]:
                parent = items[option.key]
                block = box(content, True, 4)
                band = box(block, gap=9)
                txt(band, parent["title"], "sub", True, limit=37)
                count = len(option.follows)
                lead = ("Tied" if tied else "Most follow-ups") + "   ·   " if option.leader else ""
                txt(band, lead + f"{count} more", "ice", limit=27)
                conflict = option.key in h.covering or card.key in h.covering
                info = [_STATUS[parent["status"]]]
                if option.upstream:
                    info.append("Upstream work open")
                if option.unowned:
                    info.append(f"Coverage unknown for {len(option.unowned)}")
                if option.undated:
                    info.append(f"No date for {len(option.undated)}")
                if conflict:
                    info.append("Backup in use. Adjust in Living Future first.")
                txt(
                    block,
                    "   ·   ".join(info),
                    "warn" if conflict or option.unknown or option.blocked else "meta",
                    limit=71,
                )
                actions = box(block, gap=8)
                btn(actions, "Open prerequisite", lambda k=option.key: visit(k))
                btn(actions, "Inspect impact", lambda opt=option: details(opt, 0, offset))
                box(actions, grow=True)
                btn(actions, "Preview both", lambda k=option.key: preview(k), "strong").set_sensitive(
                    bool(count) and not conflict
                )
                rule(content)
            txt(controls, "Preview only   ·   Valid for one minute", "meta")
            pager(offset, len(options), ranking, RANK_PAGE)

        ranking(0)
        if not retired:
            _watch(modal, active, retire)

    h.form("Compare prerequisites", None, fill)
