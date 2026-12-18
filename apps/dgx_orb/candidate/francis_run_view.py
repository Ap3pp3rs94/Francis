"""Opt-in drill-down shared by Focus and saved forecast outcomes."""

from datetime import datetime

from francis_home_view import GLib, Gtk, box, btn, pack, txt, rule
from francis_autonomy import STOP
import francis_run_trail as source
from francis_run_review import STATES as _STATES, guidance
from threading import BoundedSemaphore, Thread

# One pending read per process. Discard the answer if the operator leaves.
_PENDING = BoundedSemaphore(1)

_ROLES = {"francis": "Francis profile", "other": "Another profile", "unknown": "Profile unknown"}
_ASSIGNMENT = {
    "same": "Matches the current Hermes assignment",
    "different": "Different from the current Hermes assignment",
    "unassigned": "No current Hermes assignment shown",
    "unknown": "Cannot compare with the current assignment",
}
_SIGNALS = {
    "claimed": "Claim recorded",
    "spawned": "Launch reported",
    "worker_registered": "Worker registered",
    "owner_admitted": "Session admitted",
    "worker_bound": "Worker attached",
    "worker_result": "Worker result recorded",
    "worker_lost": "Worker lost",
}


def _stamp(t):
    return datetime.fromtimestamp(t).astimezone().strftime("%b %-d, %Y    ·    %H:%M:%S %Z")


def _draw(parent, trail, index, saved, move, advice=False):
    for child in parent.get_children():
        child.destroy()
    if advice:
        answer = guidance(trail, index)
        band = box(parent)
        txt(band, "SAVED DATES" if saved else "SELECTED TASK", "kicker", True)
        btn(band, "Back to run", lambda: move(index))
        txt(parent, "Check first", "sub")
        txt(parent, answer.next_step, "body", limit=50)
        rule(parent)
        txt(parent, "What changed", "ice")
        txt(parent, answer.facts, "body", limit=50)
        txt(parent, "Still unknown", "ice")
        txt(parent, answer.limit, "meta", limit=50)
        return
    head = box(parent, gap=8)
    txt(head, "Run evidence", "sub", True)
    if trail.rows:
        txt(head, f"Run {index + 1} of {len(trail.rows)}", "ice")
    if len(trail.rows) > 1:
        btn(head, "Newer run", lambda: move(index - 1)).set_sensitive(index > 0)
        btn(head, "Older run", lambda: move(index + 1)).set_sensitive(index + 1 < len(trail.rows))
    if trail.state == "unsupported":
        txt(parent, "This board lacks run profiles or event links. Attribution is unavailable.", "warn", limit=50)
        return
    if trail.state == "limited":
        txt(parent, "Some dates or event links are inconsistent. Check the board.", "warn", limit=50)
    if not trail.rows:
        txt(parent, "No dated runs to show within this forecast." if saved else "No dated runs to show.", "body")
        txt(parent, "Missing records cannot tell us whether anyone worked on this task.", "meta", limit=50)
        return
    check = box(parent)
    btn(check, "What to check", lambda: move(index, True), "strong")
    txt(check, "Based on these dates", "meta", limit=28)
    row = trail.rows[index]
    band = box(parent)
    txt(band, _ROLES[row.profile], "ice", True)
    txt(band, _STATES[row.outcome], "body")
    txt(parent, _ASSIGNMENT[row.assignment], "meta", limit=53)
    txt(parent, "Started    " + _stamp(row.start) + ("    ·    earlier" if row.earlier else ""), "meta", limit=54)
    if row.end:
        txt(parent, "Ended      " + _stamp(row.end), "meta", limit=54)
    rule(parent)
    if row.link == "matched":
        txt(parent, "Linked board event    ·    Same run, outcome and second", "ice", limit=55)
    elif row.link == "conflict":
        txt(parent, "Check the run against the board. The timing, status or linked events disagree.", "warn", limit=53)
    elif row.end:
        txt(parent, "No matching outcome event. Older events may be missing.", "meta", limit=50)
    else:
        txt(parent, "No end recorded. Current activity is unconfirmed.", "meta", limit=50)
    txt(parent, "Delivery unconfirmed", "body")
    if row.claimed or row.launched:
        note = "A claim or launch records routing. Who performed the work remains unconfirmed."
    else:
        note = "No claim or launch shown. A manual update can also create a run record."
    txt(parent, note, "meta", limit=54)
    if saved:
        txt(
            parent,
            "Only later signals within the saved dates are listed. Other runs excluded · " + str(trail.excluded),
            "meta",
            limit=54,
        )
    if row.signals:
        rule(parent)
        txt(parent, "HERMES    /    RECORDED SIGNALS", "kicker")
        # Keep a bounded widget count even after many worker transitions.
        for stamp, code in reversed(row.signals[-8:]):
            line = box(parent)
            txt(line, _SIGNALS[code], "body", True)
            txt(line, _stamp(stamp), "meta")
        if len(row.signals) > 8:
            txt(parent, f"Latest 8 of {len(row.signals)} signals. Check the board for older entries.", "meta", limit=52)


