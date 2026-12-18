"""Review dated evidence and optional, separate first-person reports."""

from datetime import date, datetime, timedelta
from functools import partial
from francis_home_view import GLib, Gtk, box, btn, pack, txt, rule, LABEL, stamp
from francis_autonomy import STOP
from francis_baseline_view import _STATUS
import francis_recap as recap

SIZE = 6
PERIODS = ((1, "24 hours"), (7, "7 days"), (30, "30 days"), (0, "Saved forecast"))


def _timing(interval, event):
    # Preserve the old date-only display contract in an older, open session.
    compare = getattr(interval, "timing", None)
    when = (
        compare(event)
        if callable(compare)
        else "unknown"
        if date.fromtimestamp(event.stamp) == interval.start
        else "after"
    )
    return {
        "before": "Before forecast",
        "same": "Same second · order unknown",
        "unknown": "First day · time unknown",
        "after": "",
    }[when]


def _complete_history_available(view):
    # An older running controller can load just this view. Keep its own
    # forecast and rolling tabs intact until all readers support identity.
    matches = getattr(getattr(recap, "_decisions", None), "current", None)
    return (
        callable(matches)
        and getattr(recap, "belongs", None) is matches
        and callable(getattr(recap.horizon, "window_events", None))
        and all(row.get("local") or "source_key" in row for row in view["cases"])
    )


def _listen(h, modal, controls, note, available, valid, review, view, *, reader=None, kind="recap"):
    """A single click for local counts. No replay after a page change."""
    from francis_briefing import recent

    job = None
    timer = expiry = 0
    dates = note.get_text()

    def status(s):
        note.set_text(dates + "\n" + s)

    def label(s):
        button.set_label(s)
        button.get_accessible().set_name(s)

    def stop(*_, destroy=False):
        nonlocal timer, job
        if timer:
            GLib.source_remove(timer)
            timer = 0
        if job:
            job.cancel()
            job = None
            if not destroy:
                label("Hear " + kind)
                status("Summary stopped.")

    def ready():
        return (
            available()
            and h.dialog is modal
            and modal.is_active()
            and (h.center is None or not h.center.quiet())
            and not getattr(h, "briefing", None)
            and not getattr(h, "preview_job", None)
        )

    def tick():
        nonlocal job, timer
        if not ready():
            timer = 0
            stop()
            return False
        status(job.note)
        if not job.done.is_set():
            return True
        timer = 0
        job = None
        label("Hear " + kind)
        return False

    def voice_current():
        if recent(review.captured):
            return True
        stop()
        button.set_sensitive(False)
        status("Reopen Catch up for fresh audio. You can keep reading.")
        return False

    def begin():
        nonlocal job, timer
        if job:
            stop()
            return
        if not valid() or not voice_current():
            return
        if not ready():
            status("Bring Catch up into focus and check quiet hours.")
            return
        import francis_retrospective as retro

        job = (reader or retro.reader)(h.model, view, review, h.center.binding if h.center else None)
        label("Stop " + kind)
        status(job.note)
        timer = GLib.timeout_add(100, tick)
        try:
            job.start()
        except (RuntimeError, OSError):
            stop()
            status("Voice could not start. You can keep reading.")

    status(
        "Counts and next steps only. Names and choices stay private."
        if kind != "recap"
        else "Only counts are spoken. Task names and decisions stay private."
    )
    button = btn(controls, "Hear " + kind, begin)

    def check_age():
        nonlocal expiry
        if voice_current():
            return True
        expiry = 0
        return False

    if voice_current():
        expiry = GLib.timeout_add(1000, check_age)
    handle = modal.connect("focus-out-event", lambda *_: stop() or False)

    def retire(*_):
        if expiry:
            GLib.source_remove(expiry)
        stop(destroy=True)
        if modal.handler_is_connected(handle):
            modal.disconnect(handle)

    button.connect("destroy", retire)


def _check_outlook(h, body, controls, valid, view, brief, window, row):
    """A click starts one cancellable review. No work on the GTK thread."""
    import threading
    import time
    import francis_hive_review as hive

    if not getattr(hive, "CAN_CHECK_MARKS", False):
        txt(body, "Reopen Francis for independent checks.", "meta")
        return
    model, key = h.model, row.delta.key
    note = txt(body, "Two local checks can compare these marks and the next 30 days.", "meta", limit=59)
    job = None
    timer = 0
    closed = False

    def name(s):
        button.set_label(s)
        button.get_accessible().set_name(s)

    def click():
        nonlocal job, timer
        if job:
            job.set()
            button.set_sensitive(False)
            note.set_text("Stopping the checks…")
            return
        if closed or not valid():
            return
        job = cancel = threading.Event()
        state = {}
        name("Stop checks")
        note.set_text("Comparing the dated marks and checking the current plan…")

        def compute():
            try:
                fresh = model.fresh(view)
                result = hive.review(model, fresh, key, cancel, timeline=(brief, window))
            except (ValueError, OSError, RuntimeError):
                result = {"state": "changed"}
            except Exception:
                result = {"state": "worker"}
            state["answer"] = result

        def poll():
            nonlocal job, timer
            if closed:
                return False
            if "answer" not in state:
                return True
            timer = 0
            job = None
            if not valid():
                return False
            button.set_sensitive(True)
            name("Check outlook")
            result = state.pop("answer")
            code = "stopped" if cancel.is_set() else result.get("state")
            if code not in ("agree", "uncertain"):
                note.set_text(hive.PROBLEM.get(code, hive.PROBLEM["worker"]))
                return False
            if (
                result.get("authority_claim") is not False
                or result.get("view_key") != view["key"]
                or result.get("scope") != view["scope"]
                or result.get("selection") != key
                or result.get("baseline") not in LABEL
                or result.get("day") != date.today().isoformat()
                or not 0 <= time.time() - result["observed"] < hive.MAX_AGE
                or "marks" not in result
            ):
                note.set_text(hive.PROBLEM["changed"])
                return False
            lead = "Both checks agree on the dated counts."
            plan = LABEL[result["baseline"]] if code == "agree" else "Unverified"
            note.set_text(lead + " Next 30 days without you · " + plan + ". Delivery and coverage remain unverified.")

            def expire():
                nonlocal timer
                if closed:
                    return False
                if 0 <= time.time() - result["observed"] < hive.MAX_AGE:
                    return True
                timer = 0
                note.set_text("This check expired. Check the outlook again for a fresh reading.")
                return False

            timer = GLib.timeout_add(500, expire)
            return False

        if timer:
            GLib.source_remove(timer)
        timer = GLib.timeout_add(55, poll)
        try:
            threading.Thread(target=compute, name="francis-outcomes", daemon=True).start()
        except RuntimeError:
            state["answer"] = {"state": "worker"}

    def end(*_):
        nonlocal closed, timer
        closed = True
        if job:
            job.set()
        if timer:
            GLib.source_remove(timer)
        timer = 0

    button = btn(controls, "Check outlook", click)
    button.connect("destroy", end)


