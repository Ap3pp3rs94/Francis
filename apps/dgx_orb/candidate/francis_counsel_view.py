"""Private questions with optional, inspectable context for one request."""

from datetime import datetime
import time
from francis_home_view import GLib, Gtk, btn, box, pack, txt, rule
import francis_counsel as core


def open_review(home, ticket):
    """Inspect the exact reviewed task. Never replace its Focus screen or send a turn."""
    from francis_decision_link import resolve

    current = resolve(ticket, home.model, home)
    event = core.recap.question_event(home.model, current, ticket.key)
    reading = (
        core.Reading.milestone(home.model, current, event, automatic=True)
        if event
        else core.Reading.work(home.model, current, ticket.key)
    )
    resolve(ticket, home.model, home)
    if ticket.state == "review":
        question = "What should I ask the reviewer to confirm before I decide?"
    elif event and event.kind == "comment":
        question = "How can I check whether the comment resolves the issue or asks for a decision?"
    elif event:
        question = "Given the last update, what evidence would confirm this is resolved?"
    else:
        question = "What would show this is clear, and who could confirm it?"

    # Deliberately show only a newly verified, bounded question context.
    # No transcript, comment body or automatic model request crosses over.
    def fill(panel, _field):
        Session(home, home.view, reading, panel, initial=question)

    home.form("Ask Francis", None, fill)


def open_note(home, view, key, ref, *, event=None, automatic=False):
    """The selected comparison may concern a different item than Focus."""
    if home.closed or home.dialog or home.view is not view or home.scope != view["scope"]:
        raise ValueError(core.STALE)
    if event is not None and (ref is not None or event.key != key):
        raise ValueError(core.STALE)
    ticket = (
        core.Reading.milestone(home.model, view, event, automatic=automatic)
        if event is not None
        else core.Reading.open(home.model, view, key, ref)
        if ref is not None
        else core.Reading.work(home.model, view, key)
    )

    def fill(panel, _field):
        Session(home, view, ticket, panel)

    home.form("Ask Francis", None, fill)


