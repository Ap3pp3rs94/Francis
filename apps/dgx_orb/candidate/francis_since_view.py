"""Memory's opt-in, read-only comparison of one saved decision with later records."""

from collections import Counter
from threading import Thread
import time

from gi.repository import GLib

from francis_home_view import box, btn, txt, rule
from francis_memory_view import _short
from francis_run_view import _PENDING, _SIGNALS, _stamp
from francis_evidence import _EVENTS
import francis_since as source

_PAGE = 5
_STATES = {
    "blocked": "Blocked",
    "queued": "Queued",
    "running": "Running",
    "done": "Marked done",
    "unknown": "Unverified",
}
_END = {
    "completed": "Run completed",
    "blocked": "Run blocked",
    "crashed": "Run crashed",
    "failed": "Run failed",
    "timed_out": "Run timed out",
    "reclaimed": "Run reclaimed",
    "review_requested": "Review requested",
    "changes_requested": "Changes requested",
    "cancelled": "Run cancelled",
    "unknown": "Run outcome unclear",
}


def _text(event):
    if event.kind == "comment":
        return "Latest comment", "Date only"
    if event.kind == "coverage":
        return "Coverage note saved", "Current revision only"
    if event.kind == "status":
        return _EVENTS.get(event.code, ("Task marked done",))[0], "Board record"
    if event.kind == "start":
        return "Run started", "Start recorded"
    prefix = "Began before the decision" if event.earlier else ""
    if event.kind == "signal":
        return _SIGNALS[event.code], prefix
    note = {
        "matched": "Matching board event",
        "missing": "Unconfirmed event link",
        "conflict": "Conflicting event links",
    }[event.link]
    return _END[event.code], "   ·   ".join(s for s in (prefix, note) if s)


def _page(h, panel, row, reading, index, move, back, focus):
    for child in panel.get_children():
        child.destroy()
    # Never move the user's Orb. If it is resting across this page,
    # put the entry and the timeline on either side of the occupied band.
    import francis_placement

    space = getattr(francis_placement, "decision_space", lambda _: None)(h)
    intro = history = panel
    if space:
        width, (left, right) = space
        if left and right:
            columns = box(panel, gap=width - left - right)
            intro = box(columns, True, 13)
            intro.set_size_request(left, -1)
            history = box(columns, True, 13, True)
        else:
            intro = history = box(panel, True, 13)
            if left:
                intro.set_margin_end(width - left)
            else:
                intro.set_margin_start(width - right)
    top = box(intro)
    btn(top, "Back to entry", back, "minimal")
    box(top, grow=True)
    if not space:
        txt(top, "Checked " + _stamp(reading.checked), "meta")
    if history is not intro:
        top = box(history)
        box(top, grow=True)
    if not (h.comparing or h.assume or h.covering):
        btn(top, "Open in Focus", focus)
    hero = h.card(intro, hero=True)
    head = box(hero, bool(space))
    txt(head, "Since this decision", "sub" if space else "lead", True, limit=21 if space else 36)
    txt(
        head,
        ("Plan" if reading.state == "local" else "Board") + " now   ·   " + _STATES[reading.status],
        "ice",
        limit=22,
    )
    txt(hero, _short(row["title"], 130), "sub", limit=19 if space else 58)
    txt(hero, "Your decision   ·   " + _short(row["choice"], 180), "body", limit=22 if space else 72)
    rule(hero)
    dates = box(hero, bool(space))

    def dated(label, stamp):
        col = box(dates, True, 4, True)
        txt(col, label, "ice")
        txt(col, _stamp(stamp), "meta", limit=22 if space else 39)

    dated("Decision recorded", reading.decided)
    if reading.updated > reading.decided or row["version"] > 2:
        dated("Entry updated", reading.updated)
    card = h.card(history)
    if reading.state == "local":
        txt(card, "No dated task history", "sub")
        txt(
            card,
            "The local plan keeps the current status. I can’t tell when it changed or which work happened after this decision.",
        )
        if row["outcome"]:
            txt(card, "Your recorded outcome   ·   " + _short(row["outcome"], 180), "ice")
        else:
            txt(card, "You can add your own outcome from the entry.", "meta")
    else:
        events = reading.events
        header = box(card, bool(space and len(events) > _PAGE))
        txt(header, "Task history", "sub", True)
        if len(events) > _PAGE:
            if space:
                header = box(card, gap=6)
            txt(header, f"{index + 1}–{min(index + _PAGE, len(events))} of {len(events)}", "meta")
            for label, shift in (("Newer", -_PAGE), ("Older", _PAGE)):
                offset = index + shift
                btn(header, label, lambda start=offset: move(start), "minimal").set_sensitive(0 <= offset < len(events))
        if reading.state == "limited":
            txt(card, "Some dates or links are inconsistent. The timeline may be incomplete.", "warn")
        if reading.state == "unsupported":
            txt(card, "Run links are unavailable on this board. Dated board updates may still appear.", "warn")
        if not events:
            txt(card, "No later dated evidence is visible here. Work may have happened outside these records.", "body")
        elif not any(not event.same for event in events):
            txt(card, "All visible updates share the decision second. Their order is unclear.", "warn")
        counts = Counter(e.stamp for e in events)
        separate = len({e.run for e in events if e.run}) > 1
        for event in events[index : index + _PAGE]:
            rule(card)
            band = box(card, bool(space), gap=4 if space else 10)
            words = box(band, True, 3, True)
            label, note = _text(event)
            if separate and event.run:
                note = f"Run {event.run}" + ("   ·   " + note if note else "")
            txt(words, label, "body", limit=42)
            if note:
                txt(words, note, "meta", limit=48)
            when = box(band, True, 3)
            txt(when, _stamp(event.stamp), "ice", limit=38)
            if event.same:
                txt(when, "Decision second · order unclear", "warn")
            elif counts[event.stamp] > 1:
                txt(when, "Same second · order unclear", "meta")
        txt(
            history,
            "These records show timing. They cannot establish what caused a change or confirm delivery.",
            "meta",
            limit=92,
        )
    if space:
        txt(history, "Checked " + _stamp(reading.checked), "meta", limit=38)
        # GTK measures natural widths before it considers wrapping. Keep
        # long prose within the available column even for multi-line choices.
        from gi.repository import Gtk

        def compact(parent):
            for child in parent.get_children():
                if isinstance(child, Gtk.Label) and child.get_line_wrap():
                    child.set_max_width_chars(min(31, child.get_max_width_chars()))
                elif isinstance(child, Gtk.Box):
                    compact(child)

        compact(history)
    panel.show_all()
    h.scroll.get_vadjustment().set_value(0)