def show(h, *, forecast_token=None, start_here=False):
    if h.closed or h.dialog:
        return

    def available():
        return (
            not h.closed
            and not STOP.exists()
            and h.scope == view["scope"]
            and h.view is view
            and (h.center is None or h.center.active() and not h.center.engine.error)
        )

    view = h.view
    if not view or not available():
        h.footer.set_text("Resume Francis and refresh the workspace to catch up.")
        return
    report = recap.build(h.model, view)
    if forecast_token is not None and (report.saved != forecast_token or report.baseline != "current"):
        raise ValueError(recap.STALE)
    from francis_catch import summarize

    def briefing():
        return summarize(view, report, recap.needs(h.model, view, report))

    initial = briefing() if start_here else None

    def fill(p, _):
        modal = h.dialog
        modal.set_default_size(658, -1)
        pane = box(p, v=True, gap=12, grow=True)
        txt(pane, view["name"] + "    /    " + stamp(report.captured) + "    /    LOCAL", "kicker", limit=65)
        periods = box(pane, gap=8)
        tabs = {}
        title = txt(pane, "", "sub", limit=62)
        caption = txt(pane, "", "meta", limit=66)
        scroll = pack(pane, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(354)
        body = box(v=True, gap=10)
        body.set_margin_end(14)
        scroll.add(body)
        controls = box(pane, gap=9)
        timer = 0
        period = 7 if report.recent(7) or not report.recent(30) else 30
        first = 0
        retired = False
        interval = full = None
        watching = None

        def watch(fn):
            nonlocal watching
            watching = fn

        dated_available = hasattr(recap, "window") and hasattr(recap.horizon, "window_events")
        selected = None
        by_key = {r.key: r for r in report.since if r.key is not None}

        def valid():
            nonlocal retired
            if retired or h.dialog is not modal:
                return False

            def current():
                if watching is not None and not watching():
                    return False
                if full is not None:
                    return full.validate(h.model, view, report)
                if interval is not None:
                    return interval.validate(h.model, view, report)
                return report.validate(h.model, view)

            if available() and h.guard(current):
                return True
            retired = True
            if pane.get_mapped():
                pane.set_size_request(pane.get_allocated_width(), pane.get_allocated_height())
            for child in pane.get_children():
                child.destroy()
            txt(pane, recap.STALE, "warn", limit=54).show()
            return False

        def go(callback):
            if valid():
                modal.destroy()
                h.guard(callback)

        def reset():
            watch(None)
            for panel in (body, controls):
                for child in panel.get_children():
                    child.destroy()
            scroll.get_vadjustment().set_value(0)

        def focus(key):
            go(lambda: h.focus_record(view, key))

        def ask(event):
            from francis_counsel_view import open_note

            go(lambda: open_note(h, view, event.key, None, event=event))

        def inspect(key, event=None, delta=None, *, return_to=None):
            if not valid():
                return
            reset()
            item = view["items"][key]
            title.set_text(item["title"])
            caption.set_text(
                "Current status    ·    "
                + _STATUS[item["status"]]
                + "      /      "
                + ("Local plan" if item["local"] else "Hermes board")
            )
            if interval is not None and event:
                delta = by_key[key]
            if event:
                txt(
                    body,
                    datetime.fromtimestamp(event.stamp).astimezone().strftime("%b %-d, %Y    /    %-I:%M:%S %p %Z"),
                    "kicker",
                )
                txt(body, event.label, "sub")
                txt(body, event.detail, "body", limit=59)
                if interval is not None and _timing(interval, event):
                    txt(body, _timing(interval, event) + "    /    Excluded from the results.", "meta", limit=58)
                txt(body, recap.CONTEXT[recap.relevance(event, item["status"], report.captured)], "ice", limit=59)
                rule(body)
            if delta:
                txt(body, "SAVED FORECAST    /    " + report.start.isoformat(), "kicker")
                txt(body, _STATUS[delta.before] + " then    ·    " + _STATUS[delta.status] + " now", "body")
                txt(body, "Projected then    ·    " + LABEL[delta.forecast], "meta")
                if delta.projected:
                    txt(body, "Same dates with today’s plan    ·    " + LABEL[delta.projected], "meta")
                txt(body, "Projections do not establish what happened.", "meta")
                if interval is None:
                    if dated_available:
                        btn(box(body), "Dates for this item", lambda: open_dates(key))
                elif key in interval.later_keys:
                    txt(body, "More recent activity falls outside the forecast dates.", "meta")
                rule(body)
            if key in (interval.partial_keys if interval is not None else report.partial_keys):
                txt(body, "There are gaps in the dates or prerequisites for this item.", "warn", limit=59)
            count, released = recap.consequences(view, key)
            if item["status"] != "done":
                txt(body, "WHAT DEPENDS ON THIS NOW", "kicker")
                txt(body, f"{count} open downstream    ·    {len(released)} waiting on this alone", "body", limit=59)
                if count:
                    txt(
                        body,
                        "Only recorded prerequisites are considered. Clearing one does not guarantee progress.",
                        "meta",
                        limit=59,
                    )
                for linked in released[:4]:
                    r = box(body)
                    txt(r, view["items"][linked]["title"], "body", True, 39)
                    btn(r, "Open follow-up", lambda k=linked: focus(k), "minimal")
                if len(released) > 4:
                    txt(body, "Showing 4 direct follow-ups. See Focus for the work list.", "meta")
            else:
                txt(
                    body,
                    "Marked done in this workspace. Delivery has not been independently checked.",
                    "meta",
                    limit=59,
                )
            btn(
                controls,
                "Back",
                return_to or (lambda: dates_page(first) if interval is not None else list_page(period, first)),
                "minimal",
            )
            box(controls, grow=True)
            if event and event.kind == "decision":
                btn(
                    controls,
                    "Open decision",
                    lambda: go(lambda: h.open_decision(report.decision(h.model, view, event))),
                )
            elif event and interval is None and item["status"] != "done" and key not in report.partial_keys:
                btn(controls, "Ask about change", lambda: ask(event))
            btn(controls, "Open in Focus", lambda: focus(key), "strong")
            pane.show_all()

        def outlook():
            h.comparing = report.baseline == "current"
            h.visit("outlook")

        def forecast():
            if report.baseline != "current":
                title.set_text(
                    {
                        "absent": "No saved forecast",
                        "future": "Check the forecast date",
                        "unreadable": "Forecast unavailable",
                    }[report.baseline]
                )
                caption.set_text("One optional comparison per workspace, stored here on the DGX.")
                if report.baseline == "absent":
                    txt(
                        body,
                        "Save a starting point in Living Future to see which items change, finish or go missing.",
                        "body",
                        limit=60,
                    )
                    txt(
                        body,
                        "Use the 30-day away scenario with no assumptions and at least one open item. Saving requires confirmation.",
                        "meta",
                        limit=60,
                    )
                else:
                    txt(
                        body,
                        "Review the original in Living Future. The current work list is still available in Focus.",
                        "warn",
                        limit=60,
                    )
                return ()
            changed = sum(d.changed is True for d in report.since)
            missing = sum(d.key is None for d in report.since)
            title.set_text(f"Saved {report.start:%b %-d, %Y}    ·    {changed} revised    ·    {missing} unmatched")
            caption.set_text(
                f"{len(report.since)} open at the start. {len(report.outside)} open now outside that set. Missing records do not count as done."
            )
            return (*report.since, *report.outside)

        def add_row(row):
            r = box(body, gap=12)
            left = box(r, v=True, gap=4, grow=True)
            if type(row) is recap.Event:
                key = row.key
                line = stamp(row.stamp) + "    /    " + row.label
                if interval is not None:
                    line = (
                        datetime.fromtimestamp(row.stamp).strftime("%b %-d   ·   %-I:%M:%S %p")
                        + "    /    "
                        + row.label
                    )
                    if _timing(interval, row):
                        line += "    /    " + _timing(interval, row)
                action = partial(inspect, key, event=row)
            elif type(row) is recap.Delta:
                key = row.key
                line = _STATUS[row.before] + "  →  " + _STATUS[row.status] + ("    ·    Revised" if row.changed else "")
                action = partial(inspect, key, delta=row)
            else:
                key = row
                line = "Outside the saved set    ·    " + _STATUS[view["items"][key]["status"]]
                action = partial(inspect, key)
            txt(left, line, "meta", limit=47)
            txt(left, view["items"][key]["title"] if key else "Saved item " + str(row.position), "body", limit=45)
            if key:
                btn(r, "Inspect", action, "minimal").set_valign(Gtk.Align.CENTER)
            rule(body)

        def open_dates(key=None):
            nonlocal interval, selected
            if not valid():
                return
            if key is not None and key not in by_key:
                return
            try:
                interval = recap.window(h.model, view, report)
            except (ValueError, OSError):
                list_page(0)
                if not retired:
                    caption.set_text(
                        "Dated history could not be verified. Refresh or check the original board. No outcomes inferred."
                    )
                return
            selected = key
            dates_page(0, initial=True)

        def outcome_page(group=None, offset=0, detail=None, return_to=None):
            """Compare the original cohort without reclassifying it by today's plan."""
            if not valid() or interval is None:
                return
            import francis_outcomes as outcomes

            findings = h.guard(lambda: outcomes.summarize(report, interval))
            if not findings:
                caption.set_text("I couldn’t verify these outcomes. Refresh to compare.")
                return
            reset()
            original = interval
            import francis_handoff_view as handoffs

            reports = {}
            if handoffs.supported() and detail is None:
                reports = h.guard(lambda: handoffs.index(h.model, view, original, watch))
                if group == "reports" and not reports:
                    group = None
                    offset = 0
            last = original.until - timedelta(days=1)
            dates = f"{original.start:%b %-d, %Y} – {last:%b %-d, %Y}"
            current = "In progress" if date.fromtimestamp(original.captured) < original.until else "Window ended"

            def badge(row):
                when = datetime.fromtimestamp(row.stamp).strftime("    ·    %b %-d") if row.stamp else ""
                return outcomes.LABELS[row.last] + when

            def page(rows):
                txt(controls, f"{offset + 1}–{min(len(rows), offset + SIZE)} of {len(rows)}", "meta", True)
                if offset:
                    btn(controls, "Previous", lambda: outcome_page(group, offset - SIZE))
                if offset + SIZE < len(rows):
                    btn(controls, "Next", lambda: outcome_page(group, offset + SIZE))

            def safe_dates(key):
                nonlocal selected
                if valid() and original is interval:
                    selected = key
                    dates_page(0, initial=True)

            if group is None:
                title.set_text("Forecast outcomes")
                caption.set_text(dates + "    /    " + current)
                total = len(findings)
                marked = sum(bool(r.stamp) for r in findings)
                text = f"{marked} of {total} with dated status marks"
                txt(body, text, "sub")
                txt(
                    body,
                    "Grouped by the original forecast. A completion mark can precede a new block. Neither mark proves who covered the work.",
                    "meta",
                    limit=62,
                )
                for category in outcomes.GROUPS:
                    rows = [r for r in findings if r.delta.forecast == category]
                    if not rows:
                        continue
                    item = box(body, gap=10)
                    left = box(item, v=True, gap=4, grow=True)
                    txt(left, LABEL[category] + "    ·    " + str(len(rows)), "body")
                    finished = sum(bool(r.counts[2]) for r in rows)
                    blocked = sum(r.delta.status == "blocked" for r in rows)
                    txt(left, f"{finished} with completion marks    /    {blocked} blocked now", "meta", limit=43)
                    btn(item, "Review group", lambda k=category: outcome_page(k)).set_valign(Gtk.Align.CENTER)
                    rule(body)
                missing = sum(r.last == "missing" for r in findings)
                uncertain = sum(r.last == "uncertain" for r in findings)
                partial = sum(r.partial and r.last != "uncertain" for r in findings)
                if missing or uncertain or partial:
                    gaps = [
                        f"{missing} missing" if missing else "",
                        f"{uncertain} uncertain identities" if uncertain else "",
                        (f"{partial} records with gaps" if partial > 1 else "1 record with gaps") if partial else "",
                    ]
                    txt(body, "    ·    ".join(g for g in gaps if g), "warn")
                txt(
                    body,
                    "Only later marks within the saved dates count. Missing marks leave the outcome unknown.",
                    "meta",
                    limit=61,
                )
                if reports:
                    txt(
                        body,
                        f"Your handoff reports    ·    {len(reports)}    /    Separate from task marks",
                        "ice",
                        limit=61,
                    )
                    btn(controls, "Handoff reports", lambda: outcome_page("reports"))
                elif reports is None:
                    txt(body, "Handoff reports need review under This DGX.", "warn")
                btn(controls, "Back to dates", lambda: dates_page(first), "minimal")
                _listen(
                    h,
                    modal,
                    controls,
                    caption,
                    available,
                    valid,
                    original,
                    view,
                    reader=lambda *args: outcomes.reader(*args, report),
                )
            elif detail is None:
                caption.set_text(dates + "    /    " + current)
                if group == "reports":
                    title.set_text("Your handoff reports")
                    rows = [r for r in findings if r.delta.position in reports]
                    offset = min(offset, ((len(rows) - 1) // SIZE) * SIZE)
                    txt(
                        body,
                        "Your last answer for each saved item. Open the report to check whether the plan has changed.",
                        "meta",
                        limit=61,
                    )
                else:
                    title.set_text("Original forecast    /    " + LABEL[group])
                    rows = [r for r in findings if r.delta.forecast == group]
                    txt(body, "Latest status mark in these dates    /    Current status", "kicker", limit=62)
                for r in rows[offset : offset + SIZE]:
                    d = r.delta
                    name = view["items"][d.key]["title"] if d.key else f"Saved item {d.position}"
                    item = box(body, gap=10)
                    left = box(item, v=True, gap=4, grow=True)
                    txt(left, name, "body", limit=40)
                    if group == "reports":
                        txt(left, handoffs.report_label(reports[d.position]), "ice", limit=42)
                    else:
                        txt(
                            left,
                            badge(r) + "    /    " + _STATUS[d.status] + " now",
                            "warn" if r.last in ("tie", "uncertain", "missing") or d.status == "blocked" else "ice",
                            limit=42,
                        )
                        if reports and d.position in reports:
                            txt(left, "Handoff report saved", "meta")
                    if r.partial:
                        txt(left, "Incomplete evidence", "meta")
                    btn(item, "Inspect outcome", lambda i=d.position: outcome_page(group, offset, i)).set_valign(
                        Gtk.Align.CENTER
                    )
                    rule(body)
                btn(controls, "All groups", outcome_page, "minimal")
                page(rows)
            else:
                row = findings[detail - 1]
                d = row.delta
                key = d.key
                item = view["items"].get(key)
                title.set_text(item["title"] if item else f"Saved item {d.position}")
                caption.set_text(dates + "    /    " + current)
                band = box(body)
                txt(band, "AT THE START    /    " + LABEL[d.forecast].upper(), "kicker", True)
                if item and not item["local"] and item.get("source_key") and row.last != "uncertain":

                    def open_runs():
                        if original is not interval or not valid():
                            return
                        from francis_run_view import forecast as run_page

                        def show():
                            run_page(
                                h,
                                view,
                                key,
                                report,
                                original,
                                body,
                                controls,
                                pane,
                                reset,
                                valid,
                                lambda: outcome_page(group, offset, detail, return_to),
                                watch,
                                run_button,
                            )
                            return True

                        if not h.guard(show):
                            caption.set_text("Run evidence unavailable. Refresh to check the source.")

                    run_button = btn(band, "Run evidence", open_runs)
                txt(body, _STATUS[d.before] + " then    →    " + _STATUS[d.status] + " now", "sub")
                if d.projected:
                    txt(body, "Same dates with today’s plan    ·    " + LABEL[d.projected], "meta")
                change = getattr(d, "direct", None) if row.last != "uncertain" else None
                if change:
                    txt(body, change.summary(), "ice" if change.known else "warn", limit=59)
                    if change.edges:

                        def review_links():
                            if original is not interval:
                                return
                            prerequisites(d, lambda: outcome_page(group, offset, detail, return_to))

                        btn(box(body), "Review prerequisites", review_links, "minimal")
                if item and item.get("coverage_state") == "stale":
                    txt(body, "The saved coverage note no longer matches. Confirm the owner again.", "warn", limit=59)
                rule(body)
                txt(body, "LATEST TASK MARK    /    SAVED DATES", "kicker")
                txt(body, outcomes.LABELS[row.last], "ice" if row.stamp and row.last != "tie" else "warn")
                if row.stamp:
                    txt(
                        body,
                        datetime.fromtimestamp(row.stamp).astimezone().strftime("%b %-d, %Y    ·    %-I:%M:%S %p %Z"),
                        "meta",
                    )
                    b, u, c, x = row.counts
                    txt(
                        body,
                        f"Blocked {b}    ·    Cleared {u}    ·    Complete {c}    ·    Cancelled {x}",
                        "meta",
                        limit=60,
                    )
                if row.context:
                    txt(body, "Earlier or ambiguous marks excluded    ·    " + str(row.context), "meta")
                if row.later:
                    txt(body, "There is activity after this 30-day window.", "meta")
                if row.partial:
                    txt(
                        body,
                        "Local plans have no dated board status."
                        if item and item["local"]
                        else "Some dates or prerequisites are missing.",
                        "warn",
                    )
                guidance = outcomes.guidance(row)
                if (
                    change
                    and not row.last
                    and not row.partial
                    and d.status in ("queued", "running")
                    and d.forecast == "waiting"
                ):
                    guidance = change.guidance()
                txt(body, guidance, "body", limit=58)
                btn(controls, "Back", return_to or (lambda: outcome_page(group, offset)), "minimal")
                if handoffs.supported():

                    def open_handoff():
                        if original is not interval or not valid():
                            return

                        def show_report():
                            handoffs.review(
                                h,
                                view,
                                report,
                                original,
                                d,
                                body,
                                controls,
                                pane,
                                reset,
                                valid,
                                lambda: outcome_page(group, offset, detail, return_to),
                                watch,
                            )
                            return True

                        if not h.guard(show_report):
                            caption.set_text("Handoff unavailable. Check the record under This DGX.")

                    btn(controls, "Review handoff", open_handoff)
                box(controls, grow=True)
                if key:
                    if not item["local"] and row.last != "uncertain":
                        _check_outlook(h, body, controls, valid, view, report, original, row)
                    btn(controls, "See dates", lambda: safe_dates(key))
                    btn(controls, "Open in Focus", lambda: focus(key), "strong")
            pane.show_all()

        def dates_page(offset, *, initial=False):
            nonlocal first
            if not initial and not valid():
                return
            first = offset
            reset()
            for k, button in tabs.items():
                css = button.get_style_context()
                (css.add_class if k == 0 else css.remove_class)("strong")
            w = interval
            last = w.until - timedelta(days=1)
            label = "In progress" if date.fromtimestamp(w.captured) < w.until else "Window ended"
            title.set_text(f"{w.start:%b %-d, %Y} – {last:%b %-d, %Y}    /    {label}")
            cohort = w.matches if selected is None else {selected}
            rows = tuple(e for e in w.events if e.key in cohort)
            touched = {e.key for e in rows}
            outcomes = tuple(e for e in rows if not _timing(w, e))
            blocked = {e.key for e in outcomes if e.kind == "blocked"}
            completed = {e.key for e in outcomes if e.kind in ("done", "completed")}
            if selected is not None:
                caption.set_text(view["items"][selected]["title"])
            else:
                caption.set_text(
                    f"Dated evidence for {len(touched)} of {len(report.since)} saved. "
                    f"{len(report.since) - len(w.matches)} unmatched. Outside this set · {len(report.outside)} open."
                )

            def count(keys):
                n = len(cohort & keys)
                return str(n) + (" item" if n == 1 else " items")

            if selected is not None:
                d = by_key[selected]
                txt(
                    body,
                    "Projected then    ·    " + LABEL[d.forecast] + "      /      Now    ·    " + _STATUS[d.status],
                    "ice",
                    limit=58,
                )
            else:
                needed = {k for k in cohort if by_key[k].forecast == "away"} - w.identity_uncertain
                if needed:
                    txt(
                        body,
                        f"Expected to need you    {len(needed)}      /      Later marked complete    {len(needed & completed)} of {len(needed)}",
                        "ice",
                        limit=60,
                    )
            if rows:
                txt(
                    body,
                    "Completion marks after forecast    "
                    + count(completed)
                    + "      /      Blocked    "
                    + count(blocked),
                    "ice",
                    limit=60,
                )
            if cohort & w.identity_uncertain:
                txt(
                    body,
                    "Excluded activity for "
                    + count(w.identity_uncertain)
                    + ". Creation dates are missing or conflict with the forecast.",
                    "warn",
                    limit=60,
                )
            gaps = w.partial_keys - w.identity_uncertain
            if cohort & gaps:
                txt(
                    body,
                    "Incomplete history for " + count(gaps) + ". Local plans have no dated status history.",
                    "meta",
                    limit=62,
                )
            if cohort & w.later_keys:
                txt(body, "Later activity excluded for " + count(w.later_keys) + ".", "meta")
            captured = getattr(w, "captured_at", None)
            if captured is not None:
                when = datetime.fromtimestamp(captured).astimezone().strftime("%b %-d at %-I:%M:%S %p %Z")
                txt(body, "Forecast as of " + when + ". Only later entries count.", "meta", limit=62)
            elif any(date.fromtimestamp(e.stamp) == w.start for e in rows):
                txt(
                    body,
                    "This forecast has a date only. First-day entries may predate the save time. Counts begin on day two.",
                    "meta",
                    limit=62,
                )
            if not rows:
                txt(body, "No verified milestones on these dates", "sub", limit=54)
                txt(
                    body,
                    "A missing date can’t tell us whether work took place. Current status alone can’t establish when it changed.",
                    "body",
                    limit=60,
                )
            for r in rows[offset : offset + SIZE]:
                add_row(r)
            txt(
                body,
                "Dates follow the DGX calendar. Only selected milestones and retained decisions are shown. "
                "Matching uses workspace IDs. Reused IDs can be ambiguous. A completion mark cannot confirm delivery, "
                "who covered the work or whether you were away.",
                "meta",
                limit=62,
            )
            btn(
                controls,
                "All items" if selected else "Forecast",
                lambda: open_dates() if selected else list_page(0),
                "minimal",
            )
            if hasattr(type(w), "outcomes") and _complete_history_available(view):
                if selected is None:
                    btn(controls, "Outcomes", outcome_page, "strong")
                else:
                    btn(controls, "Open in Focus", lambda k=selected: focus(k), "strong")
            txt(
                controls,
                f"{offset + 1}–{min(len(rows), offset + SIZE)} of {len(rows)}" if rows else "No entries",
                "meta",
                True,
            )
            if offset:
                btn(controls, "Previous", lambda: dates_page(offset - SIZE))
            if offset + SIZE < len(rows):
                btn(controls, "Next", lambda: dates_page(offset + SIZE))
            pane.show_all()

        def full_page(offset=0, key=None, *, initial=False):
            nonlocal full, interval, selected, first
            if not valid():
                return
            import francis_retrospective as retro

            if initial:
                candidate = h.guard(lambda: retro.build(h.model, view, report))
                if candidate is None:
                    list_page(period)
                    if not retired:
                        caption.set_text("I couldn’t verify the full dates. Refresh or check the board.")
                    return
                full = candidate
                interval = selected = None
            w = full
            if w is None:
                return
            reset()
            for k, button in tabs.items():
                css = button.get_style_context()
                (css.add_class if k == "full" else css.remove_class)("strong")
            grouped = {k: [] for k in w.blocked_now}
            for e in w.events:
                grouped.setdefault(e.key, []).append(e)
            if key is None:
                first = offset
                rows = sorted(
                    grouped,
                    key=lambda k: (
                        k not in w.blocked_now,
                        k not in w.repeated,
                        -grouped[k][0].stamp if grouped[k] else 0,
                        k,
                    ),
                )
                title.set_text(
                    f"{len(w.created)} new    ·    {len(w.completed)} with completion marks    ·    {len(w.blocked_now)} blocked now"
                )
                last = w.until - timedelta(days=1)
                caption.set_text(f"{w.start:%b %-d, %Y} – {last:%b %-d, %Y}    /    30 complete local days")
                n = len(w.blocked)
                if n:
                    story = f"{n} {'item had a block' if n == 1 else 'items had blocks'} during these dates."
                    if w.repeated:
                        story += f" Repeated blocks appeared on {len(w.repeated)}."
                    if w.recovered:
                        story += f" I found a later unblock or completion on {len(w.recovered)}."
                    txt(body, story, "body", limit=60)
                elif w.events:
                    txt(body, "No dated blocks in this period. Current status is shown separately.", "body", limit=60)
                if w.partial_keys:
                    txt(
                        body,
                        f"{len(w.partial_keys)} items have gaps. Unverified identities omitted from dated counts · {len(w.identity_uncertain)}.",
                        "warn",
                        limit=60,
                    )
                if w.local_keys:
                    txt(
                        body,
                        "Local plans have no board history. Only retained decisions can supply their dates.",
                        "meta",
                        limit=60,
                    )
                if not w.events:
                    txt(
                        body,
                        "No verified milestones on these dates. Missing evidence can’t rule out activity.",
                        "ice",
                        limit=60,
                    )
                for k in rows[offset : offset + SIZE]:
                    line = box(body, gap=10)
                    left = box(line, v=True, gap=4, grow=True)
                    group = grouped[k]
                    tags = [_STATUS[view["items"][k]["status"]] + " now"]
                    if k in w.repeated:
                        tags.append("Repeated blocks")
                    if k in w.partial_keys:
                        tags.append("Gaps")
                    if group:
                        tags.append(f"{len(group)} dated {'entry' if len(group) == 1 else 'entries'}")
                    else:
                        tags.append("No dates in this period")
                    txt(left, "    ·    ".join(tags), "meta", limit=46)
                    txt(left, view["items"][k]["title"], "body", limit=45)
                    btn(line, "Inspect", lambda k=k: full_page(0, k), "minimal").set_valign(Gtk.Align.CENTER)
                    rule(body)
                txt(
                    body,
                    "Excludes archived and removed work. Includes selected milestones, "
                    "the latest run and comment dates, and retained decisions. Marks don’t verify delivery, coverage or absence.",
                    "meta",
                    limit=60,
                )
                _listen(h, modal, controls, caption, available, valid, w, view)
            else:
                rows = grouped[key]
                item = view["items"][key]
                title.set_text(item["title"])
                caption.set_text(
                    "Current status    ·    "
                    + _STATUS[item["status"]]
                    + "      /      "
                    + ("Local plan" if item["local"] else "Hermes board")
                )
                if key in w.partial_keys:
                    txt(body, "Some dates, links or identity details could not be verified.", "warn", limit=60)
                if key in w.later_keys:
                    txt(body, "Today’s activity falls outside these dates.", "meta")
                if key in w.repeated:
                    txt(body, "Blocks were recorded at more than one time.", "ice")
                if key in w.recovered:
                    txt(
                        body,
                        "An unblock or completion followed a block in this period. Current status is shown above.",
                        "body",
                        limit=60,
                    )
                if not rows:
                    txt(
                        body,
                        "No verified milestones in these 30 days. Current status alone can’t date a change.",
                        "body",
                        limit=58,
                    )
                for e in rows[offset : offset + SIZE]:
                    txt(
                        body,
                        datetime.fromtimestamp(e.stamp).astimezone().strftime("%b %-d, %Y    /    %-I:%M:%S %p %Z"),
                        "kicker",
                    )
                    txt(body, e.label, "sub")
                    txt(body, e.detail, "meta", limit=60)
                    if e.kind == "decision":
                        btn(
                            box(body),
                            "Open decision",
                            lambda e=e: go(lambda: h.open_decision(w.decision(h.model, view, e))),
                        )
                    rule(body)
                txt(
                    body,
                    "Events in the same second have no known order. Completion marks don’t verify delivery.",
                    "meta",
                    limit=60,
                )
                btn(controls, "Back", lambda: full_page(first), "minimal")
            txt(
                controls,
                f"{offset + 1}–{min(len(rows), offset + SIZE)} of {len(rows)}" if rows else "No entries",
                "meta",
                True,
            )
            if offset:
                btn(controls, "Previous", lambda: full_page(offset - SIZE, key))
            if offset + SIZE < len(rows):
                btn(controls, "Next", lambda: full_page(offset + SIZE, key))
            if key is not None:
                btn(controls, "Open in Focus", lambda: focus(key), "strong")
            pane.show_all()

        def list_page(days, offset=0):
            nonlocal period, first, interval, selected, full
            if not valid():
                return
            interval = selected = full = None
            period, first = days, offset
            reset()
            for key, button in tabs.items():
                style = button.get_style_context()
                (style.add_class if key == days else style.remove_class)("strong")
            if days:
                rows = report.recent(days)
                touched = {r.key for r in rows}
                blocked = sum(view["items"][k]["status"] == "blocked" for k in touched)
                done = len({r.key for r in rows if r.kind == "done"})
                title.set_text(
                    f"{len(touched)} items with activity    ·    {done} marked done    ·    {blocked} listed blocked"
                    if rows
                    else "No dated milestones in this period"
                )
                note = "Selected milestones and saved choices only. Earlier activity can be missing."
                if report.undated:
                    note += f" Local plans without activity dates · {report.undated}."
                if report.limited:
                    note += f" Records with gaps · {report.limited}."
                caption.set_text(note)
                if not rows:
                    txt(
                        body,
                        "There’s no dated evidence here to tell me what changed. A due date alone doesn’t confirm activity.",
                        "body",
                        limit=58,
                    )
                    txt(body, f"{len(view['open'])} open in the current workspace.", "meta")
                    btn(box(body), "View current work", lambda: go(lambda: h.visit("focus")))
            else:
                rows = forecast()
                if report.baseline == "current" and dated_available:
                    btn(controls, "Review these dates", open_dates, "strong")
                btn(controls, "Living Future", lambda: go(outlook), "minimal")
            for row in rows[first : first + SIZE]:
                add_row(row)
            if rows:
                txt(controls, f"{first + 1}–{min(len(rows), first + SIZE)} of {len(rows)}", "meta", True)
                if first:
                    btn(controls, "Previous", lambda: list_page(period, first - SIZE))
                if first + SIZE < len(rows):
                    btn(controls, "Next", lambda: list_page(period, first + SIZE))
            pane.show_all()

        import francis_catch as spoken
        from francis_highlights import rank, priority, choices, resolve, PAGE

        changes = rank(report)

        def paging(panel, rows, at, visit):
            txt(panel, f"{at + 1}–{min(len(rows), at + PAGE)} of {len(rows)}", "meta", True)
            if at:
                btn(panel, "Previous", lambda: visit(at - PAGE))
            if at + PAGE < len(rows):
                btn(panel, "Next", lambda: visit(at + PAGE))

        def saved_choices(records, index, open_choice):
            for choice in records[index : index + PAGE]:
                row = box(body, gap=8)
                words = box(row, v=True, gap=3, grow=True)
                txt(words, choice.label(), "body", limit=47)
                if choice.update():
                    txt(words, choice.update(), "meta", limit=46)
                btn(row, "Open decision", lambda c=choice: open_choice(c)).set_valign(Gtk.Align.CENTER)

        def prerequisites(delta, back):
            import francis_highlights as history
            import francis_link_review as links

            if not valid():
                return
            args = (body, controls, view, delta.direct, focus, reset, valid, back)
            # Preserve the earlier link list during a rolling program upgrade.
            if not (getattr(links, "SUPPORTS_DECISIONS", False) and hasattr(history, "resolve_parent")):
                links.inline(*args)
                return
            by_parent = h.guard(lambda: history.parent_choices(h.model, view, report, delta))

            def review(edge, role, previous, index=0):
                if not valid():
                    return
                reset()
                records = by_parent[edge.key]
                txt(body, "Prerequisite decisions", "sub")
                txt(body, view["items"][edge.key]["title"], "body", limit=56)
                txt(
                    body,
                    "Link    ·    " + role + "    /    Choices may fall outside the saved dates.",
                    "meta",
                    limit=63,
                )
                txt(
                    body,
                    "These choices concern the prerequisite. Their dates alone cannot explain the link.",
                    "meta",
                    limit=62,
                )
                rule(body)

                def open_choice(choice):
                    go(lambda: h.open_decision(history.resolve_parent(h.model, view, report, delta, edge, choice)))

                saved_choices(records, index, open_choice)
                btn(controls, "Back", previous, "minimal")
                paging(controls, records, index, lambda i: review(edge, role, previous, i))
                pane.show_all()

            links.inline(*args, histories=by_parent, inspect=review)

        def changes_page(offset=0, delta=None, index=0):
            nonlocal interval, selected, full
            if not valid():
                return
            interval = selected = full = None
            reset()
            for k, button in tabs.items():
                style = button.get_style_context()
                (style.add_class if k == "changes" else style.remove_class)("strong")
            if delta is None:
                title.set_text("Changes since your forecast")
                total = len(changes)
                caption.set_text(
                    f"{total} "
                    + ("task" if total == 1 else "tasks")
                    + f" with prerequisite changes    /    {report.start:%b %-d, %Y} to today"
                )
                for d in changes[offset : offset + PAGE]:
                    item = box(body, gap=10)
                    left = box(item, v=True, gap=3, grow=True)
                    order, tag = priority(d)
                    txt(left, tag, "warn" if order <= 2 else "ice", limit=42)
                    txt(left, view["items"][d.key]["title"], "body", limit=41)
                    txt(left, d.direct.summary().split("    ·    ", 1)[-1], "meta", limit=45)
                    btn(item, "Review change", lambda row=d: changes_page(offset, row)).set_valign(Gtk.Align.CENTER)
                    rule(body)
                txt(body, "Two readings show what differs. The timing and cause are unknown.", "meta", limit=64)
                if hasattr(spoken, "changes_reader"):
                    _listen(
                        h,
                        modal,
                        controls,
                        caption,
                        available,
                        valid,
                        report,
                        view,
                        reader=lambda *args: spoken.changes_reader(*args, changes),
                        kind="changes",
                    )
                paging(controls, changes, offset, changes_page)
            else:
                key = delta.key
                title.set_text(view["items"][key]["title"])
                caption.set_text(
                    "At forecast    ·    " + _STATUS[delta.before] + "      /      Now    ·    " + _STATUS[delta.status]
                )

                def back():
                    changes_page(offset, delta, index)

                def links():
                    prerequisites(delta, back)

                def outcome():
                    nonlocal interval
                    if not valid():
                        return
                    interval = h.guard(lambda: recap.window(h.model, view, report))
                    if interval is None:
                        if valid():
                            caption.set_text("Refresh to verify the dated evidence.")
                        return
                    outcome_page(group=delta.forecast, detail=delta.position, return_to=back)

                txt(body, delta.direct.summary(), "ice", limit=60)
                txt(
                    body,
                    delta.direct.guidance()
                    if delta.status != "done"
                    else "This task is marked done. Review its dated evidence separately.",
                    "body",
                    limit=60,
                )
                options = box(body)
                btn(options, "Review prerequisites", links)
                btn(options, "Review outcome", outcome)
                rule(body)
                records = h.guard(lambda: choices(h.model, view, report, delta))

                def open_choice(choice):
                    if valid():
                        go(lambda: h.open_decision(resolve(h.model, view, report, delta, choice)))

                if records:
                    txt(body, "SAVED CHOICES FOR THIS TASK    /    CURRENT WORDING IN MEMORY", "kicker", limit=66)
                    saved_choices(records, index, open_choice)
                    if len(records) > PAGE:
                        paging(box(body), records, index, lambda i: changes_page(offset, delta, i))
                else:
                    txt(
                        body,
                        "No verified saved choices for this task."
                        if records == ()
                        else "Refresh to verify the saved choices.",
                        "meta",
                    )
                btn(controls, "Back", lambda: changes_page(offset), "minimal")
                box(controls, grow=True)
                btn(controls, "Open in Focus", lambda: focus(key), "strong")
            pane.show_all()

        def welcome(opening=None):
            nonlocal interval, selected, full
            import time
            from francis_catch import draw

            if not valid():
                return
            if opening is None:
                opening = h.guard(briefing)
                if opening is None:
                    if valid():
                        caption.set_text("Refresh this workspace to check current priorities.")
                    return
            interval = selected = full = None
            reset()
            watch(lambda: time.time() < opening.until)
            if not valid():
                return
            for k, button in tabs.items():
                style = button.get_style_context()
                (style.add_class if k == "start" else style.remove_class)("strong")
            title.set_text("Here’s where things stand")
            r = opening
            caption.set_text(
                f"{r.open_count} open    ·    {r.blocked} blocked    ·    {r.requested} requesting input"
                f"    ·    {r.due} due    ·    {r.verify} to check"
            )
            if hasattr(spoken, "reader"):
                _listen(
                    h,
                    modal,
                    controls,
                    caption,
                    available,
                    valid,
                    report,
                    view,
                    reader=lambda *args: spoken.reader(*args, r),
                    kind="briefing",
                )
            if r.blocked and hasattr(recap, "group_needs"):
                btn(controls, "Review blockers", lambda: go(lambda: attention(h, initial="blocked")))
            draw(
                body,
                controls,
                view,
                report,
                r,
                focus,
                lambda e: inspect(e.key, e, return_to=welcome),
                lambda: go(lambda: attention(h)),
                changes_page if changes else lambda: list_page(0),
            )
            pane.show_all()

        tabs["start"] = btn(periods, "Start here", welcome)
        if changes:
            tabs["changes"] = btn(periods, "Changes", changes_page)
        for key, label in PERIODS:
            if key == 0 and dated_available and _complete_history_available(view):
                tabs["full"] = btn(periods, "30 full days", lambda: full_page(initial=True))
            tabs[key] = btn(periods, label, lambda k=key: list_page(k))
        if forecast_token is not None:
            open_dates()
        elif start_here:
            welcome(initial)
        elif changes:
            changes_page()
        else:
            list_page(period)

        def monitor():
            nonlocal timer
            if valid():
                return True
            timer = 0
            return False

        if not retired:
            timer = GLib.timeout_add_seconds(2, monitor)
        modal.connect("destroy", lambda *_: GLib.source_remove(timer) if timer else None)

    h.form("Catch up", None, fill)


def _ready(h, view):
    return (
        not h.closed
        and not h.dialog
        and not STOP.exists()
        and h.view is view
        and h.scope == view["scope"]
        and (not h.center or h.center.active() and not h.center.engine.error)
    )


def _open_review(h, view, path, *, source=False):
    """Open just the requested task. The Focus render owns all navigation state."""
    if not _ready(h, view):
        raise ValueError(recap.STALE)
    path.validate(h.model, view)
    h.focus_record(view, path.key)
    current = h.view
    if not current or current is view or not _ready(h, current) or h.selected != path.key or h.tab != "focus":
        raise ValueError(recap.STALE)
    index, count = path.validate(h.model, current)
    if not _ready(h, current):
        raise ValueError(recap.STALE)
    _review_bar(h, current, path, index, count)
    if source:
        item = current["items"][path.key]
        if path.lane != "blocked" or item["local"] or item["status"] != "blocked":
            raise ValueError(recap.STALE)
        h.evidence()


def _review_bar(h, view, path, index, count):
    # Home.clear destroys this row on a fresh reading, new selection or tab.
    bar = box(h.body, gap=7)
    h.body.reorder_child(bar, 0)
    blocked = path.lane == "blocked"
    # A question can briefly visit Shadow before returning to this exact page.
    # Only a currently attached Focus bar can supply its original review.
    bar._review_path = path
    timer = 0

    def retire():
        nonlocal timer
        if timer:
            GLib.source_remove(timer)
        timer = 0
        bar._review_path = None
        if bar.get_parent() is h.body:
            for child in bar.get_children():
                child.destroy()
            txt(bar, "Review changed or expired. Refresh and open Needs you again.", "warn", limit=60).show()
        return False

    def expire():
        nonlocal timer
        if path.current():
            return True
        timer = 0
        return retire()

    def navigate(direction):
        if not timer or h.dialog or bar.get_parent() is not h.body:
            return
        if not _ready(h, view) or h.tab != "focus" or h.selected != path.key:
            return retire()
        try:
            if direction:
                _open_review(h, view, path.step(view, direction))
            else:
                attention(h, initial=path.lane, resume=path)
        except (ValueError, KeyError, RuntimeError, OSError):
            retire()

    btn(bar, "Back to blockers" if blocked else "Back to list", lambda: navigate(0))
    label = "Blocker" if blocked else "Item"
    txt(bar, f"{label} {index + 1} of {count}", "ice", True, limit=22)
    prev = btn(bar, "Previous " + label.lower(), lambda: navigate(-1))
    nxt = btn(bar, "Next " + label.lower(), lambda: navigate(1), "strong" if index + 1 < count else "")
    prev.set_sensitive(index > 0)
    nxt.set_sensitive(index + 1 < count)
    timer = GLib.timeout_add_seconds(1, expire)

    def clear(*_):
        nonlocal timer
        if timer:
            GLib.source_remove(timer)
        timer = 0

    bar.connect("destroy", clear)
    bar.show_all()


def _restore_row(scroll, body, marker, line):
    # Wait for final wrapped text sizes. Never grab focus or activate a button.
    # A page change destroys the marker and cancels the pending callback.
    def place(*_):
        if marker.get_parent() is body and line.get_parent() is body:
            adj = scroll.get_vadjustment()
            adj.set_value(
                max(
                    marker.get_allocation().y,
                    line.get_allocation().y + line.get_allocated_height() - adj.get_page_size(),
                )
            )
        return False

    def allocated(*_):
        body.disconnect(signal)
        GLib.idle_add(place)

    signal = body.connect("size-allocate", allocated)


def attention(h, *, initial=None, resume=None):
    """A private, current queue. No clicks, external actions or task writes."""
    view = h.view
    if h.closed or h.dialog or not view or STOP.exists():
        return
    offset = 0
    if resume is None:
        report = recap.build(h.model, view)
        needs = recap.needs(h.model, view, report)
    else:
        if initial != resume.lane or not _ready(h, view):
            raise ValueError(recap.STALE)
        index, _ = resume.validate(h.model, view)
        report, needs = resume.report, resume.rows
        offset = index // 4 * 4
    holds = getattr(h.center, "holds", None)
    hidden = {}
    if holds and holds.items:
        from francis_awareness import _candidates

        for n in _candidates(dict(view, read_at=report.captured)):
            ticket = holds.match(n)
            if ticket:
                hidden[n.key, n.lane] = n, ticket
    labels = {"you": "For you", "verify": "Check first", "watch": "Watching"}
    if hasattr(recap, "group_needs"):
        lanes = recap.group_needs(view, needs)
        labels["blocked"] = "Blocked"
    else:
        # A running Home may still have the previous recap module in memory.
        lanes = {
            "you": tuple(r for r in needs if r.lane in ("input", "due")),
            "verify": tuple(r for r in needs if r.lane == "verify"),
            "watch": tuple(r for r in needs if r.lane == "watch"),
        }
    if initial is not None and initial not in labels:
        raise ValueError(recap.STALE)
    first = initial or next((k for k in ("you", "verify", "watch") if lanes[k]), "you")

    def fill(p, _):
        import time

        modal = h.dialog
        modal.set_default_size(670, -1)
        pane = box(p, v=True, gap=12, grow=True)
        txt(pane, view["name"] + "    /    " + stamp(report.captured), "kicker", limit=60)
        txt(
            pane,
            f"{len(lanes['you'])} for you    ·    {len(lanes['verify'])} to check    ·    {len(lanes['watch'])} to watch",
            "sub",
            limit=60,
        )
        tabs = box(pane, gap=8)
        buttons = {}
        scroll = pack(pane, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(344)
        body = box(v=True, gap=11)
        body.set_margin_end(14)
        scroll.add(body)
        txt(
            pane,
            "Open work in this workspace only. A decision records your choice. It does not issue an approval or send a reply.",
            "meta",
            limit=66,
        )
        timer = 0
        retired = False

        def valid():
            nonlocal retired
            if retired or h.dialog is not modal:
                return False
            if (
                not h.closed
                and not STOP.exists()
                and h.view is view
                and h.scope == view["scope"]
                and (not h.center or h.center.active() and not h.center.engine.error)
                and all(r.until > time.time() for r in needs)
                and h.guard(lambda: report.validate(h.model, view))
            ):
                return True
            retired = True
            if pane.get_mapped():
                pane.set_size_request(pane.get_allocated_width(), pane.get_allocated_height())
            for child in pane.get_children():
                child.destroy()
            txt(pane, recap.STALE.replace("Catch up", "Needs you"), "warn", limit=56).show()
            return False

        def go(callback):
            if valid():
                modal.destroy()
                h.guard(callback)

        def ask(row):
            event = next(
                (
                    e
                    for e in report.events
                    if e.key == row.key and e.stamp == row.stamp and e.kind in ("blocked", "run_end")
                ),
                None,
            )
            if view["items"][row.key]["status"] == "blocked" and hasattr(recap, "question_event"):
                try:
                    event = recap.question_event(h.model, view, row.key, report=report)
                except ValueError:
                    modal.destroy()
                    h.footer.set_text("The source changed. Refresh and open Needs you again.")
                    return
            elif row.lane != "input" or row.key in report.partial_keys:
                event = None
            if event:
                from francis_counsel_view import open_note

                go(
                    lambda: open_note(
                        h, view, row.key, None, event=event, automatic=view["items"][row.key]["status"] == "blocked"
                    )
                )
            else:
                go(lambda: h.ask_guidance(view, row.key, None))

        def inspect(lane, key, source=False):
            if hasattr(recap, "Review"):
                return _open_review(h, view, recap.Review(report, needs, lane, key), source=source)
            if not source:
                return h.focus_record(view, key)
            # Older Home sessions can load this panel before their next launch.
            # Reuse the exact Focus handoff. Never read the previous selection
            # if a failed refresh leaves it in place. Local items have no board.
            h.focus_record(view, key)
            current = h.view
            if (
                h.closed
                or h.dialog
                or current is view
                or not current
                or h.scope != view["scope"]
                or h.selected != key
                or h.tab != "focus"
                or current["scope"] != view["scope"]
                or current["key"] != view["key"]
                or current["items"][key]["local"]
                or current["items"][key]["status"] != "blocked"
                or STOP.exists()
                or (h.center and (not h.center.active() or h.center.engine.error))
            ):
                raise ValueError(recap.STALE)
            report.validate(h.model, current)
            h.evidence()

        timed_rows = {}

        def page(lane, offset=0):
            if not valid():
                return
            timed_rows.clear()
            for child in body.get_children():
                child.destroy()
            for key, button in buttons.items():
                style = button.get_style_context()
                (style.add_class if key == lane else style.remove_class)("strong")
            group = lanes[lane]
            if lane == "blocked" and group:
                last = min(len(group), offset + 4)
                txt(body, f"Blocked tasks   ·   {offset + 1}–{last} of {len(group)}", "ice", limit=60)
            if not group:
                txt(
                    body,
                    {
                        "you": "No fresh requests for input or due items marked as yours.",
                        "verify": "Nothing awaiting a source check.",
                        "watch": "No other open work in this reading.",
                        "blocked": "No blocked tasks in this workspace.",
                    }[lane],
                    "body",
                    limit=62,
                )
                if lane == "you" and lanes["verify"]:
                    txt(
                        body,
                        "Check first contains older or uncertain issues. I won’t assume they still need you.",
                        "meta",
                        limit=62,
                    )
            for row in group[offset : offset + 4]:
                item = view["items"][row.key]
                marker = None
                if resume and lane == resume.lane and row.key == resume.key:
                    marker = txt(body, "Last viewed", "ice")
                txt(body, item["title"], "sub", limit=58)
                if lane == "blocked":
                    label = labels["you" if row.lane in ("input", "due") else row.lane]
                    txt(body, label + "   ·   " + row.reason, "body", limit=60)
                else:
                    txt(body, row.reason, "body", limit=60)
                when = (
                    "Block recorded " + stamp(row.stamp)
                    if row.stamp
                    else "Due " + item["due"]
                    if item["due"]
                    else "No confirmed deadline"
                )
                txt(
                    body,
                    when + f"    ·    {row.dependent} downstream    ·    {row.first} waiting on this alone",
                    "meta",
                    limit=65,
                )
                timed = hidden.get((row.key, row.lane))
                if timed and holds.match(timed[0]) is timed[1]:
                    n, ticket = timed
                    band = box(body, gap=6)
                    until = datetime.fromtimestamp(ticket.end).strftime("%-I:%M %p")
                    note = txt(band, "Hidden in Reply until " + until, "meta", True)
                    restore = btn(
                        band,
                        "Show in Reply",
                        lambda n=n, t=ticket: go(lambda: h.center.restore_shortcut(h, n, t)),
                        "minimal",
                    )
                    timed_rows[row.key, row.lane] = note, restore
                line = box(body, gap=6)
                k = row.key
                btn(line, "Open in Focus", lambda k=k: go(lambda: inspect(lane, k)), "strong")
                if marker is not None:
                    _restore_row(scroll, body, marker, line)
                if lane == "blocked" and not item["local"]:
                    btn(line, "Evidence", lambda k=k: go(lambda: inspect(lane, k, True)))
                decision = next(
                    (
                        e
                        for e in report.events
                        if e.key == k and e.kind == "decision" and e.reference == getattr(row, "decision_ref", None)
                    ),
                    None,
                )
                if decision is not None:
                    btn(
                        line,
                        "Open decision",
                        lambda e=decision: go(lambda: h.open_decision(report.decision(h.model, view, e))),
                    )
                else:
                    btn(line, "Review decision", lambda k=k: go(lambda: h.pick(k, "shadow")))
                btn(line, "Ask Francis", lambda row=row: ask(row), "minimal")
                rule(body)
            if len(group) > 4:
                controls = box(body)
                if offset:
                    btn(controls, "Previous", lambda: page(lane, offset - 4))
                if offset + 4 < len(group):
                    btn(controls, "Next", lambda: page(lane, offset + 4))
            scroll.get_vadjustment().set_value(0)
            body.show_all()

        for key, label in labels.items():
            buttons[key] = btn(tabs, label, lambda k=key: page(k))
            if key == "blocked":
                buttons[key].set_tooltip_text("Filter all three groups to tasks marked blocked.")
        page(first, offset)

        def monitor():
            nonlocal timer
            for k, (n, ticket) in tuple(hidden.items()):
                if holds.match(n) is not ticket:
                    del hidden[k]
                    if h.dialog is modal and k in timed_rows:
                        # Expiry must not navigate, change tabs or steal focus.
                        note, restore = timed_rows.pop(k)
                        note.set_text("Timed hide ended")
                        restore.hide()
            if valid():
                return True
            timer = 0
            return False

        if not retired:
            timer = GLib.timeout_add_seconds(2, monitor)
        modal.connect("destroy", lambda *_: GLib.source_remove(timer) if timer else None)

    h.form("Needs you", None, fill)
