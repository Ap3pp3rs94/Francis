"""Owner-selected, workspace-only conversation in the native Francis Home."""

from datetime import datetime
import time
from francis_home_view import Gtk, Gdk, GLib, btn, box, pack, txt, rule, style, _human_event
import francis_room as core

STYLE = b"""
#fr-form .room-paper, #fr-form .room-paper viewport {background:#101318;}
#fr-form .room-turn {border:1px solid #29333e;border-radius:14px;padding:14px 17px;background:#171d24;}
#fr-form .room-turn label {font-size:15px;}
#fr-form .room-turn label.kicker {font-size:12px;}
#fr-form .room-turn label.meta {font-size:13px;}
#fr-form label.room-title {font-size:23px;letter-spacing:-0.35px;font-weight:500;}
#fr-form .room-turn label.quote {color:#b0cfe0;}
#fr-form .room-turn button label {font-size:13px;}
#fr-form .room-turn button {min-height:18px;padding:4px 10px;}
#fr-form label.saved {color:#9cdac7;font-size:13px;}
#fr-form .room-paper scrollbar slider {background:#414e5b;border-radius:10px;}
#fr-form .room-paper scrollbar trough {background:#101318;}
#fr-form entry {border:1px solid #3a4e5d;border-radius:9px;}
#fr-form entry:focus {border-color:#95c7dc;}
"""


def open_chat(h):
    if h.closed:
        return
    if h.dialog:
        h.dialog.present()
        return
    if h.view is None or h.scope != h.view["scope"]:
        raise ValueError(core.STALE)
    scope, name = h.scope, h.view["name"]
    rows, token = core.read(h.model, scope, name)
    h.stop_summary()
    modal = h.dialog = Gtk.Window(title="Workspace chat", transient_for=h.window, modal=True)
    modal.set_destroy_with_parent(True)
    try:
        room = Room(h, modal, rows, token)
        h.room = room
        modal.show_all()
        room.display()
        modal.present()
        room.input.grab_focus()
    except Exception:
        modal.destroy()
        h.dialog = None
        raise ValueError("Workspace chat could not open.") from None


