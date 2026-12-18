"""Private window into existing app observations and scoped work readings."""

from datetime import datetime
from francis_home_view import GLib, Gtk, btn, box, txt, pack, rule
from francis_workspace import CHANGED
from francis_autonomy import pages, STOP


def controller(h):
    c = h.center
    return getattr(getattr(c, "coordinator", None), "awareness", None)


def _available(h):
    c = h.center
    return (
        controller(h)
        and not h.closed
        and h.view
        and h.view["state"] == "current"
        and h.view["scope"] == h.scope
        and c.active()
        and not c.engine.error
        and not STOP.exists()
    )


def _situation(h):
    if not _available(h):
        return None
    current = controller(h)
    current.permit(h.attention, h.center.engine.prefs.context)
    state = current.read(h.view)
    if state:
        # A decision or its removal can change an empty or populated queue
        # without changing the board. Let the next live signal take priority
        # when an older one expires within the same observation.
        from francis_recap import signals

        fresh = signals(h.model, h.view)
        now = current.wall()
        prior = [(k, t) for k, t, until in state.source.signals if now < until]
        if prior != [(k, t) for k, t, until in fresh if now < until]:
            return None
    return state


def _time(t):
    return datetime.fromtimestamp(t).strftime("%-I:%M %p")


def _summary(view):
    rows = view["open"]
    n = sum(r["status"] == "blocked" for r in rows)
    return f"{len(rows)} open    ·    {n} blocked"


def memory(h, parent):
    if not _available(h):
        return
    row = box(parent, gap=10)
    state = _situation(h)
    text = _summary(h.view)
    if state and state.changes:
        n = len(state.changes)
        text += f"    ·    {n} recent " + ("change" if n == 1 else "changes")
    txt(row, "Current work    /    " + text, "meta", True, 52)
    btn(row, "See what changed", lambda: h.guard(lambda: show(h)), "minimal")