def show(memory, group, pos):
    """One worker shared with the run inspector. Never queue, post or navigate on completion."""
    h, view, row = memory.h, memory.view, group.entries[pos]
    model = h.model
    if not _PENDING.acquire(blocking=False):
        h.footer.set_text("A local reading is in progress. Try again in a moment.")
        return
    answers = []

    def worker():
        try:
            answers.append(source.inspect(model, view, row))
        except Exception:
            answers.append(None)
        finally:
            _PENDING.release()

    try:
        Thread(target=worker, name="francis-since-choice", daemon=True).start()
    except RuntimeError:
        _PENDING.release()
        raise ValueError(source.STALE) from None
    memory._reset()
    panel = box(memory.container, True, 13)
    txt(panel, "Comparing dated records…", "ice")
    panel.show_all()
    timer = 0
    active = None

    def leave(*_):
        nonlocal timer, active
        if timer:
            GLib.source_remove(timer)
        timer = 0
        active = None

    def present():
        return (
            not memory.closed
            and memory.h is h
            and not h.closed
            and h.tab == "memory"
            and h.view is view
            and h.model is model
            and h.scope == view["scope"]
            and not h.dialog
            and panel.get_parent() is memory.container
        )

    def expired():
        nonlocal timer
        timer = 0
        if not memory.closed and panel.get_parent() is memory.container:
            leave()
            for child in panel.get_children():
                child.destroy()
            txt(panel, source.STALE, "warn").show()
        return False

    def focus():
        if not present() or not active or h.comparing or h.assume or h.covering:
            return

        def open_item():
            active.validate(model, view, row)
            h.focus_record(view, row["case_id"])

        memory._safe(open_item, row)

    def go(offset=None):
        if not present() or not active:
            return

        def navigate():
            active.validate(model, view, row)
            if offset is None:
                memory.detail(group, "History", pos)
            elif 0 <= offset < len(active.events):
                _page(h, panel, row, active, offset, go, go, focus)

        memory._safe(navigate, row)

    def wait():
        nonlocal timer, active
        if not present():
            return expired()
        if not answers:
            return True
        timer = 0
        active = answers.pop()
        if active is None:
            return expired()
        # Recheck the selected record after GTK regains control. A response
        # for a page that has been closed or replaced is simply discarded.
        try:
            memory._verify(row)
            source._alive(active.checked, active._deadline)
            remaining = active._deadline - time.monotonic()
            if remaining <= 0:
                return expired()
            _page(h, panel, row, active, 0, go, go, focus)
            timer = GLib.timeout_add(max(1, int(1000 * remaining)), expired)
        except (KeyError, TypeError, RuntimeError, ValueError, OSError, OverflowError):
            return expired()
        return False

    panel.connect("destroy", leave)
    timer = GLib.timeout_add(50, wait)