class Room:
    def __init__(self, h, win, rows, token):
        self.home, self.view, self.win = h, h.view, win
        self.scope, self.name = h.scope, self.view["name"]
        self.token, self.rows = token, rows
        self.turns = ()
        self.library = False
        self.confirm = None
        self.closed = self.dirty = False
        self.job = None
        self.next = 0.0
        self.timer = 0
        self.waiting = False
        self.provider = Gtk.CssProvider()
        self.provider.load_from_data(STYLE)
        Gtk.StyleContext.add_provider_for_screen(
            win.get_screen(), self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
        win.connect("destroy", self.close)
        win.connect("key-press-event", self.key)
        win.set_name("fr-form")
        win.set_default_size(638, 594)
        win.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        win.set_titlebar(Gtk.HeaderBar(title="Workspace chat", show_close_button=True))
        main = box(v=True, gap=12)
        main.set_border_width(21)
        win.add(main)
        header = box(main, gap=9)
        title = box(header, True, 4, True)
        txt(title, "FRANCIS    /    LOCAL  ·  DGX", "kicker")
        txt(title, self.name, "room-title", limit=24)
        self.fresh = btn(header, "Start fresh", lambda: self.offer("fresh"))
        self.swap = btn(header, "Saved", self.toggle)
        for w in (self.fresh, self.swap):
            w.set_valign(Gtk.Align.CENTER)
        self.explainer = txt(main, "", "meta", limit=70)
        rule(main)
        self.scroll = pack(main, style(Gtk.ScrolledWindow(), "room-paper"), True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_min_content_height(140)
        self.body = box(v=True, gap=12)
        self.body.set_margin_end(12)
        self.scroll.add(self.body)
        self.notice = txt(main, "", "meta", limit=72)
        self.confirm_box = box(main)
        self.confirm_box.set_no_show_all(True)
        self.confirm_box.hide()
        self.dismiss = btn(self.confirm_box, "Cancel", self.back)
        self.accept = btn(self.confirm_box, "Confirm", self.apply, "danger")
        self.composer = box(main, gap=9)
        self.input = pack(self.composer, Gtk.Entry(), True)
        self.input.set_input_hints(Gtk.InputHints.NO_SPELLCHECK | Gtk.InputHints.NO_EMOJI)
        self.input.set_max_length(core.QUESTION)
        self.input.set_placeholder_text("Ask Francis in this workspace")
        self.input.get_accessible().set_name("Workspace message")
        self.input.connect("changed", self.changed)
        self.input.connect("activate", lambda *_: self.ask() if _human_event() else None)
        self.send = btn(self.composer, "Ask on DGX", self.ask, "strong")
        self.stop = btn(self.composer, "Stop", self.cancel)
        self.stop.set_no_show_all(True)
        self.stop.hide()
        self.timer = GLib.timeout_add(120, self.tick)

    def key(self, w, e):
        if e.keyval == Gdk.KEY_Escape:
            if self.confirm:
                self.back()
            elif self.job:
                self.cancel()
            elif self.library:
                self.toggle()
            else:
                self.win.destroy()
            return True
        return False

    def close(self, *_):
        if self.closed:
            return
        self.closed = True
        if self.job:
            self.job.cancel.set()
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = 0
        Gtk.StyleContext.remove_provider_for_screen(self.win.get_screen(), self.provider)
        self.rows = self.turns = ()
        self.confirm = self.job = None
        h = self.home
        if h.dialog is self.win:
            h.dialog = None
        if getattr(h, "room", None) is self:
            h.room = None
        if self.dirty and not h.closed and h.tab == "spark" and h.view is self.view:
            # Recheck eligibility for removing an empty business.
            def later():
                if not h.closed and not h.dialog and h.view is self.view and h.tab == "spark":
                    h.reload()
                return False

            GLib.idle_add(later)

    def active(self):
        c = self.home.center
        return not core.counsel.hive.STOP.exists() and (
            c is None or (c.active() and not c.engine.error and not c.sending and c.card_cancel is None)
        )

    def current(self, full=True):
        h = self.home
        if self.closed:
            return False
        try:
            if (
                not h.closed
                and h.view is self.view
                and h.dialog is self.win
                and h.scope == self.scope
                and self.view["name"] == self.name
                and self.view["scope"] == self.scope
                and (not full or core.token_now(h.model, self.scope, self.name) == self.token)
            ):
                if self.waiting and full:
                    self.waiting = False
                    self.body.show()
                    self.controls()
                    if not self.confirm:
                        self.changed()
                return not self.waiting
        except (KeyError, ValueError, RuntimeError, OSError) as exc:
            if isinstance(exc.__context__, BlockingIOError):
                # A short write lock is not a workspace switch. Hide the prior
                # text and preserve the draft until a fresh check succeeds.
                self.waiting = True
                if self.job:
                    self.cancel()
                self.body.hide()
                self.confirm = None
                self.confirm_box.hide()
                self.notice.set_text("Checking workspace storage…")
                self.next = 0
                return False
        self.win.destroy()
        if not h.closed:
            h.footer.set_text(core.STALE)
        return False

    def tick(self):
        due = time.monotonic() >= self.next
        if not self.current(due):
            return not self.closed
        if due:
            self.next = time.monotonic() + 1.5
        if self.job:
            if not self.active():
                self.cancel()
            if self.job.done.is_set():
                if not self.current():
                    return not self.closed
                job, self.job = self.job, None
                if job.cancel.is_set():
                    self.display("Stopped. Your question is still here.")
                elif type(job.answer) is core.Turn and job.answer.scope == self.scope:
                    self.turns += (job.answer,)
                    self.input.set_text("")
                    self.display()
                else:
                    self.display(job.answer if type(job.answer) is str else core.NO_ANSWER)
                self.input.grab_focus()
        return not self.closed

    def changed(self, *_):
        if self.closed or self.job or self.confirm or self.library:
            return
        question = self.input.get_text().strip()
        allowed = bool(question) and len(self.turns) < 24
        self.send.set_sensitive(allowed)
        try:
            count = len(core.context(self.scope, self.turns, question or "?"))
        except ValueError:
            self.send.set_sensitive(False)
            self.notice.set_text(core.EMPTY)
            return
        if len(self.turns) >= 24:
            label = "Save what matters, then start fresh to continue."
        elif count:
            label = (
                f"Includes the last {count} exchange"
                + ("s" if count != 1 else "")
                + " shown in Chat. No desktop actions."
            )
        else:
            label = "Only this question goes to local Nemotron. No desktop actions."
        self.notice.set_text(label)

    def interaction(self):
        return not self.closed and not self.job and not self.confirm and self.current()

    def ask(self):
        if self.library or not self.interaction() or len(self.turns) >= 24:
            return
        if not self.active():
            self.notice.set_text("Francis is paused or busy. Resume or finish the other request first.")
            return
        q = self.input.get_text().strip()
        if not core._text(q, core.QUESTION):
            self.notice.set_text(core.EMPTY)
            return
        self.job = core.Job(self.home.model, self.scope, self.name, self.token, self.turns, q)
        self.controls()
        self.notice.set_text("Francis is thinking on this DGX…")
        try:
            self.job.start()
        except RuntimeError:
            self.job = None
            self.display(core.OFFLINE)

    def cancel(self):
        if not self.job:
            return
        self.job.cancel.set()
        self.stop.set_sensitive(False)
        self.notice.set_text("Stopping…")

    def toggle(self):
        if not self.interaction():
            return
        self.library = not self.library
        self.display()
        if not self.library:
            self.input.grab_focus()

    def use(self, t):
        if not self.library or not self.interaction() or t not in self.rows:
            return
        if len(self.turns) >= 24:
            self.notice.set_text("Return to Chat and start fresh to continue.")
            return
        self.turns = tuple(x for x in self.turns if x.id != t.id) + (t,)
        self.library = False
        self.display("Added to this conversation. It can inform your next question.")
        self.input.grab_focus()

    def save(self, t):
        if self.library or not self.interaction() or t not in self.turns or t in self.rows:
            return
        try:
            self.token = core.commit(self.home.model, self.scope, self.name, self.token, t)
            self.rows += (t,)
            self.dirty = True
            self.display("Saved this question and answer in " + self.name + ".")
        except (ValueError, OSError) as e:
            if self.current():
                self.notice.set_text(core.FULL if str(e) == core.FULL else "The exchange could not be saved.")

    def offer(self, kind, turn=None):
        if not self.interaction():
            return
        if kind == "single" and (not self.library or turn not in self.rows):
            return
        self.confirm = (kind, turn)
        if kind == "fresh":
            label = "Start fresh"
            note = "Clear this temporary conversation? Saved exchanges and your draft stay here."
        else:
            label = "Forget exchange" if kind == "single" else "Forget all saved"
            note = (
                "Remove this saved exchange? Other saved answers may still quote it."
                if kind == "single"
                else "Remove all saved exchanges in " + self.name + "?"
            )
            note += " This also clears the temporary conversation."
        self.notice.set_text(note)
        self.accept.set_label(label)
        self.accept.get_accessible().set_name(label)
        self.controls()
        self.dismiss.grab_focus()

    def back(self):
        self.confirm = None
        self.display()

    def apply(self):
        if not self.confirm or self.job or not self.current():
            return
        kind, t = self.confirm
        if kind == "fresh":
            self.turns = ()
            self.back()
            return
        if not self.library or kind not in ("single", "all"):
            return
        uid = t.id if kind == "single" else None
        try:
            self.token = core.forget(self.home.model, self.scope, self.name, self.token, uid)
            self.rows = tuple(x for x in self.rows if uid and x.id != uid)
            self.turns = ()
            self.dirty = True
            self.confirm = None
            self.display("Removed from this workspace. The temporary conversation has been cleared.")
        except (ValueError, OSError):
            if self.current():
                self.back()
                self.notice.set_text("Could not verify removal. Please reopen Workspace chat.")

    def controls(self):
        allowed = not self.confirm and not self.job
        for w in (self.swap, self.body, self.input, self.fresh):
            w.set_sensitive(allowed)
        self.composer.set_visible(not self.library and not self.confirm)
        self.send.set_visible(not self.job)
        self.stop.set_visible(bool(self.job))
        self.stop.set_sensitive(bool(self.job and not self.job.cancel.is_set()))
        if self.confirm:
            for child in self.confirm_box.get_children():
                child.show_all()
        self.confirm_box.set_visible(bool(self.confirm))

    def display(self, feedback=None):
        for w in self.body.get_children():
            w.destroy()
        rows = self.rows if self.library else self.turns
        self.swap.set_label("Chat" if self.library else f"Saved  ·  {len(self.rows)}")
        self.swap.get_accessible().set_name("Chat" if self.library else "Saved exchanges")
        self.fresh.set_visible(bool(self.turns) and not self.library)
        self.explainer.set_text(
            "Choose an exchange to bring into Chat. Nothing here is included automatically."
            if self.library
            else "Separate from desktop Reply. Save individual exchanges to keep them here after closing."
        )
        if not rows:
            card = box(self.body, True, 10, cls="room-turn")
            txt(card, "SAVED" if self.library else "PRIVATE CONVERSATION", "kicker")
            txt(card, "No saved exchanges yet." if self.library else "What’s on your mind?", "sub")
            txt(
                card,
                "Choose Save exchange on a reply you want to keep."
                if self.library
                else "Work through an idea or a decision. Francis can follow up on what you say here without reading another conversation.",
                "body",
                limit=60,
            )
        for t in reversed(rows) if self.library else rows:
            card = box(self.body, True, 8, cls="room-turn")
            top = box(card, gap=8)
            txt(
                top,
                "YOU    /    " + datetime.fromtimestamp(t.when).strftime("%b %-d, %Y   ·   %-I:%M %p").upper(),
                "kicker",
                True,
            )
            if self.library:
                btn(top, "Use in chat", lambda t=t: self.use(t))
                btn(top, "Forget", lambda t=t: self.offer("single", t), "danger")
            elif t in self.rows:
                txt(top, "Saved here", "saved")
            else:
                btn(top, "Save exchange", lambda t=t: self.save(t))
            txt(card, t.question, "quote", limit=59).set_selectable(True)
            rule(card)
            txt(card, "FRANCIS", "kicker")
            txt(card, t.answer, "body", limit=59).set_selectable(True)
        if self.library and rows:
            btn(box(self.body), "Forget all in this workspace", lambda: self.offer("all"), "danger")
        self.body.show_all()
        self.controls()
        if self.library:
            self.notice.set_text("Saved on this DGX only. Forget removes the local record.")
        else:
            self.changed()
        if feedback:
            self.notice.set_text(feedback)

        def position():
            if not self.closed:
                bar = self.scroll.get_vadjustment()
                bar.set_value(0 if self.library else max(0, bar.get_upper() - bar.get_page_size()))
            return False

        GLib.idle_add(position)
