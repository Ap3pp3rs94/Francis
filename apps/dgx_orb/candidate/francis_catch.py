"""Local Reply navigation and a short, scoped reading for the operator.

No transport, inference, persistence or microphone. A submitted navigation
request never turns into chat if a prerequisite for opening Home fails.
"""

from dataclasses import dataclass
import re
import time

# Keep existing map-story phrases like “what's blocked?” on their own route.
_REQUEST = re.compile(
    r"(?:francis[ ,]+)?(?:please +)?(?:"
    r"(?P<catch>catch me up|what did i miss|what have i missed)|"
    r"(?P<blocked>review (?:my |the )?blockers|(?:review|show me|open) (?:my |the )?blocked tasks)|"
    r"(?P<attention>what needs my attention|where do you need me|what needs me))"
    r"(?:,? +please)?[.?!]?",
    re.I | re.ASCII,
)


def destination(text):
    if type(text) is not str or len(text) > 80 or not text.isascii():
        return None
    match = _REQUEST.fullmatch(text.strip(" "))
    if match:
        return {"catch": "Catch up", "blocked": "Blockers", "attention": "Needs you"}[match.lastgroup]


def requested(text):
    return destination(text) is not None


def open_from_reply(controller, text):
    """Called synchronously on the normal human Send path, never from history."""
    from francis_autonomy import STOP
    from francis_recap_view import show

    b = controller.bubble

    def ready():
        return (
            controller.local_review
            and controller.active()
            and not controller.engine.error
            and not controller.history_panel
            and not controller.sending
            and not STOP.exists()
            and not b._closed
            and b._pending == text
            and b.entry.get_text().strip() == text
            and b._answering is None
            and not b._waiting
            and not b._card_mode
            and not b._card_edited
            and controller.card_review is None
            and not controller.card_dirty
            and controller.card_cancel is None
            and controller.store.pending_question() is None
        )

    target = destination(text)
    if target is None or not ready() or not b.window.is_active():
        return "Use an active Reply with no pending question. Your draft is here."
    h = controller.home
    if not h or h.closed:
        # This is the same default as opening Home from the regular launcher.
        scope = "default"
        controller.open_home()
        h = controller.home
    else:
        scope = h.scope
        if h.dialog or h.assume or h.covering or h.comparing or getattr(h, "preview_job", None):
            return "Finish the open dialog or preview in Home first. Your draft is here."
        if scope not in h.model.scopes():
            return "The selected workspace is unavailable. Choose one in Home first."
        if h.view and h.view["scope"] == scope:
            # Reuse the current tab and selection. Refresh dates and board revisions.
            h.reload()
    if (
        not h
        or h.closed
        or h.dialog
        or not h.view
        or h.scope != scope
        or h.view["scope"] != scope
        or h.view["state"] != "current"
        or not ready()
    ):
        return "I couldn’t verify this workspace. Refresh Home and try again."
    h.present()
    view = h.view
    expected = "Catch up" if target == "Catch up" else "Needs you"
    try:
        if target == "Catch up":
            show(h, start_here=True)
        else:
            from francis_recap_view import attention

            attention(h, initial="blocked" if target == "Blockers" else None)
        if (
            not h.dialog
            or h.dialog.get_title() != expected
            or not h.dialog.get_visible()
            or h.closed
            or h.view is not view
            or h.scope != scope
            or not ready()
        ):
            if h.dialog and h.dialog.get_title() == expected:
                h.dialog.destroy()
            return "The reading changed. Your draft is here."
    except Exception:
        if h.dialog and h.dialog.get_title() == expected:
            h.dialog.destroy()
            h.dialog = None
        raise
    # Navigation has no "You" or "Francis" transcript entry. Consume only the
    # command whose view just opened, never a draft on an error path.
    b._pending = None
    b.entry.set_editable(True)
    b.entry.set_text("")
    b._sync_send()
    b._set_status("Opened " + target + " in Home · Local only", False)
    b._hide()
    h.dialog.present()
    return None


@dataclass(frozen=True, slots=True, repr=False)
class Reading:
    open_count: int
    blocked: int
    requested: int
    due: int
    verify: int
    first: object
    touched: int
    marks: int
    latest: object
    until: float


