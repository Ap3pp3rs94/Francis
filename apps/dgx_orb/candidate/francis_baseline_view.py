"""An explicitly saved forecast and a dated re-reading of just that workspace."""

from datetime import date, datetime, timedelta

import francis_baseline as baseline
import francis_baseline_store as storage
from francis_workspace import CHANGED, require

_STATUS = {
    "unknown": "Unverified",
    "blocked": "Blocked",
    "running": "In progress",
    "queued": "Planned",
    "done": "Marked done",
    "missing": "No current match",
}
_WINDOW = {"within": "During the 30 days", "overdue": "Before day 1", "later": "After day 30", "unknown": "Undated"}
_WHO = {"": "Owner unconfirmed", "self": "You", "delegate": "Delegate listed"}
_ISSUE = "Forecast storage needs review. Nothing has been replaced."


def _eligible(home, view, day):
    return (
        home.view is view
        and view["scope"] == home.scope
        and home.tab == "outlook"
        and not home.assume
        and not home.covering
        and home.days == 30
        and home.away is True
        and view["state"] == "current"
        and view["open"]
        and datetime.fromtimestamp(view["read_at"]).date() == day
        and date.today() == day
    )


def _checked_comparison(view, data, day, *, saving=False):
    # The controller may predate a file update. Never mix comparison versions.
    check = getattr(baseline, "checked_comparison", None)
    require(callable(check), "Reopen Francis to load this forecast update.")
    return check(view, data, day, saving=saving)


def _offer(home, day):
    from francis_home_view import Gtk, pack, txt

    view = home.view
    remember = None
    require(_eligible(home, view, day), CHANGED)
    count = len(view["open"])
    end = day + timedelta(days=30)

    def fill(p, field):
        nonlocal remember
        txt(p, view["name"] + f"    ·    {count} open    ·    {day:%b %-d, %Y}", "kicker", limit=48)
        txt(
            p,
            f"Compare on {end:%b %-d, %Y}, or check sooner. Francis reads the workspace again "
            "when you return. No background tracking or reminder.",
            "body",
            limit=49,
        )
        txt(
            p,
            "Save the date and time, workspace ID, forecasts, status, owner and timing categories, "
            "and hashed references for matching. Titles and notes stay out of this copy.",
            "body",
            limit=49,
        )
        if getattr(baseline, "SUPPORTS_LINKS", False) and getattr(storage, "SUPPORTS_LINKS", False):
            remember = pack(p, Gtk.CheckButton.new_with_label("Remember direct prerequisites"))
            remember.set_active(False)
            css = Gtk.CssProvider()
            css.load_from_data(
                b"checkbutton check:checked {background-image:none;background-color:#c6e1ea;color:#11212d;border-color:#c6e1ea;}"
            )
            remember.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            txt(
                p,
                "Also save hashed links and their current statuses so you can compare them on return. "
                "Forgetting this forecast removes them too.",
                "meta",
                limit=49,
            )
        txt(p, "One forecast stays here until you forget it. No plans or assignments change.", "meta", limit=49)

    def save(_):
        require(_eligible(home, view, day), CHANGED)
        latest = home.model.fresh(view)
        require(
            getattr(baseline, "SUPPORTS_CAPTURE", False) and getattr(storage, "SUPPORTS_CAPTURE", False),
            "Reopen Francis before saving a timed forecast.",
        )
        options = {}
        if remember is not None and remember.get_active():
            from francis_recap import _fresh

            latest = _fresh(home.model, view)
            options["remember_links"] = True
        data = baseline.build(latest, day, captured_at=int(latest["read_at"]), **options)
        _checked_comparison(latest, data, day, saving=True)
        require(len(data["rows"]) == count and date.today() == day, CHANGED)
        storage.create(home.model, view["scope"], view["name"], data, expected=latest)
        home.comparing = True

    home.form("Save this 30-day forecast?", "Save on this DGX", fill, save)


def _forget(home, name, record):
    from francis_home_view import txt

    scope = home.scope
    from francis_handoff_view import check_before_forget

    if not check_before_forget(home, name):
        return
    data, digest = record

    def fill(p, field):
        txt(p, name, "sub", limit=45)
        message = (
            "Delete the comparison saved on " + data["start"] + "?"
            if data
            else "Remove the unreadable forecast for this workspace?"
        )
        if data and data["version"] == 3:
            message += " This also deletes the saved direct links."
        txt(p, message + " Your plans, coverage, decisions and source records stay intact.", "body", limit=48)

    def remove(_):
        require(scope == home.scope, CHANGED)
        storage.forget(home.model, scope, name, digest)
        home.comparing = False

    home.form("Forget this forecast?", "Forget forecast", fill, remove, danger=True, desktop=True)


def _summary(record):
    data = record[0]
    if not data:
        return "Unreadable forecast"
    day = date.fromisoformat(data["start"])
    return f"Saved {day:%b %-d, %Y}    ·    {len(data['rows'])} open at the start"


