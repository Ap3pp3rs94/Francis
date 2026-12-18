"""A cancellable second opinion in Home. Navigation invalidates the handoff."""

from datetime import date, datetime
import threading
import time

from gi.repository import GLib, Gtk
import francis_hive_review as hive


class Handoff:
    def __init__(self, home, container):
        from francis_home_view import txt, box, btn

        self.home = home
        self.container = container
        self.view = home.view
        self.key = home.selected
        self.stop = None
        self.timer = 0
        self.receipt = None
        self.closed = False
        self.advisor = None
        import francis_reading as layout

        columns = layout.Columns(container, inset=21, reverse=True)
        reading = columns.right
        controls = columns.left
        self.compare_actions = None

        def fit(space):
            self.narrow = bool(space)
            columns.fit(space)
            layout.vertical(controls, self.narrow)
            if self.compare_actions is not None:
                layout.vertical(self.compare_actions, self.narrow)

        layout.layout(home, fit)
        self.title = txt(reading, "HIVE    /    30 DAYS AWAY", "kicker")
        self.message = txt(reading, "What would wait for you? I can check the handoff independently.", "sub", limit=63)
        self.message.get_accessible().set_name("Handoff result")
        self.more = box(reading, True, 7)
        self.start_button = btn(controls, "Check handoff", self.start, "strong")
        self.cancel_button = btn(controls, "Stop review", self.cancel)
        self.cancel_button.set_no_show_all(True)
        self.actions = controls
        self.defaults()

    def defaults(self):
        from francis_home_view import txt

        txt(
            self.more,
            "The two local checks use dates, ownership, status and links. They run entirely on this DGX.",
            "meta",
        )

    def current(self):
        return (
            not self.closed
            and not self.home.closed
            and self.home.view is self.view
            and self.home.selected == self.key
            and self.home.tab == "council"
            and self.home.scope == self.view["scope"]
        )

    def drop_advisor(self):
        if self.advisor:
            self.advisor.close()
            self.advisor = None

    def clear(self):
        self.drop_advisor()
        self.receipt = None
        self.compare_actions = None
        for widget in self.more.get_children():
            widget.destroy()
        for b in self.actions.get_children():
            if b not in (self.start_button, self.cancel_button):
                b.destroy()

    def close(self):
        self.drop_advisor()
        self.closed = True
        if self.stop is not None:
            self.stop.set()
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = 0
        self.receipt = None

    def cancel(self):
        if self.stop is not None:
            self.stop.set()
            self.cancel_button.set_sensitive(False)
            self.message.set_text("Stopping local review…")

    def start(self):
        if not self.current() or self.stop is not None:
            return
        if time.time() - self.view["read_at"] >= hive.MAX_AGE - 1:
            # Refresh on request. Never follow the selection into changed work.
            key = self.view["key"]
            h = self.home
            if h.assume or h.covering:
                # A routine Check must never trigger a destructive refresh
                # of a changed scenario, even if its card has aged out.
                try:
                    reading = h.model.fresh(self.view)
                    today = date.today()
                    if (
                        not self.current()
                        or h.dialog
                        or reading["scope"] != h.scope
                        or reading["state"] != "current"
                        or self.key not in reading["items"]
                        or reading["key"] != key
                        or reading["name"] != self.view["name"]
                        or any(date.fromtimestamp(v["read_at"]) != today for v in (reading, self.view))
                        or not 0 <= time.time() - reading["read_at"] < hive.MAX_AGE - 1
                    ):
                        raise ValueError
                except (KeyError, TypeError, ValueError, RuntimeError, OSError, OverflowError):
                    self.invalidate()
                    self.message.set_text(
                        "This reading changed or expired. Your preview is unchanged. Review it before refreshing."
                    )
                    return
                # Rebuild the same selection from that one checked reading.
                h.view = reading
                if not h.guard(h.draw):
                    h.clear()
                    h.footer.set_text("I couldn’t reopen this review. Your preview is unchanged.")
                    return
            else:
                h.reload()
            live = h.handoff
            if live and live.view["key"] == key and live.key == self.key and live.current():
                live.start()
            elif live:
                live.message.set_text(hive.PROBLEM["changed"])
            return
        self.clear()
        self.title.set_text("HIVE    /    30 DAYS AWAY")
        self.start_button.set_sensitive(False)
        self.cancel_button.set_sensitive(True)
        self.cancel_button.show()
        self.message.set_text("Checking the selected evidence…")
        event = self.stop = threading.Event()
        state = {"phase": "starting"}
        model, view, key = self.home.model, self.view, self.key
        # Capture immutable assumptions on GTK's thread. An older running
        # controller may still have the previous worker protocol loaded.
        comparison = {}
        if getattr(hive, "CAN_COMPARE", False):
            from francis_unlock_view import request

            comparison = request(self)

        def worker():
            try:
                result = hive.review(model, view, key, event, lambda s: state.update(phase=s), **comparison)
            except Exception:
                result = dict(state="worker", summary=hive.PROBLEM["worker"])
            state["result"] = result

        def poll():
            if not self.current():
                event.set()
                self.timer = 0
                return False
            if "result" not in state:
                phase = state["phase"]
                if not event.is_set() and phase != "starting":
                    self.message.set_text(
                        "Testing the dependencies…" if phase == "specialist" else "Checking the result independently…"
                    )
                return True
            self.timer = 0
            self.stop = None
            self.start_button.set_sensitive(True)
            self.cancel_button.hide()
            result = state.pop("result")
            if event.is_set():
                result = dict(state="stopped", summary=hive.PROBLEM["stopped"])
            if result["state"] not in ("agree", "uncertain"):
                self.message.set_text(result["summary"])
                return False
            self.show_result(result)
            return False

        self.timer = GLib.timeout_add(30, poll)
        try:
            threading.Thread(target=worker, name="francis-handoff", daemon=True).start()
        except RuntimeError:
            state["result"] = dict(state="worker", summary=hive.PROBLEM["worker"])

    def valid(self, receipt):
        return (
            self.current()
            and receipt["selection"] == self.key
            and receipt["scope"] == self.home.scope
            and receipt["view_key"] == self.view["key"]
            and receipt["day"] == date.today().isoformat()
            and 0 <= time.time() - receipt["seen"] <= 60
            and not hive.STOP.exists()
            and (
                "comparison" not in receipt
                or (
                    type(receipt.get("comparison_until")) in (int, float)
                    and 0 < receipt["comparison_until"] - time.monotonic() <= 60
                )
            )
        )

    def invalidate(self):
        self.clear()
        self.message.set_text("Review expired. Refresh for the latest evidence.")
        self.title.set_text("HIVE    /    30 DAYS AWAY")

    def expire(self):
        if self.receipt and not self.valid(self.receipt):
            self.invalidate()

    def preview(self, *, backup=False):
        from francis_scenario_view import before_preview

        receipt = self.receipt
        if not receipt or not self.valid(receipt):
            self.invalidate()
            return

        def apply():
            if receipt is self.receipt:
                self.apply_preview(backup=backup)

        before_preview(self.home, apply)

    def apply_preview(self, *, backup=False):
        r = self.receipt
        if not r or not self.valid(r):
            self.invalidate()
            return
        try:
            self.home.model.fresh(self.view)
        except (ValueError, RuntimeError, OSError):
            self.invalidate()
            return
        self.home.days = 30
        self.home.away = True
        self.home.comparing = False
        self.home.clear_assumptions()
        (self.home.covering if backup else self.home.assume).add(self.key)
        self.home.visit("perspective")

    def connected(self, result):
        return bool(self.reading(result))

    def reading(self, result):
        """The receipt is volatile. Rebuild routes from current local records."""
        if result is None or result is not self.receipt or not self.valid(result):
            return False
        center = self.home.center
        if center and (not center.active() or center.engine.error):
            return False
        try:
            live = self.home.model.fresh(self.view)
            if live["scope"] != self.home.scope or live["state"] != "current":
                return False
            if "comparison" in result:
                from francis_unlock_view import validated

                validated(self, result, live)
            expected = hive.followups(live, self.key)
            if any(result.get(k) != v for k, v in expected.items()):
                return False
            keys = {self.key, *expected["released"], *expected["waiting"]}
            for linked in expected["waiting"].values():
                keys.update(linked)

            def identity(row):
                return {k: v for k, v in row.items() if k != "observed"}

            if self.valid(result) and all(identity(live["items"][k]) == identity(self.view["items"][k]) for k in keys):
                return live
            return False
        except (KeyError, TypeError, ValueError, RuntimeError, OSError):
            return False

    def followup_list(self, result):
        from francis_home_view import txt, btn, box, pack, rule

        h = self.home
        if h.dialog or result is not self.receipt:
            return
        if not self.connected(result):
            self.invalidate()
            return
        items = self.view["items"]
        waiting = result["waiting"]
        ready = result["released"]

        # A task with many prerequisites is broken into small sections.
        # No page loads hundreds of widgets or silently drops an edge.
        def order(k):
            return (items[k]["due"] or "9999-12-31", items[k]["title"].casefold(), k)

        rows = []
        for k in sorted(waiting, key=order):
            deps = sorted(waiting[k], key=order)
            for off in range(0, len(deps), 4):
                rows.append((k, off, deps[off : off + 4]))
        rows.extend((k, 0, ()) for k in sorted(ready, key=order))
        label = {"self": "You", "delegate": "Delegate confirmed", "": "Coverage unknown"}

        def fill(panel, _):
            modal = h.dialog
            modal.set_default_size(662, -1)
            pane = box(panel, True, 10, True)
            txt(pane, "IF COMPLETED    /    " + items[self.key]["title"], "kicker", limit=62)
            txt(
                pane,
                f"{len(ready)} would clear their last prerequisite    ·    {len(waiting)} would still wait",
                "sub",
                limit=61,
            )
            txt(
                pane,
                "Queued and running follow-ups only. Completion here is hypothetical. "
                "An owner or a date does not guarantee delivery.",
                "meta",
                limit=66,
            )
            scroll = pack(pane, Gtk.ScrolledWindow(), True)
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_min_content_height(337)
            content = box(v=True, gap=9)
            content.set_margin_end(18)
            scroll.add(content)
            controls = box(pane, gap=10)
            retired = False

            def valid():
                nonlocal retired
                if retired or h.dialog is not modal:
                    return False
                if self.connected(result):
                    return True
                retired = True
                pane.destroy()
                txt(
                    panel, "The handoff changed or expired. Close this window and refresh the review.", "warn", limit=57
                ).show()
                if self.current() and self.receipt is result:
                    self.invalidate()
                return False

            def visit(k):
                if not valid():
                    return
                modal.destroy()
                h.focus_record(self.view, k)

            def page(offset):
                if not valid():
                    return
                for container in (content, controls):
                    for child in container.get_children():
                        child.destroy()
                scroll.get_vadjustment().set_value(0)
                for k, start, parents in rows[offset : offset + 4]:
                    item = items[k]
                    band = box(content, True, 6)
                    main = box(band, gap=10)
                    left = box(main, True, 3, True)
                    txt(left, "Still waiting" if parents else "Last prerequisite cleared", "ice", limit=39)
                    txt(left, item["title"], "body", limit=42)
                    when = "Due " + item["due"] if item["due"] else "No due date"
                    txt(left, label[item["owner"]] + "    ·    " + when, "meta", limit=42)
                    btn(main, "Open follow-up", lambda k=k: visit(k), "minimal").set_valign(Gtk.Align.CENTER)
                    if parents:
                        total = len(waiting[k])
                        which = f"    /    {start + 1}–{start + len(parents)} of {total}" if total > 4 else ""
                        txt(band, "REMAINING PREREQUISITES" + which, "kicker")
                        for other in parents:
                            line = box(band, gap=10)
                            state = {
                                "blocked": "Blocked",
                                "running": "In progress",
                                "queued": "Queued",
                                "unknown": "Status unknown",
                            }[items[other]["status"]]
                            txt(line, items[other]["title"] + "    ·    " + state, "body", True, 38)
                            btn(line, "Open prerequisite", lambda target=other: visit(target)).set_valign(
                                Gtk.Align.CENTER
                            )
                    rule(content)
                txt(controls, "Review expires after one minute.", "meta", True, 35)
                if len(rows) > 4:
                    txt(controls, f"{offset // 4 + 1} / {(len(rows) + 3) // 4}", "meta")
                    if offset:
                        btn(controls, "Previous", lambda: page(offset - 4))
                    if offset + 4 < len(rows):
                        btn(controls, "Next", lambda: page(offset + 4))
                pane.show_all()

            page(0)
            timer = 0

            def monitor():
                nonlocal timer
                if valid():
                    return True
                timer = 0
                return False

            if not retired:
                timer = GLib.timeout_add_seconds(2, monitor)
            modal.connect("destroy", lambda *_: GLib.source_remove(timer) if timer else None)

        h.form("Follow-ups", None, fill)

    def show_result(self, result):
        from francis_home_view import txt, pack, btn, box

        if not self.valid(result):
            self.invalidate()
            return
        self.receipt = result
        if "comparison" in result and not self.connected(result):
            self.invalidate()
            return
        self.message.set_text(result["summary"])
        self.title.set_text(
            "30 DAYS AWAY    /    "
            + ("MISSING EVIDENCE" if result["state"] == "uncertain" else "INDEPENDENT CHECK AGREES")
        )
        c = self.view["items"][self.key]
        if c["status"] != "done":
            released = result["released"]
            count = len(released)
            if count:
                lead = "If finished, this would clear the last recorded prerequisite for "
                names = [self.view["items"][x]["title"] for x in released[:2]]
                text = (
                    lead
                    + " and ".join(names)
                    + (f" and {count - 2} more" if count > 2 else "")
                    + ". Delivery still needs confirmation."
                )
            else:
                text = "No queued or running follow-up would clear its last prerequisite."
            txt(self.more, text, "body", limit=70)
            if "waiting" in result and (count or result["waiting"]):
                group = result["coverage"]
                facts = []
                if result["waiting"]:
                    facts.append(f"{len(result['waiting'])} would still wait on other work.")
                if count:
                    facts.append(
                        f"After clearance    ·    You {len(group['self'])}    ·    Delegate {len(group['delegate'])}"
                        f"    ·    Coverage unknown {len(group['unknown'])}    ·    No date {len(group['undated'])}"
                    )
                txt(self.more, " ".join(facts), "meta", limit=70)
                self.compare_actions = row = box(self.more, self.narrow, 7)
                btn(row, "Review follow-ups", lambda: self.followup_list(result))
                if "comparison" in result:
                    from francis_unlock_view import show

                    btn(row, "Compare prerequisites", lambda: show(self, result))
            btn(self.actions, "Preview completion", self.preview)
            if c["owner"] in ("", "self"):
                btn(self.actions, "Preview backup", lambda: self.preview(backup=True))
        btn(self.actions, "Evidence", self.home.evidence, "minimal")
        when = datetime.fromtimestamp(result["seen"]).strftime("%-I:%M:%S %p")
        expander = pack(self.more, Gtk.Expander(label=f"How I checked    ·    {when}"))
        detail = box(None, True, 6)
        expander.add(detail)
        txt(
            detail,
            "One local specialist followed the links. A second process checked them independently. Neither can assign work.",
            "body",
            limit=63,
        )
        for check in result["checks"]:
            if check["finding"] != result["summary"]:
                txt(detail, check["finding"], "meta")
        rss = max(step["rss_kib"] or 0 for step in result["steps"])
        txt(
            detail,
            f"{result['facts']} records    ·    {round(result['elapsed_ms'])} ms    ·    Peak per worker {rss / 1024:.1f} MiB",
            "ice",
        )
        txt(detail, "Local trace   " + result["trace"] + "    ·    Cleared on leaving this view", "meta")
        self.advisor = Opinion(self)
        self.more.show_all()
        self.actions.show_all()


