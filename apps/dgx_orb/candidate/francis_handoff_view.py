"""Optional first-person reports, kept outside the forecast and the task board."""

from datetime import datetime, date

import francis_home_view as ui
import francis_baseline_store as storage
import francis_retire as retirement
from francis_home_view import box, btn, rule, txt
from francis_workspace import CHANGED, require

_STATES = {"accepted": "Accepted", "declined": "Declined", "pending": "Awaiting reply"}
_SOURCE = {"conversation": "Conversation", "message": "Message", "update": "Team update"}
_NEXT = {
    "accepted": "Check the next milestone with the person who agreed to take over. Delivery is still unverified.",
    "declined": "Find another person or revisit the timing before relying on this handoff.",
    "pending": "Follow up before you count on someone else taking over.",
}
_ISSUE = "Handoff reports need review. Check This DGX before changing the forecast."


def supported():
    return all(getattr(module, "SUPPORTS_HANDOFFS", False) for module in (ui, storage, retirement))


def _when(row):
    return datetime.fromtimestamp(row["stamp"]).astimezone().strftime("%b %-d, %Y at %-I:%M:%S %p %Z")


def _load(model, scope, name):
    from francis_handoffs import read

    return read(model, scope, name)


def check_before_forget(home, name):
    if not supported():
        return True
    try:
        _, token = _load(home.model, home.scope, name)
    except (OSError, ValueError, KeyError):
        home.footer.set_text(_ISSUE)
        return False
    if token is None:
        return True
    home.footer.set_text("Open This DGX → Manage handoffs and remove the saved reports first.")
    return False


def manage(home, name):
    """This DGX remains a deletion route without a board, task, or usable comparison."""
    if not supported():
        return False
    scope = home.scope
    try:
        data, token = _load(home.model, scope, name)
    except (OSError, ValueError, KeyError):
        txt(home.body, _ISSUE, "warn")
        return True
    if token is None:
        return False
    panel = home.card()
    line = box(panel)
    txt(line, "Handoff reports    /    " + name, "sub", True, 34)
    summary = (
        ("1 saved report" if len(data["rows"]) == 1 else f"{len(data['rows'])} saved reports")
        if data
        else "Can’t verify the reports or their forecast"
    )
    txt(panel, summary + "    ·    Remove these reports before forgetting the forecast.", "meta" if data else "warn")

    def check():
        require(scope == home.scope and _load(home.model, scope, name) == (data, token), CHANGED)

    def remove(_):
        from francis_handoffs import forget

        check()
        forget(home.model, scope, name, token)

    def confirm():
        def fill(p, _):
            txt(p, name, "sub", limit=42)
            txt(
                p,
                summary + ". This permanently removes all your handoff reports in this workspace. "
                "Your forecast, tasks and decisions stay intact.",
                limit=47,
            )

        home.form("Forget all handoff reports?", "Remove all reports", fill, remove, desktop=True, danger=True)

    def open_reports():
        check()
        if data:
            forecast = storage.read(home.model, scope, name)
            require(forecast and forecast[1] == data["baseline"] and forecast[0], CHANGED)

        def fill(p, _):
            txt(p, name, "sub", limit=42)
            if data:
                txt(p, "Forecast saved " + forecast[0]["start"] + "    /    Reported by you", "ice", limit=49)
                scroll = ui.pack(p, ui.Gtk.ScrolledWindow(), True)
                scroll.set_policy(ui.Gtk.PolicyType.NEVER, ui.Gtk.PolicyType.AUTOMATIC)
                scroll.set_min_content_height(220)
                body = box(v=True)
                scroll.add(body)
                for i, item in enumerate(forecast[0]["rows"], 1):
                    r = data["rows"].get(item["item"])
                    if r:
                        txt(
                            body,
                            f"Saved item {i}    ·    {_STATES[r['state']]}    /    {_SOURCE[r['source']]}",
                            limit=44,
                        )
                        txt(body, _when(r), "meta", limit=44)
                        rule(body)
                txt(p, "To change one report, inspect its item under Forecast outcomes.", "meta", limit=46)
            else:
                txt(
                    p,
                    "Check the clock and forecast first. You can still remove the whole report file.",
                    "warn",
                    limit=47,
                )

        home.form(
            "Your handoff reports",
            "Forget all reports",
            fill,
            lambda _: check(),
            danger=True,
            desktop=True,
            then=confirm,
        )

    btn(line, "Manage handoffs", lambda: home.guard(open_reports))
    return True


def index(model, view, window, watch):
    """Join by saved-item fingerprint, never by title, task order or current ID."""

    def load():
        return _load(model, view["scope"], view["name"])

    data, token = load()
    if token is None:
        return {}
    require(data and data["baseline"] == window.token, _ISSUE)
    current = storage.read(model, view["scope"], view["name"])
    require(current and current[1] == window.token and current[0], CHANGED)
    watch(lambda: load() == (data, token))
    return {i: data["rows"][r["item"]] for i, r in enumerate(current[0]["rows"], 1) if r["item"] in data["rows"]}


def report_label(entry):
    day = datetime.fromtimestamp(entry["stamp"]).strftime("%b %-d, %Y")
    return _STATES[entry["state"]] + "    /    Reported by you    ·    " + day