def manage(home):
    """Even a broken board or separate decision store must allow deletion."""
    from francis_home_view import txt, box, btn
    from francis_handoff_view import manage as manage_reports

    try:
        name = home.model.scopes()[home.scope]
        reports = manage_reports(home, name)
        record = storage.read(home.model, home.scope, name)
    except (KeyError, ValueError, OSError):
        txt(home.body, _ISSUE, "warn")
        return True
    if not record:
        return reports
    p = home.card()
    txt(p, "30-day forecast    /    " + name, "sub")
    band = box(p)
    txt(band, _summary(record), "body", True, 43)
    btn(band, "Forget forecast", lambda: _forget(home, name, record), "minimal")
    if record[0] and record[0]["version"] == 3:
        txt(p, "Includes hashed direct prerequisites and their recorded statuses.", "meta")
    txt(p, "Stored only on this DGX. Living Future compares these open items when you return.", "meta")
    return True


def _open_plan(panel, before, now):
    """Keep the two readings aligned even when labels wrap."""
    from francis_home_view import Gtk, LABEL, pack, txt

    plan = now["plan"]
    forecast = dict(LABEL, later="After day 30")
    grid = pack(panel, Gtk.Grid(column_spacing=18, row_spacing=5))

    def cell(row, column, value, style):
        label = txt(None, value, style, limit=24)
        label.set_hexpand(column != 0)
        grid.attach(label, column, row, 1, 1)

    cell(0, 1, "AT THE START", "kicker")
    cell(0, 2, "LATEST READING", "kicker")
    for i, (name, key, labels) in enumerate(
        (
            ("Recorded status", "status", _STATUS),
            ("Coverage plan", "owner", _WHO),
            ("Due date", "period", _WINDOW),
            ("Projection", "forecast", forecast),
        ),
        1,
    ):
        old = before[key]
        new = now[key] if key == "status" else plan[key]
        cell(i, 0, name, "meta")
        cell(i, 1, labels[old], "body")
        cell(
            i,
            2,
            labels[new],
            "warn" if new in ("blocked", "unknown") and key != "period" else "ice" if new != old else "body",
        )
    if plan["stale"]:
        txt(panel, "The coverage note no longer matches. Its owner and due date are excluded.", "warn")
    elif (
        "direct" not in now
        and now["changed"]
        and before["status"] == now["status"]
        and all(before[k] == plan[k] for k in ("owner", "period", "forecast"))
    ):
        txt(panel, "The record, coverage or a prerequisite changed. These categories stayed the same.", "meta")


def _line(home, before, now, index, token=None):
    from francis_home_view import txt, box, btn, LABEL

    key = now and now["key"]
    p = home.card()
    line = box(p)
    title = home.view["items"][key]["title"] if key else f"Saved item {index}"
    txt(line, title, "sub", True, 41)
    if key:
        view = home.view

        def focus():
            def open_item():
                require(home.scope == view["scope"] and home.view is view, CHANGED)
                home.model.fresh(view)
                home.all_tasks = now["status"] == "done"
                home.pick(key)

            home.guard(open_item)

        btn(line, "Open in Focus", focus, "minimal")
    if now and "direct" in now:
        from francis_link_review import offer

        offer(home, p, now, token)
        if (
            now["changed"]
            and now["plan"] is not None
            and before["status"] == now["status"]
            and all(before[k] == now["plan"][k] for k in ("owner", "period", "forecast"))
        ):
            if now["direct"].edges and any(e.relation != "same" for e in now["direct"].edges):
                txt(p, "The forecast categories stayed the same.", "meta")
            else:
                txt(
                    p, "The record or its supporting evidence changed. The forecast categories stayed the same.", "meta"
                )
    if now and now["plan"] is not None:
        _open_plan(p, before, now)
        return
    txt(
        p,
        "At the start    ·    "
        + _STATUS[before["status"]]
        + "    ·    "
        + _WHO[before["owner"]]
        + "    ·    "
        + _WINDOW[before["period"]],
        "meta",
    )
    line = box(p)
    txt(line, "Forecast    /    " + LABEL[before["forecast"]], "ice", True, 30)
    if now:
        status = now["status"]
        result = "Missing from this reading" if status == "missing" else _STATUS[status]
        txt(
            line,
            "Observed    /    " + result,
            "good" if status == "done" else "warn" if status in ("blocked", "missing", "unknown") else "body",
            limit=33,
        )
        if now["changed"] and "direct" not in now:
            txt(p, "The record, its coverage or a prerequisite changed. This is the current title.", "meta")
        if not key:
            txt(p, "There’s no evidence here that this work finished.", "meta")