def focus(home, view, case, summary, stack):
    dialog = home.dialog
    page = box(v=True, gap=10)
    stack.add_named(page, "runs")
    scroll = pack(page, Gtk.ScrolledWindow(), True)
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(344)
    body = box(v=True, gap=8)
    body.set_margin_end(14)
    scroll.add(body)
    timer = 0
    active = None

    def clear(*_):
        nonlocal active, timer
        active = None
        if timer:
            GLib.source_remove(timer)
        timer = 0
        for child in body.get_children():
            child.destroy()

    def back():
        stack.set_visible_child_name("summary")
        clear()

    def stale():
        clear()
        txt(body, source.STALE, "warn", limit=50).show()
        return False

    def valid():
        return (
            not home.closed
            and home.dialog is dialog
            and home.view is view
            and home.scope == view["scope"]
            and home.selected == case["id"]
            and view["items"].get(home.selected) is case
            and not STOP.exists()
        )

    def check():
        try:
            if active and valid() and active.validate(home.model, view):
                return True
        except ValueError:
            pass
        return stale()

    def tick():
        nonlocal timer
        if stack.get_visible_child_name() != "runs":
            timer = 0
            clear()
            return False
        if check():
            return True
        return False

    def move(index, advice=False):
        if check() and 0 <= index < len(active.rows):
            draw(index, advice)

    def draw(index, advice=False):
        _draw(body, active, index, False, move, advice)
        body.show_all()
        scroll.get_vadjustment().set_value(0)

    def open_runs():
        nonlocal active, timer
        if stack.get_visible_child_name() != "summary":
            return
        clear()
        stack.set_visible_child_name("runs")
        try:
            if not valid():
                return stale()
            active = source.inspect(home.model, view, case["id"])
            if not valid():
                return stale()
            draw(0)
            timer = GLib.timeout_add(1500, tick)
        except ValueError:
            stale()

    btn(box(page), "Back to evidence", back)
    band = box(summary)
    btn(band, "Run evidence", open_runs)
    txt(band, "Profile and worker signals", "meta", limit=30)

    def switched(*_):
        if stack.get_visible_child_name() != "runs":
            clear()

    stack.connect("notify::visible-child-name", switched)
    page.connect("destroy", clear)


def forecast(home, view, key, brief, window, body, controls, pane, reset, valid, back, watch, button):
    # Caller has just checked the modal and interval. source.inspect performs
    # its two full date validations away from GTK. Check the returned trail
    # and current interval together once before showing any part of it.
    if not button.get_sensitive() or not _PENDING.acquire(blocking=False):
        raise ValueError(source.STALE)
    model = home.model
    answers = []

    def compute():
        try:
            answers.append(source.inspect(model, view, key, brief=brief, window=window))
        except Exception:
            answers.append(None)
        finally:
            _PENDING.release()

    def poll():
        nonlocal timer
        if not answers:
            return True
        timer = 0
        trail = answers.pop()
        if trail is None:
            if valid():
                button.set_label("Evidence unavailable")
                txt(body, source.STALE, "warn", limit=50).show()
            return False

        def current():
            return trail.validate(model, view)

        def show(index, advice=False):
            if not valid():
                return
            reset()
            watch(current)
            btn(controls, "Back to outcome", back)
            _draw(body, trail, index, True, show, advice)
            pane.show_all()

        watch(current)
        show(0)
        return False

    def leave(*_):
        nonlocal timer
        if timer:
            GLib.source_remove(timer)
        timer = 0

    try:
        Thread(target=compute, name="francis-run-dates", daemon=True).start()
    except RuntimeError:
        _PENDING.release()
        raise ValueError(source.STALE) from None
    button.set_sensitive(False)
    button.set_label("Checking dates…")
    timer = GLib.timeout_add(30, poll)
    button.connect("destroy", leave)