def summarize(view, report, needs):
    from francis_recap import _check

    keys = {i["id"] for i in view["open"]}
    _check(
        report.scope == view["scope"]
        and report.version == view["key"]
        and len(needs) == len(keys) == len(view["open"])
        and {r.key for r in needs} == keys
    )
    soonest = min((r.until for r in needs), default=report.captured + 120)
    _check(soonest > time.time())
    # Use the same independent triage as Needs you. A blocked item alone
    # does not mean that the owner owes anyone a decision.
    first = next((r for r in needs if r.lane in ("input", "due", "verify")), None)
    events = report.recent(7)
    return Reading(
        len(keys),
        sum(i["status"] == "blocked" for i in view["open"]),
        sum(r.lane == "input" for r in needs),
        sum(r.lane == "due" for r in needs),
        sum(r.lane == "verify" for r in needs),
        first,
        len({e.key for e in events}),
        len({e.key for e in events if e.kind == "done"}),
        events[0] if events else None,
        soonest,
    )


def draw(body, controls, view, report, reading, focus, inspect, attention, compare):
    from francis_home_view import Gtk, box, btn, rule, stamp, txt

    r = reading
    if r.first:
        n = r.first
        txt(body, {"input": "REQUEST FOR INPUT", "due": "YOUR DEADLINE", "verify": "CHECK FIRST"}[n.lane], "kicker")
        band = box(body)
        txt(band, view["items"][n.key]["title"], "sub", True, limit=37)
        btn(band, "Open in Focus", lambda: focus(n.key)).set_valign(Gtk.Align.CENTER)
        txt(body, n.reason, "body", limit=60)
    else:
        txt(
            body,
            "No current requests or personal deadlines surfaced." if r.open_count else "No open tasks in this reading.",
            "body",
            limit=57,
        )
    rule(body)
    txt(body, "LAST SEVEN DAYS", "kicker")
    if r.latest:
        e = r.latest
        txt(body, f"{r.touched} with dated activity    ·    {r.marks} with completion marks", "ice", limit=60)
        band = box(body)
        left = box(band, True, 4, True)
        txt(left, view["items"][e.key]["title"], "body", limit=42)
        txt(left, e.label + "    /    " + stamp(e.stamp), "meta", limit=45)
        btn(band, "Inspect update", lambda: inspect(e)).set_valign(Gtk.Align.CENTER)
    else:
        txt(body, "No dated milestones or saved choices in this period. Activity may be missing.", "meta", limit=60)
    if report.limited or report.undated:
        txt(
            body,
            f"Records with gaps    ·    {report.limited}      /      Local plans without dates    ·    {report.undated}",
            "meta",
            limit=62,
        )
    if report.baseline == "current":
        txt(
            body,
            f"Saved forecast    /    {report.start:%b %-d, %Y}    ·    Compare with today’s reading.",
            "meta",
            limit=62,
        )
        btn(controls, "Saved comparison", compare, "minimal")
    elif report.baseline == "absent":
        txt(body, "No forecast was saved for comparison. These are current records.", "meta", limit=62)
    else:
        txt(body, "The saved forecast could not be verified. Check Living Future.", "warn", limit=62)
    box(controls, grow=True)
    btn(controls, "Needs you", attention, "strong")


def _quantity(n, singular, plural):
    # Only bounded, native integers cross into the voice text. Never format
    # a record label, reason, board name, arbitrary object or boolean.
    if type(n) is not int or not 0 <= n <= 256:
        raise ValueError("Invalid count")
    return f"{n} {singular if n == 1 else plural}"


