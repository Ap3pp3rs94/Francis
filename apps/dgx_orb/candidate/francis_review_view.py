"""Display a completed investigation without emitting a question or approving work."""

from datetime import datetime
from francis_home_view import box, btn, txt, rule, Gtk, GLib, pack
from francis_autonomy import pages
from francis_workspace import CHANGED


def show(home, band):
    center = home.center
    coordinator = getattr(center, "coordinator", None)
    if not coordinator:
        return
    view = home.view

    def read():
        if (
            home.closed
            or home.view is not view
            or home.scope != view["scope"]
            or not center.active()
            or center.engine.error
        ):
            return None
        return coordinator.inspect(home.model, view)

    def reveal(index=0, expected=None):
        items = pages(read())
        if not 0 <= index < len(items) or (expected and items[index].signature != expected):
            home.footer.set_text(
                "Review paused."
                if not center.active()
                else "The local check is not ready for this reading. Refresh for the current plan and try again."
            )
            return
        ticket = items[index]

        def current():
            latest = pages(read())
            if index >= len(latest):
                return None
            row = latest[index]
            if (row.signature, row.key, row.observed) == (ticket.signature, ticket.key, ticket.observed):
                return row

        def fill(container, field):
            modal = home.dialog
            parent = box(container, v=True, gap=11, grow=True)
            if len(items) > 1:
                txt(
                    parent,
                    ("First priority" if not index else "Independent item") + f"   ·   {index + 1} of {len(items)}",
                    "meta",
                )
                band = box(parent)

                def swap(target):
                    live = current()
                    modal.destroy()
                    if live:
                        reveal(target, ticket.signature)
                    else:
                        home.footer.set_text(CHANGED)

                if index:
                    btn(band, "First priority", lambda: swap(0))
                if index > 1:
                    btn(band, "Previous", lambda: swap(index - 1))
                if index + 1 < len(items):
                    btn(band, "Next investigation", lambda: swap(index + 1))
            scroll = pack(parent, Gtk.ScrolledWindow(), True)
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_min_content_height(340)
            body = box(v=True, gap=9)
            body.set_margin_end(14)
            scroll.add(body)
            txt(
                body,
                ticket.label + "   ·   " + datetime.fromtimestamp(ticket.observed).strftime("%b %-d, %-I:%M %p"),
                "kicker",
                limit=44,
            )
            txt(body, view["items"][ticket.key]["title"], "sub", limit=42)
            if getattr(ticket, "objective", ""):
                txt(body, "MY GOAL" if not index else "ALTERNATIVE GOAL", "kicker", limit=44)
                txt(body, ticket.objective, "body", limit=46)
                rule(body)
            for line in ticket.packet:
                txt(body, line, "body", limit=46)
            rule(body)
            diagnostic = ticket.trial == "diagnostic"
            if diagnostic:
                txt(body, "Source review only. Nothing was assigned or sent.", "meta", limit=44)
            else:
                txt(
                    body,
                    (
                        "Two checks agree on the recorded forecast."
                        if ticket.status == "agree"
                        else "The independent check found incomplete evidence."
                    )
                    + " The scenario is an assumption. Nothing was assigned or sent.",
                    "meta",
                    limit=44,
                )
            actions = box(parent)

            def go(tab):
                modal.destroy()
                if tab in ("outlook", "inspect"):
                    from francis_scenario_view import before_preview

                    before_preview(home, lambda: apply(tab))
                else:
                    apply(tab)

            def apply(tab):
                live = current()
                if not live or (tab in ("inspect", "outlook") and live.trial == "diagnostic"):
                    home.footer.set_text(CHANGED)
                    return
                if tab == "inspect":
                    return home.guard(lambda: live.finding.preview(home, view))
                if tab == "outlook":
                    home.clear_assumptions()
                    home.comparing = False
                    home.days, home.away = 30, True
                    (home.assume if ticket.trial == "completion" else home.covering).add(ticket.key)
                home.pick(ticket.key, tab)

            if (
                not diagnostic
                and ticket.finding
                and (ticket.finding.focus != ticket.key or ticket.finding.covering and ticket.finding.completed)
            ):
                btn(box(body), "Inspect scenario", lambda: go("inspect"), "minimal")
            btn(actions, "Open in Focus", lambda: go("focus"))
            if not diagnostic:
                btn(actions, "See preview", lambda: go("outlook"))
            btn(actions, "Decide", lambda: go("shadow"), "strong")

            # A review can stay open while another process edits a plan. Retire
            # expired details in place without closing the window or navigating.
            def monitor():
                nonlocal timer
                if home.dialog is modal and current():
                    return True
                timer = 0
                if home.dialog is modal:
                    parent.destroy()
                    txt(container, CHANGED, "warn", limit=45).show()
                return False

            timer = GLib.timeout_add_seconds(3, monitor)
            modal.connect("destroy", lambda *_: GLib.source_remove(timer) if timer else None)

        home.form("Francis’s review", None, fill)

    btn(band, "Francis’s review", lambda: home.guard(reveal), "minimal")