def show(h):
    """Recheck sources before navigation, including after any edit or expiry."""
    if not _available(h) or h.dialog:
        h.footer.set_text("Resume Francis and refresh this workspace for a current reading.")
        return
    view = h.view
    h.model.fresh(view)
    coordinator = h.center.coordinator
    state = _situation(h)
    items = pages(coordinator.inspect(h.model, view)) if state else ()
    if state and (not _situation(h) or (state.priority and not items)):
        raise ValueError(CHANGED)
    active = state.priority if state else None
    key = active or (h.selected if h.selected in view["items"] and view["items"][h.selected] in view["open"] else None)
    ticket = next((r for r in items if r.key == key), None)
    note = h.model.guidance(view, key).linked if key else ()
    notice = "This reading changed. Close and open Now for an update."

    def valid():
        if not _available(h) or h.view is not view:
            return False
        h.model.fresh(view)
        new = _situation(h)
        if state and (
            not new
            or (new.visit, new.linked, new.priority, new.changes)
            != (state.visit, state.linked, state.priority, state.changes)
        ):
            return False
        if key and h.model.guidance(view, key).linked != note:
            return False
        if ticket:
            ok = pages(coordinator.inspect(h.model, view))
            return any((r.key, r.signature, r.observed) == (key, ticket.signature, ticket.observed) for r in ok)
        return True

    def fill(p, _):
        modal = h.dialog
        modal.set_default_size(588, -1)
        pane = box(p, v=True, gap=12, grow=True)
        stamp = state.source.observed if state else view["read_at"]
        title = h.view["name"] + "    /    " + _time(stamp)
        header = box(pane)
        txt(header, title, "kicker", True, 29)
        from francis_recap_view import attention

        btn(header, "Needs you", lambda: go(lambda: attention(h)), "strong")
        btn(header, "Catch up", lambda: go(h.catch_up), "minimal")
        txt(pane, _summary(view) + f"    ·    {len(items)} investigated", "sub", limit=57)
        scroll = pack(pane, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(345)
        body = box(v=True, gap=10)
        body.set_margin_end(14)
        scroll.add(body)

        def go(callback):
            if h.dialog is not modal or not h.guard(valid):
                modal.destroy()
                h.footer.set_text(notice)
                return
            modal.destroy()
            h.guard(callback)

        if key:
            txt(
                body,
                state.reason if active else "Selected in Focus. The automatic reading is pending.",
                "meta",
                limit=60,
            )
            case = view["items"][key]
            txt(body, case["title"], "sub", limit=51)
            origin = "Local plan" if case["local"] else "Hermes board"
            txt(
                body,
                origin
                + "    ·    "
                + case["status"].capitalize()
                + "    ·    "
                + ("Due " + case["due"] if case["due"] else "No confirmed deadline"),
                "body",
                limit=54,
            )
            if ticket and getattr(ticket, "objective", ""):
                txt(body, "MY GOAL" if ticket is items[0] else "ALTERNATIVE GOAL", "kicker", limit=54)
                txt(body, ticket.objective, "body", limit=54)
                rule(body)
            if ticket and ticket.trial == "diagnostic":
                for line in ticket.packet:
                    txt(body, line, "body", limit=54)
            elif ticket and ticket.finding:
                for line in ticket.finding.lines:
                    txt(body, line, "body", limit=54)
                if ticket.status == "uncertain":
                    txt(body, "The forecast has missing evidence.", "warn", limit=54)
            elif state:
                txt(body, "This item has no independent review in this reading.", "meta")
            r = box(body, gap=7)
            btn(r, "Open in Focus", lambda: go(lambda: h.pick(key, "focus")), "strong")
            btn(r, "Ask about work", lambda: go(lambda: h.ask_guidance(view, key, None)))
            btn(r, "Review decision", lambda: go(lambda: h.pick(key, "shadow")), "minimal")
            if note:
                btn(box(body), "Ask with guidance", lambda: go(lambda: h.ask_guidance(view, key, note[0])))
        else:
            txt(body, "No open item in this reading." if not view["open"] else "The next review is pending.", "body")
        rule(body)
        # Show only the same completed local reading that is visible in controls.
        independent = getattr(getattr(h.center, "business_review", None), "text", None)
        if independent:
            txt(body, "WHAT I’M QUESTIONING", "kicker")
            txt(body, independent, "body", limit=54)
            rule(body)
        txt(body, "CHANGES    /    THIS SESSION", "kicker")
        if state and state.changes:
            txt(
                body,
                "Changes since the reading at " + _time(state.compared) + ". Removed items are omitted.",
                "meta",
                limit=58,
            )
            for k, label in state.changes[:8]:
                r = box(body)
                left = box(r, v=True, gap=3, grow=True)
                txt(left, label, "meta", limit=44)
                txt(left, view["items"][k]["title"], "body", limit=43)
                btn(r, "Inspect", lambda k=k: go(lambda: h.pick(k, "focus")), "minimal")
            if len(state.changes) > 8:
                txt(
                    body,
                    f"Showing 8 of {len(state.changes)} changes. Open Focus for the full work list.",
                    "meta",
                    limit=56,
                )
        else:
            txt(
                body,
                (
                    "No changes among current records since " + _time(state.compared) + "."
                    if state and state.compared
                    else "I need a second reading to identify changes."
                ),
                "meta",
                limit=58,
            )
        rule(body)
        txt(body, "DESKTOP    /    THIS WORKSPACE", "kicker")
        awareness = controller(h)
        visit = state.visit if state else None
        app = next((a for a in h.attention.items if visit and a.key == visit.app), None)
        if app:
            txt(body, app.name + "    ·    Recent " + visit.category + " app", "body", limit=54)
            if state.linked:
                txt(body, "You linked this app to “" + view["items"][state.linked]["title"] + "”.", "meta", limit=58)
                if state.linked != key:
                    btn(box(body), "Open linked task", lambda: go(lambda: h.pick(state.linked, "focus")))
            elif h.selected and view["items"][h.selected] in view["open"]:
                selected = h.selected
                txt(
                    body,
                    "I don’t know what you used it for. Link this app to “"
                    + view["items"][selected]["title"]
                    + "” for up to 30 minutes? This replaces any previous link.",
                    "meta",
                    limit=58,
                )

                def link():
                    if selected != h.selected:
                        raise ValueError(CHANGED)
                    awareness.link(view, selected, visit)
                    show(h)

                btn(box(body), "Link for 30 minutes", lambda: go(link))
        else:
            txt(
                body,
                "No recent eligible app. Browser pages, meeting contents and private windows are not used here."
                if h.center.engine.prefs.context
                else "App context is off.",
                "meta",
                limit=58,
            )
        if awareness.connection:
            link = awareness.connection

            def forget():
                if awareness.connection == link:
                    awareness.forget_app()
                show(h)

            btn(box(body), "Remove app link", lambda: go(forget), "minimal")
        txt(pane, "Work changes and the app link stay in this session. Neither is a saved decision.", "meta", limit=61)

        def monitor():
            nonlocal timer
            if h.dialog is modal and h.guard(valid):
                return True
            timer = 0
            if h.dialog is modal:
                pane.destroy()
                txt(p, notice, "warn", limit=54).show()
            return False

        timer = GLib.timeout_add_seconds(2, monitor)
        modal.connect("destroy", lambda *_: GLib.source_remove(timer) if timer else None)

    h.form("Now", None, fill)