def narrate(reading):
    """A fixed-language, single utterance for the visible attention lanes."""
    from francis_recap import _check

    _check(type(reading) is Reading)
    n, b, q, d, v, t, m = (
        reading.open_count,
        reading.blocked,
        reading.requested,
        reading.due,
        reading.verify,
        reading.touched,
        reading.marks,
    )
    _check(
        all(type(x) is int and 0 <= x <= 256 for x in (n, b, q, d, v, t, m))
        and q <= b <= n
        and q + d + v <= n
        and m <= t
    )
    if n:
        lead = _quantity(n, "task is open.", "tasks are open.")
        if b:
            lead += " " + _quantity(b, "is blocked.", "are blocked.")
        if q:
            next_step = "Start with " + ("the request" if q == 1 else f"the {q} requests") + " for your input."
        elif d:
            next_step = "I’d check " + ("your deadline" if d == 1 else f"your {d} deadlines") + " first."
        elif v:
            next_step = (
                "One item needs checking." if v == 1 else f"{v} items need checking."
            ) + " Check the source before acting."
        else:
            next_step = "No direct request or personal deadline stood out."
    else:
        lead = "I found no open tasks."
        next_step = ""
    if t:
        activity = "In the past seven days, " + _quantity(t, "item had activity.", "items had activity.")
        if m:
            activity += " " + _quantity(m, "had a completion mark.", "had completion marks.")
    else:
        activity = "I found no dated activity in the past seven days. Records may be incomplete."
    return " ".join(x for x in (lead, next_step, activity) if x)


def narrate_changes(changes):
    """Count affected tasks once, independent of page size and edge count."""
    from francis_highlights import priority
    from francis_recap import _check

    _check(
        type(changes) is tuple
        and 0 < len(changes) <= 256
        and len({d.key for d in changes}) == len(changes)
        and all(
            d.key and d.direct and d.direct.known and any(e.relation != "same" for e in d.direct.edges) for d in changes
        )
    )
    blocked = sum(priority(d)[0] == 0 for d in changes)
    missing = sum(any(e.relation == "unmatched" for e in d.direct.edges) for d in changes)
    lead = "Since your forecast, prerequisites changed for " + _quantity(len(changes), "task.", "tasks.")
    if blocked:
        lead += " " + _quantity(blocked, "open task has", "open tasks have") + " a blocked prerequisite. Start there."
    if missing:
        lead += " I couldn’t match an earlier link for " + _quantity(missing, "task.", "tasks.")
    if not blocked and not missing:
        lead += " Open a change to review its links."
    return lead + " These readings don’t tell me when or why."


def _delivery(model, view, brief, binding, *, reading=None, changes=None):
    """Rebuild from the authority before rendering and while releasing audio."""
    from dataclasses import replace
    from francis_briefing import Delivery, Choice, Refused, STALE, check
    import francis_recap as recap
    from francis_highlights import rank

    class RecapVoice(Delivery):
        def reading(self):
            self.guard()
            try:
                check(type(brief) is recap.Brief and (reading is None) != (changes is None))
                check(0 < brief.deadline - time.monotonic() <= recap.LIMIT)
                # A matching task revision alone cannot attest historical marks.
                # Recheck even if a correction leaves the aggregate counts equal.
                now = recap.build(model, view)
                check(now == replace(brief, captured=now.captured, deadline=now.deadline))
                if changes is not None:
                    verified = rank(now)
                    check(verified == changes)
                    text = narrate_changes(verified)
                else:
                    check(type(reading) is Reading and time.time() < reading.until)
                    # Deadlines are relative to each read. Compare the displayed
                    # facts and priority, retaining the earlier expiry above.
                    _, rows = now._reading(model, view)
                    needs = recap.triage(model, view, now.events, now.partial_keys, rows, now.captured)
                    fresh = summarize(view, now, needs)

                    def stable(r):
                        item = replace(r.first, until=0) if r.first else None
                        return replace(r, until=0, first=item)

                    check(stable(fresh) == stable(reading))
                    text = narrate(fresh)
                check(len(text) <= 320 and len(text.split()) <= 45)
            except (ValueError, KeyError, RuntimeError, OSError, AttributeError, TypeError, OverflowError):
                raise Refused(STALE) from None
            self.guard()
            return text

    return RecapVoice(model, dict(view, read_at=brief.captured), Choice("history"), binding)


def reader(model, view, brief, binding, reading):
    return _delivery(model, view, brief, binding, reading=reading)


def changes_reader(model, view, brief, binding, changes):
    return _delivery(model, view, brief, binding, changes=changes)