class Session:
    def __init__(self, home, view, ticket, panel, *, initial=None):
        self.home, self.view, self.reading = home, view, ticket
        self.modal, self.tab, self.selected = home.dialog, home.tab, home.selected
        self.timer = 0
        self.job = self.result = None
        self.consent = None
        self.extra = None
        self.checking = False
        self.closed = False
        self.recheck = time.monotonic() + 1.5
        self.modal.connect("destroy", self.close)
        self.modal.set_default_size(568, -1)
        item = view["items"][ticket.plan.key]
        local = " ".join(item["title"].split())
        self.workspace = txt(panel, view["name"] + "    /    PRIVATE QUESTION", "kicker", limit=54)
        self.heading = txt(panel, local[:97] + "…" if len(local) > 98 else local, "sub", limit=54)
        self.preview = None
        self.links = ()
        # An already running desktop can load this panel before the new core.
        # Only offer the additional path if both halves are available.
        if hasattr(ticket, "attach"):
            try:
                self.links = home.model.guidance(view, ticket.plan.key).linked
            except (KeyError, ValueError, RuntimeError, TypeError, OSError):
                pass
        self.bar = box(panel, gap=8)
        self.scroll = pack(panel, Gtk.ScrolledWindow(), True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_min_content_height(262)
        self.body = box(v=True, gap=10)
        self.body.set_margin_end(14)
        self.scroll.add(self.body)
        self.question = pack(panel, Gtk.Entry())
        self.question.set_max_length(core.LIMIT)
        self.question.set_text(core.DEFAULT if ticket.ref else "What should I verify first on this item?")
        if ticket.event:
            self.question.set_text("What should I check next given this milestone and the current status?")
        if initial:
            self.question.set_text(initial)
        self.initial = self.question.get_text()
        self.sent = None
        self.question.set_position(0)
        self.question.connect("changed", self.changed)
        self.status = txt(panel, "", "meta", limit=60)
        self.actions = box(panel, gap=8)
        self.send = btn(self.actions, "Ask on DGX", self.ask, "strong")
        if getattr(core, "SUPPORTS_SECOND_READING", False):
            self.extra = btn(self.actions, "Ask with review", self.preview_review)
            self.extra.set_no_show_all(True)
            self.extra.set_tooltip_text("Preview a second local reading of the draft before it appears.")
        self.stop = btn(self.actions, "Stop", self.cancel)
        self.inspect = btn(self.actions, "Inspect scenario", self.scenario)
        self.shadow = btn(self.actions, "Review decision", self.decision, "minimal")
        for action in (self.stop, self.inspect, self.shadow):
            action.set_no_show_all(True)
        self.send.set_tooltip_text(
            "Run one local review with the details shown above. Your conversation stays separate."
        )
        self.source()
        self.timer = GLib.timeout_add(120, self.tick)

    def clear(self):
        for group in (self.body, self.bar):
            for child in group.get_children():
                child.destroy()
        self.scroll.get_vadjustment().set_value(0)

    def retire(self):
        if not self.closed:
            h = self.home
            # A stale answer and all its attached context must disappear. Leave
            # only an unsent edit for its author while still on the same item.
            draft = self.question.get_text()
            if (
                draft.strip()
                and draft != self.initial
                and self.job is None
                and self.result is None
                and not h.closed
                and h.dialog is self.modal
                and h.view is self.view
                and h.scope == self.reading.plan.scope
                and h.selected == self.selected
                and not core.hive.STOP.exists()
            ):
                self.close()
                for widget in (self.workspace, self.heading, self.bar, self.scroll, self.actions):
                    widget.destroy()
                self.question.set_sensitive(True)
                self.question.set_editable(False)
                self.question.get_accessible().set_name("Unsent question")
                self.status.set_text(
                    "The source changed or expired. Copy your draft before closing, then refresh. No further request can run here."
                )
                return False
            self.modal.destroy()
            if not self.home.closed:
                self.home.footer.set_text(core.STALE)
        return False

    def editable(self):
        return not self.closed and self.consent is None and not self.job and not self.result and self.current()

    def choose(self, index):
        if not self.editable() or self.reading.ref or not 0 <= index < len(self.links):
            return
        try:
            model = self.home.model
            self.preview = self.reading.attach(model, self.links[index])
            # Disambiguate equally distant prerequisites in the owner-only
            # preview. The title stays out of the reading and its prompt.
            row = model.inspect_guidance(self.view, self.reading.plan.key, self.preview.ref)
            title = " ".join(self.view["items"][row["case_id"]]["title"].split())
        except (KeyError, ValueError, RuntimeError, TypeError, OSError):
            self.retire()
            return
        self.clear()
        self.send.set_sensitive(False)
        if self.extra:
            self.extra.hide()
        self.status.set_text("Preview only. Choose one principle for this question, then review it before asking.")
        bar = self.bar
        txt(bar, f"{index + 1} of {len(self.links)}", "meta", True)
        if len(self.links) > 1:
            btn(bar, "Previous", lambda: self.choose(index - 1)).set_sensitive(index > 0)
            btn(bar, "Next", lambda: self.choose(index + 1)).set_sensitive(index + 1 < len(self.links))
        btn(bar, "Back", lambda: self.select(False))
        btn(bar, "Use this guidance", lambda: self.select(True), "strong")
        ref = self.preview.ref
        txt(self.body, ref.relation.upper() + "    /    " + ref.date.upper(), "kicker")
        if ref.distance:
            txt(self.body, title[:97] + "…" if len(title) > 98 else title, "sub", limit=54)
        txt(self.body, self.preview.principle, "body", limit=55)
        rule(self.body)
        txt(
            self.body,
            "Only this principle and its relationship to the current item will be added. The original decision and its reasons stay private.",
            "meta",
            limit=55,
        )
        self.bar.show_all()
        self.body.show_all()

    def select(self, use):
        if self.preview is None or not self.editable():
            return
        if use:
            self.reading = self.preview
        self.preview = None
        self.source()

    def detach(self):
        if not self.editable() or self.preview or not self.reading.ref:
            return
        try:
            self.reading = self.reading.detach(self.home.model)
        except (KeyError, ValueError, RuntimeError, TypeError, OSError):
            self.retire()
            return
        self.source()

    def follow_up(self):
        if self.closed or self.job or not self.result or not self.sent or not self.current():
            return
        try:
            self.reading = self.reading.continue_from(self.home.model, self.sent, self.result)
        except (KeyError, ValueError, RuntimeError, TypeError, OSError):
            self.retire()
            return
        self.result = self.sent = None
        self.inspect.hide()
        self.shadow.hide()
        self.send.set_label("Ask on DGX")
        self.send.get_accessible().set_name("Ask on DGX")
        self.initial = ""
        self.question.set_text("")
        self.source()
        self.question.grab_focus()

    def remove_context(self):
        if not self.editable() or self.preview or not self.reading.previous:
            return
        self.reading = self.reading.without_context()
        self.source()
        self.question.grab_focus()

    def show_previous(self):
        pair = self.reading.exchange()
        txt(self.body, "YOUR LAST QUESTION", "kicker")
        txt(self.body, pair["question"], limit=53)
        txt(self.body, "FRANCIS    /    PREVIOUS SUGGESTION", "kicker")
        txt(self.body, pair["suggestion"], limit=53)
        txt(self.body, "This may quote earlier guidance. Only this exchange is included.", "meta", limit=54)
        rule(self.body)

    def source(self):
        self.clear()
        r = self.reading
        self.question.get_accessible().set_name(
            "Question about this milestone"
            if r.event
            else "Question about this guidance"
            if r.ref
            else "Question about this item"
        )
        self.question.set_placeholder_text(
            "Ask about this milestone"
            if r.event
            else "Ask how this advice applies to the selected work"
            if r.ref
            else "Ask about this item"
        )
        self.send.set_sensitive(bool(self.question.get_text().strip()))
        if self.extra:
            self.extra.set_sensitive(self.send.get_sensitive())
            self.extra.show()
        parts = "your question and the facts shown"
        if r.event:
            parts += ", including the dated milestone and counts"
        if r.ref:
            parts += ", plus this principle and its link"
        self.notice = (
            "Local Bolt gets "
            + parts
            + ". "
            + ("No task title, chat or actions." if r.ref else "No saved guidance, task title, chat or actions.")
        )
        self.status.set_text(self.notice)
        if getattr(r, "previous", None):
            txt(self.bar, "One exchange    ·    Private", "meta", True)
            btn(self.bar, "Remove context", self.remove_context)
            self.bar.show_all()
            self.show_previous()
            self.question.set_placeholder_text("Clarify what happened or ask a follow-up")
            self.status.set_text(
                "The next local question includes the exchange and facts shown. No saved notes or chat are added."
            )
        elif self.links:
            txt(self.bar, "For this question only" if r.ref else "Optional context", "meta", True)
            if r.ref:
                btn(self.bar, "Remove guidance", self.detach)
            else:
                btn(self.bar, "Add saved guidance", lambda: self.choose(0))
            self.bar.show_all()
        if r.ref is not None:
            txt(
                self.body,
                "SAVED GUIDANCE    /    " + r.ref.relation.upper() + "    /    " + r.ref.date.upper(),
                "kicker",
                limit=55,
            )
            txt(self.body, r.principle, "body", limit=55)
            rule(self.body)
        if r.event:
            d = core.recap.describe(r.event, r.impact, dict(r.categories)["status"])
            txt(self.body, "MILESTONE    /    " + d["date"], "kicker")
            txt(self.body, d["label"] + "    ·    " + d["detail"], "body", limit=55)
            txt(self.body, core.recap.CONTEXT[d["relevance"]], "meta", limit=55)
            txt(
                self.body,
                f"{r.impact[0]} open downstream    ·    {r.impact[1]} with just this prerequisite left",
                "meta",
                limit=55,
            )
            rule(self.body)
        txt(self.body, "CURRENT ITEM" if r.ref else "CURRENT ITEM    /    WORK ONLY", "kicker")
        f = dict(r.categories)
        timing = {"within": "within 30 days", "unknown": "unknown", "later": "30 days or later", "overdue": "overdue"}
        txt(
            self.body,
            "Status · " + f["status"] + "      Owner · " + f["owner"] + "      Due · " + timing[f["timing"]],
            "body",
            limit=55,
        )
        txt(
            self.body,
            "Prerequisites · " + f["prerequisites"] + "      Follow-ups this could release · " + f["follow_ups"],
            "body",
            limit=55,
        )
        self.body.show_all()

    def valid(self):
        h = self.home
        return (
            not self.closed
            and not h.closed
            and h.dialog is self.modal
            and h.view is self.view
            and h.scope == self.reading.plan.scope
            and h.tab == self.tab
            and h.selected == self.selected
            and not core.hive.STOP.exists()
            and time.monotonic() < self.reading.plan.deadline
        )

    def enabled(self):
        c = self.home.center
        return c is None or (c.active() and not c.engine.error and not c.sending and c.card_cancel is None)

    def current(self):
        try:
            if self.valid():
                (self.preview or self.reading).current(self.home.model)
                return True
        except (KeyError, ValueError, RuntimeError, TypeError, OSError):
            pass
        return self.retire()

    def changed(self, *_):
        if self.closed or self.job or self.preview:
            return
        if self.consent is not None:
            self.back()
            return
        if self.result:
            self.reset()
            return
        self.send.set_sensitive(bool(self.question.get_text().strip()))
        if self.extra:
            self.extra.set_sensitive(self.send.get_sensitive())

    def preview_review(self):
        if not self.extra or self.preview or not self.editable():
            return
        q = self.question.get_text().strip()
        if not core._text(q, core.LIMIT):
            self.status.set_text("Use a plain text question up to 512 characters.")
            return
        self.consent = selection = (self.reading, q)
        self.clear()
        self.extra.hide()
        self.send.hide()
        self.question.set_sensitive(False)
        txt(self.bar, "SECOND READING    /    THIS QUESTION", "kicker", True, 28)
        btn(self.bar, "Back", self.back)

        def submit():
            if self.consent is not selection or not self.current():
                return
            if self.reading is not selection[0] or self.question.get_text().strip() != selection[1]:
                self.back()
                return
            self.back()
            self.ask(challenge=True)

        btn(self.bar, "Ask and review", submit, "strong")
        txt(
            self.body,
            "Up to two local calls. Nemotron writes the draft, then checks it in a fresh conversation. A flagged draft stays hidden.",
            limit=54,
        )
        if getattr(self.reading, "previous", None):
            self.show_previous()
        if self.reading.ref:
            txt(self.body, "SAVED GUIDANCE    /    " + self.reading.ref.relation.upper(), "kicker", limit=50)
            txt(self.body, self.reading.principle, limit=53)
        if len(q) > 48:
            txt(self.body, "YOUR QUESTION", "kicker")
            txt(self.body, q, limit=52)
        facts = dict(self.reading.categories)
        period = {"within": "within 30 days", "later": "30 days or later", "unknown": "unknown", "overdue": "overdue"}
        txt(
            self.body,
            "Status · "
            + facts["status"]
            + "    /    Owner · "
            + facts["owner"]
            + "    /    Due · "
            + period[facts["timing"]],
            "meta",
            limit=55,
        )
        txt(
            self.body,
            "Prerequisites · " + facts["prerequisites"] + "    /    Follow-ups · " + facts["follow_ups"],
            "meta",
            limit=55,
        )
        if self.reading.event:
            event = self.reading.milestone_facts()
            txt(self.body, event["date"] + "    /    " + event["label"] + "    ·    " + event["detail"], limit=53)
            txt(self.body, core.recap.CONTEXT[event["relevance"]], "meta", limit=55)
            txt(
                self.body,
                f"{self.reading.impact[0]} open downstream    ·    {self.reading.impact[1]} waiting on this alone",
                "meta",
                limit=55,
            )
        self.status.set_text(
            "Both calls include the previous exchange, your next question and the facts shown. The second adds the draft."
            if getattr(self.reading, "previous", None)
            else "Both calls use your question and the details above. The second adds the draft. No chat history, task titles, handoff reports or tools are added."
        )
        self.bar.show_all()
        self.body.show_all()

    def back(self):
        if self.closed or self.job or self.consent is None:
            return
        self.consent = None
        self.question.set_sensitive(True)
        self.send.show()
        self.source()

    def reset(self):
        self.initial = self.sent or self.initial
        self.result = self.sent = None
        if getattr(self.reading, "previous", None):
            self.reading = self.reading.without_context()
        self.inspect.hide()
        self.shadow.hide()
        if self.reading.ref and hasattr(self.reading, "detach"):
            self.detach()
            if self.closed:
                return
        else:
            self.source()
        self.send.set_label("Ask on DGX")
        self.send.get_accessible().set_name("Ask on DGX")

    def ask(self, *, challenge=False):
        if self.closed or self.job or self.preview or self.consent is not None or not self.current():
            return
        if self.result:
            self.reset()
            if self.closed:
                return
            self.question.grab_focus()
            self.question.select_region(0, -1)
            return
        if not self.enabled():
            self.status.set_text("Francis is paused or busy. Finish the current request or resume Francis first.")
            return
        q = self.question.get_text().strip()
        if not core._text(q, core.LIMIT):
            self.status.set_text("Use a plain text question up to 512 characters.")
            return
        self.initial = self.question.get_text()
        self.sent = q
        self.checking = challenge
        self.job = (
            core.Job(self.home.model, self.reading, q, challenge=True)
            if challenge
            else core.Job(self.home.model, self.reading, q)
        )
        if self.extra:
            self.extra.hide()
        self.bar.set_sensitive(False)
        self.question.set_sensitive(False)
        self.send.hide()
        self.stop.show()
        self.status.set_text(
            "Drafting and reviewing on this DGX…"
            if challenge
            else "Checking this item and asking Nemotron on this DGX…"
        )
        try:
            self.job.start()
        except RuntimeError:
            self.finish("Could not start the local check.")

    def cancel(self):
        if self.job:
            self.job.cancel.set()
            self.stop.set_sensitive(False)
            self.status.set_text("Stopping the local review…")

    def close(self, *_):
        self.closed = True
        self.sent = None
        self.initial = ""
        if self.job:
            self.job.cancel.set()
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = 0
        self.links = ()
        self.preview = self.result = self.reading = self.job = self.consent = None

    def tick(self):
        if self.closed:
            return False
        if not self.valid() or time.monotonic() >= self.recheck:
            if not self.current():
                return False
            self.recheck = time.monotonic() + 1.5
        if self.job:
            if not self.enabled():
                self.cancel()
            if self.job.done.is_set():
                if not self.current():
                    return False
                if self.job.cancel.is_set():
                    self.finish("Stopped. Your question is still here.")
                else:
                    self.finish(self.job.answer)
        return not self.closed

    def finish(self, answer):
        self.job = None
        self.stop.hide()
        self.stop.set_sensitive(True)
        self.question.set_sensitive(True)
        self.bar.set_sensitive(True)
        self.send.show()
        held = getattr(answer, "withheld", "")
        reviewed = getattr(answer, "reviewed", False)
        if type(answer) is core.Answer and (
            (self.checking and not reviewed and not held)
            or (held and (answer.suggestion or held not in core.second.REASONS))
        ):
            answer = core.INVALID
        self.checking = False
        if type(answer) is not core.Answer:
            if self.extra:
                self.extra.show()
            if self.reading.ref and hasattr(self.reading, "detach"):
                self.detach()
                if self.closed:
                    return
                answer += " Guidance removed. Select it again to include it."
            self.status.set_text(answer)
            return
        if getattr(self.reading, "previous", None):
            self.reading = self.reading.without_context()
        if self.extra:
            self.extra.hide()
        self.result = answer
        finding = answer.finding
        self.clear()
        if getattr(answer, "observation", ""):
            txt(self.body, answer.observation, "ice", limit=55)
        if held:
            txt(self.body, "Draft withheld", "sub")
            txt(
                self.body,
                "Second reading flagged a conflict." if reviewed else "A local rule flagged this draft.",
                "warn",
                limit=52,
            )
            txt(self.body, core.second.REASONS[held], "body", limit=54)
        else:
            txt(self.body, "FRANCIS    /    SUGGESTION", "kicker")
            txt(self.body, answer.suggestion, "body", limit=54)
            if reviewed:
                txt(
                    self.body,
                    "Second reading    ·    Nemotron flagged no conflict. Verify the evidence before deciding.",
                    "ice",
                    limit=54,
                )

        # Show a short source close to the inference, without displacing
        # the independent finding behind a long principle.
        def guidance():
            ref = self.reading.ref
            txt(self.body, "From your guidance    ·    " + ref.date + "    ·    " + ref.relation, "meta", limit=57)
            txt(self.body, self.reading.principle, "body", limit=55)

        short = len(self.reading.principle) <= 130 and "\n" not in self.reading.principle
        if self.reading.ref and short:
            guidance()
        rule(self.body)
        txt(self.body, "LOCAL CHECK    /    " + datetime.now().strftime("%b %-d  ·  %H:%M").upper(), "kicker")
        for line in finding.lines:
            txt(self.body, line, "body", limit=55)
        if answer.uncertain:
            txt(self.body, "The independent review found missing evidence.", "warn", limit=55)
        if self.reading.event:
            event = self.reading.event
            txt(
                self.body,
                event.label + "    ·    " + datetime.fromtimestamp(event.stamp).strftime("%b %-d, %Y"),
                "meta",
                limit=57,
            )
        if self.reading.ref and not short:
            guidance()
        self.question.set_position(0)
        self.body.show_all()
        self.status.set_text("Private to this view. No decision, assignment or chat message was saved.")
        if not held and getattr(answer, "binding", "") and self.sent and getattr(core, "SUPPORTS_FOLLOW_UP", False):
            txt(self.bar, "Continue with this answer only", "meta", True, limit=38)
            follow = btn(self.bar, "Follow up", self.follow_up, "strong")
            follow.set_tooltip_text("Preview this question and answer. No saved guidance is attached again.")
            self.bar.show_all()
        self.send.set_label("New question")
        self.send.get_accessible().set_name("New question")
        h = self.home
        if (finding.completed or finding.covering) and not (h.assume or h.covering):
            self.inspect.show()
        self.shadow.show()
        # Publish the answer and its source together, even when the adapter took
        # longer than a layout cycle or the preceding preview was scrolled.
        self.modal.check_resize()
        self.scroll.get_vadjustment().set_value(0)

    def scenario(self):
        if not self.result or not self.current():
            return
        h = self.home
        if h.assume or h.covering:
            return
        finding = self.result.finding
        self.modal.destroy()
        h.guard(lambda: finding.preview(h, self.view))

    def decision(self):
        if not self.result or not self.current():
            return
        h, key = self.home, self.reading.plan.key
        saved = None
        if (
            not getattr(self.result, "withheld", "")
            and self.sent
            and getattr(self.result, "binding", "")
            and hasattr(core, "ReviewedQuestion")
        ):
            saved = core.ReviewedQuestion(self.reading, self.sent, self.result)
            try:
                saved.validate(h.model, self.view)
            except _CHANGED:
                self.retire()
                return
        path = None
        if self.tab == "focus":
            path = next(
                (
                    v
                    for w in h.body.get_children()
                    if (v := getattr(w, "_review_path", None)) and v.key == self.selected
                ),
                None,
            )
        self.modal.destroy()
        if h.closed or h.dialog or h.view is not self.view:
            return
        h.pick(key, "shadow")
        if (
            saved
            and h.view is self.view
            and h.tab == "shadow"
            and h.selected == key
            and h.scope == saved.reading.plan.scope
        ):
            _back_question(h, self.view, saved, self.tab, self.selected, path)


_CHANGED = (ValueError, KeyError, TypeError, AttributeError, RuntimeError, OSError, OverflowError)


def _back_question(h, view, saved, tab, selected, path):
    # Own the exchange only for the lifetime of this Shadow render. No labels,
    # tooltips, decision records or chat messages contain its private wording.
    bar = box(h.body, gap=8)
    h.body.reorder_child(bar, 0)
    timer = 0

    def drop(*_):
        nonlocal saved, path, timer
        saved = path = None
        if timer:
            GLib.source_remove(timer)
        timer = 0

    def dismiss(expired=False):
        drop()
        if bar.get_parent() is h.body:
            bar.destroy()
            if expired and not h.closed:
                h.footer.set_text("The private question changed or expired. Refresh to start again.")

    def valid():
        if not saved or h.closed or h.view is not view or bar.get_parent() is not h.body:
            return False
        p = saved.reading.plan
        if (
            h.scope != p.scope
            or h.tab != "shadow"
            or h.selected != p.key
            or core.hive.STOP.exists()
            or h.center
            and (not h.center.active() or h.center.engine.error)
        ):
            return False
        try:
            p._current()
        except _CHANGED:
            return False
        return True

    def expire():
        nonlocal timer
        if valid():
            return True
        timer = 0
        dismiss(True)
        return False

    def back():
        if h.dialog or saved is None:
            return
        if not valid():
            return dismiss(True)
        # Never redraw over a live editor, or use a list index after a change.
        try:
            saved.validate(h.model, view)
            if selected is not None and selected not in view["items"]:
                raise ValueError(core.STALE)
            original = saved
            previous = path
            if previous is not None:
                try:
                    index, count = previous.validate(h.model, view)
                except _CHANGED:
                    previous = None
            if not valid():
                return dismiss(True)
            dismiss()
            h.selected, h.tab = selected, tab
            if not h.guard(h.draw):
                h.unavailable()
                return
            if h.closed or h.dialog or h.view is not view or h.selected != selected or h.tab != tab:
                return
            original.validate(h.model, view)
            if previous is not None and previous.current():
                from francis_recap_view import _review_bar

                _review_bar(h, view, previous, index, count)

            def restore(panel, _field):
                private = Session(h, view, original.reading, panel, initial=original.question)
                private.sent = original.question
                private.finish(original.answer)

            h.form("Ask Francis", None, restore)
        except _CHANGED:
            dismiss(True)
            if not h.closed:
                h.footer.set_text("The private question changed or expired. Refresh to start again.")

    btn(bar, "Back to question", back, "strong")
    txt(bar, "Saving the recommendation leaves your private exchange out.", "meta", True, limit=42)
    btn(bar, "End discussion", dismiss, "minimal")
    bar.connect("destroy", drop)
    bar.show_all()
    timer = GLib.timeout_add(400, expire)