def review(home, view, brief, window, delta, body, controls, pane, reset, valid, back, watch):
    """Open one saved item. Recheck both the task history and report file on every transition."""
    import francis_handoffs as ledger

    model, scope, name = home.model, view["scope"], view["name"]
    item, revision = ledger.match(model, view, brief, window, delta.position)
    original = ledger.read(model, scope, name)
    data, token = original
    require(data is None or data["baseline"] == window.token, CHANGED)
    entry = data["rows"].get(item) if data else None
    damaged = data is None and token is not None

    def unchanged():
        return ledger.read(model, scope, name) == original

    # Each new page invalidates old callbacks, including after a successful save.
    def page():
        reset()
        heading = txt(body, f"HANDOFF    /    SAVED ITEM {delta.position}", "kicker")
        watch(unchanged)
        return lambda: heading.get_parent() is body and valid()

    def redraw():
        review(home, view, brief, window, delta, body, controls, pane, reset, valid, back, watch)

    def commit(operation):
        try:
            result = operation()
            current = ledger.read(model, scope, name)
            require(current[1] == result, CHANGED)
            redraw()
        except (ValueError, KeyError, OSError, RuntimeError):
            if not pane.get_parent():
                return
            reset()
            txt(body, "I couldn’t confirm that change. Reopen the item to check what was saved.", "warn", limit=54)
            btn(controls, "Back to item", back)
            pane.show_all()

    def stamp():
        txt(body, "Reported by you    ·    " + _when(entry), "meta", limit=60)
        txt(body, _STATES[entry["state"]] + "    /    " + _SOURCE[entry["source"]], "lead")

    def edit():
        if not here():
            return
        active = page()
        choice = {}
        if entry:
            txt(
                body,
                "Replacing    ·    "
                + _STATES[entry["state"]]
                + "    /    "
                + _SOURCE[entry["source"]]
                + "    ·    "
                + _when(entry),
                "meta",
                limit=60,
            )

        def pick(label, key, options):
            txt(body, label, "sub", limit=58)
            row = box(body, gap=8)
            buttons = {}

            def select(value):
                if not active():
                    return
                choice[key] = value
                for code, button in buttons.items():
                    style = button.get_style_context()
                    (style.add_class if code == value else style.remove_class)("strong")
                    button.get_accessible().set_description("Selected" if code == value else "")
                save.set_sensitive(len(choice) == 2)
                if len(choice) == 2:
                    preview.set_text(_STATES[choice["state"]] + "    /    " + _SOURCE[choice["source"]])

            for code, label in options.items():
                buttons[code] = btn(row, label, lambda c=code: select(c))

        pick("Did someone agree to take over?", "state", _STATES)
        pick("How did you check?", "source", _SOURCE)
        preview = txt(body, "Choose one answer in each row.", "ice")
        txt(
            body,
            "Save your answers, the reporting time and a coded link to this item until you forget them. "
            "No names, message text, assignments or task changes.",
            "meta",
            limit=62,
        )

        def submit():
            if active() and len(choice) == 2:
                commit(lambda: ledger.save(model, view, brief, window, delta.position, token, **choice))

        btn(controls, "Cancel", lambda: active() and redraw())
        box(controls, grow=True)
        save = btn(controls, "Save on this DGX", submit, "strong")
        save.set_sensitive(False)
        pane.show_all()

    def forget():
        if not here():
            return
        active = page()
        stamp()
        rule(body)
        txt(
            body, "Permanently remove this report? Your forecast, task history and other reports stay intact.", limit=56
        )

        def submit():
            if active():
                commit(lambda: ledger.forget(model, scope, name, token, item=item))

        btn(controls, "Cancel", lambda: active() and redraw())
        box(controls, grow=True)
        btn(controls, "Remove report", submit, "danger")
        pane.show_all()

    here = page()
    if damaged:
        txt(body, _ISSUE, "warn")
    elif entry:
        stamp()
        rule(body)
        if revision is None or revision != entry["revision"]:
            txt(
                body,
                "Historical only. The current item, plan or prerequisites no longer match this report.",
                "warn",
                limit=56,
            )
        elif date.today() >= window.until or date.fromtimestamp(entry["stamp"]) < date.today():
            txt(body, "Earlier report. Check again before relying on this for current coverage.", "warn", limit=56)
        else:
            txt(body, _NEXT[entry["state"]], limit=55)
        txt(
            body,
            "The timestamp shows when you recorded this. Francis has no independent confirmation of the handoff.",
            "meta",
            limit=59,
        )
    else:
        txt(body, "No report saved", "lead")
        txt(body, "A name on a plan doesn’t tell me whether anyone agreed to take over.", limit=55)
    if not damaged and revision is None:
        txt(body, "New reports need a matched, open item with a known status.", "warn", limit=57)
    elif not damaged:
        txt(
            body,
            "Your report stays on this DGX. The board, coverage plan and forecast stay unchanged.",
            "ice",
            limit=59,
        )
    btn(controls, "Back to item", lambda: here() and back())
    box(controls, grow=True)
    if entry:
        btn(controls, "Forget report", forget, "danger")
    if not damaged and revision is not None:
        btn(controls, "Correct report" if entry else "Record handoff", edit, "strong")
    pane.show_all()