def _compare(home, data, day, token):
    from francis_home_view import txt, box, btn

    view = home.view
    start = date.fromisoformat(data["start"])
    when = datetime.fromtimestamp(view["read_at"])
    elapsed = (when.date() - start).days
    p = home.card(hero=True)
    txt(p, "30 DAYS AWAY    /    SAVED FORECAST", "kicker")
    rows = None
    captured = data.get("captured_at")
    if captured is not None:
        txt(
            p,
            datetime.fromtimestamp(captured).astimezone().strftime("Forecast as of %b %-d at %-I:%M:%S %p %Z"),
            "meta",
        )
    if captured is not None and (view["read_at"] < captured or date.fromtimestamp(captured) != start):
        txt(p, "Check the local clock and time zone, then refresh to compare.", "warn")
    elif day != date.today() or day != when.date() or elapsed < 0 or (date.max - start).days < 30:
        txt(p, "Check the local date and refresh to compare.", "warn")
    elif view["state"] != "current":
        txt(p, "Only the saved forecast is available. Refresh when the source is complete.", "warn")
    else:
        try:
            rows = _checked_comparison(view, data, day)
        except (ValueError, KeyError, TypeError):
            txt(p, "Couldn’t match these readings. No outcomes inferred.", "warn")
    if rows:
        end = start + timedelta(days=30)
        if elapsed < 30:
            lead = (
                "Starting today" if not elapsed else f"Day {elapsed + 1} of 30"
            ) + f"    ·    Review {end:%b %-d, %Y}"
        else:
            lead = f"Follow-up    ·    {elapsed} days after the forecast"
        txt(p, lead, "lead")
        blocked = sum(r["status"] == "blocked" for r in rows)
        newly = sum(r["status"] == "blocked" and old["status"] != "blocked" for r, old in zip(rows, data["rows"]))
        done = sum(r["status"] == "done" for r in rows)
        missing = sum(r["key"] is None for r in rows)
        unknown = sum(r["status"] == "unknown" for r in rows)
        matched = {r["key"] for r in rows if r["key"]}
        outside = sum(c["id"] not in matched for c in view["open"])
        txt(
            p,
            f"{done} marked done    ·    {blocked} blocked ({newly} new)    ·    {unknown} unverified    ·    {missing} missing",
        )
        txt(p, f"Read {when:%b %-d, %Y at %-I:%M %p}    ·    {outside} open outside the original set", "ice")
        last = end - timedelta(days=1)
        txt(
            p,
            f"Both projections use {start:%b %-d, %Y} through {last:%b %-d, %Y}. "
            "The latest reading applies today’s plan to those same dates.",
            "body",
        )
        txt(
            p,
            "These snapshots can’t establish who covered the work, when it finished or whether you were away.",
            "meta",
        )
        if data["version"] == 3:
            observed = [r["direct"] for r in rows if "direct" in r and r["direct"].known]
            changed = sum(any(e.relation in ("added", "removed") for e in c.edges) for c in observed)
            statuses = sum(any(e.relation in ("done", "open", "changed") for e in c.edges) for c in observed)
            gaps = len(rows) - len(observed) + sum(any(e.relation == "unmatched" for e in c.edges) for c in observed)
            txt(
                p,
                f"Direct prerequisites by task    ·    {changed} with link changes    ·    {statuses} with status changes    ·    {gaps} incomplete",
                "ice",
            )

        def dates():
            from francis_recap_view import show

            def open_history():
                require(home.scope == view["scope"] and home.view is view and home.comparing, CHANGED)
                show(home, forecast_token=token)

            home.guard(open_history)

        import francis_recap as recap

        if hasattr(recap, "window") and hasattr(recap.horizon, "window_events"):
            btn(box(p), "Review these dates", dates)
        else:
            txt(p, "Reopen Francis to review activity on the saved dates.", "meta")
    for index, saved in enumerate(data["rows"]):
        _line(home, saved, rows[index] if rows else None, index + 1, token)


def header(home, day, *, verified=False):
    from francis_home_view import txt, box, btn

    view = home.view
    try:
        record = storage.read(home.model, home.scope, view["name"])
    except (OSError, ValueError):
        txt(home.body, _ISSUE, "warn")
        return False
    if not record:
        home.comparing = False
        if verified and _eligible(home, view, day):
            line = box(home.body)
            txt(line, "Keep today’s forecast to compare when you return.", "body", True, 47)
            btn(line, "Save forecast", lambda: home.guard(lambda: _offer(home, day)))
        return False
    data = record[0]
    line = box(home.body)
    txt(line, _summary(record), "meta", True, 37)
    if data:

        def change():
            home.comparing = not home.comparing
            home.reload()

        btn(line, "Back to scenario" if home.comparing else "Compare changes", change, "strong")
    btn(line, "Forget forecast", lambda: _forget(home, view["name"], record), "minimal")
    if not data or not home.comparing:
        return False
    _compare(home, data, day, record[1])
    return True