class Opinion:
    """No handling of ordinary conversation. Each local opinion needs a new preview."""

    def __init__(self, card):
        from francis_home_view import box, btn

        self.card = card
        self.button = btn(card.actions, "Ask Francis", self.preview)
        self.pane = box(card.more, True, 6)
        self.event = None
        self.timer = 0
        self.ticket = None
        self.closed = False

    def close(self):
        self.closed = True
        if self.event is not None:
            self.event.set()
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = 0
        self.ticket = None

    def reset(self):
        for widget in self.pane.get_children():
            widget.destroy()
        self.ticket = None
        self.button.set_sensitive(True)

    def current(self):
        return not self.closed and self.card.receipt and self.card.valid(self.card.receipt)

    def preview(self):
        from francis_home_view import box, btn, txt, rule
        from francis_hive_advice import Once

        card = self.card
        if not self.current() or self.event is not None:
            return
        self.reset()
        try:
            self.ticket = Once(card.home.model, card.view, card.receipt)
        except (OSError, ValueError, KeyError, RuntimeError):
            card.invalidate()
            return
        self.button.set_sensitive(False)
        rule(self.pane)
        txt(self.pane, "One local opinion    /    Nemotron Bolt", "sub")
        txt(
            self.pane,
            "Bolt will use only these five labels to choose a check for your 30 days away. I’ll run it on this DGX. Names, exact dates and notes stay out of the prompt.",
            "body",
        )
        values = "    ·    ".join(k.replace("_", " ").capitalize() + "  " + v for k, v in self.ticket.facts.items())
        txt(self.pane, values, "ice", limit=70)
        controls = box(self.pane)
        btn(controls, "Ask Bolt once", self.send, "strong")
        btn(controls, "Cancel", self.reset)
        self.pane.show_all()

    def cancel(self):
        if self.event is not None:
            self.event.set()
            self.state.set_text("Stopping. I won’t apply the result.")

    def send(self):
        from francis_home_view import box, btn, txt
        import francis_hive_advice as ai

        if not self.current() or self.ticket is None or self.event is not None:
            return
        ticket = self.ticket
        self.reset()
        self.button.set_sensitive(False)
        event = self.event = threading.Event()
        self.state = txt(self.pane, "Waiting for Bolt on this DGX…", "ice")
        btn(box(self.pane), "Stop opinion", self.cancel, "minimal")
        self.pane.show_all()
        model, view, receipt = self.card.home.model, self.card.view, self.card.receipt
        out = []

        def worker():
            try:
                from francis_followthrough import execute_once

                result = execute_once(model, view, receipt, ticket, event)
            except Exception:
                result = {"state": "offline"}
            out.append(result)

        def poll():
            if not self.current():
                event.set()
                self.timer = 0
                return False
            if not out:
                return True
            self.timer = 0
            result = out[0]
            self.event = None
            if event.is_set():
                result = dict(state="cancelled")
            self.reset()
            if result["state"] == "suggested":
                self.button.set_sensitive(False)
                txt(self.pane, "Same first step" if result["agrees"] else "Two different priorities", "sub")
                txt(self.pane, "Initial review    /    " + result["local_first"], "body")
                txt(self.pane, "Local Bolt    /    " + result["opinion"], "ice")
                finding = result["finding"]
                try:
                    ticket.validate(model, view, receipt)
                    if not self.current():
                        raise ValueError
                except (ValueError, KeyError, RuntimeError, OSError):
                    self.card.invalidate()
                    return False
                txt(self.pane, "Local findings", "sub")
                for message in finding.lines:
                    txt(self.pane, message, "body", limit=65)
                txt(self.pane, "I checked the scenario on the DGX. No tasks changed and no draft was sent.", "meta")

                def inspect():
                    if not self.current():
                        return
                    try:
                        ticket.validate(model, view, receipt)
                        finding.preview(self.card.home, view)
                    except (ValueError, KeyError, RuntimeError, OSError):
                        self.card.invalidate()

                def request():
                    from francis_scenario_view import before_preview

                    if self.current():
                        before_preview(self.card.home, inspect)

                btn(box(self.pane), "Inspect scenario", request, "strong")
            else:
                error = ai.ERRORS.get(result["state"], hive.PROBLEM.get(result["state"], ai.ERRORS["offline"]))
                txt(self.pane, error, "warn")
            self.pane.show_all()
            return False

        self.timer = GLib.timeout_add(50, poll)
        try:
            threading.Thread(target=worker, name="francis-second-opinion", daemon=True).start()
        except RuntimeError:
            out.append(dict(state="offline"))
