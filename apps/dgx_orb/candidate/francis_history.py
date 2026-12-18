"""Private, owner-operated local Reply history. No network or model route."""

import time

from gi.repository import Gtk, Gdk, GLib
from francis_home_view import STYLE, box, btn, txt, pack, rule
from orb_message_bubble import _human_event

CSS = (
    STYLE
    + b"""
#fr-form.history viewport {background:#101318;}
#fr-form.history .exchange {background:#191f27;border:1px solid #28333e;border-radius:12px;padding:16px;}
#fr-form.history .human {background:#18232a;}
#fr-form.history .human label.kicker {color:#a2ccc9;}
#fr-form.history label.reply {font-size:16px;color:#edf0f4;}
#fr-form.history label.status {color:#afc8d6;}
#fr-form.history button:disabled label {color:#7c858d;}
"""
)


class PendingWriter(RuntimeError):
    pass


def remove_local(store, shown):
    # An older Hermes worker could reuse a deleted id. Wait until the
    # message writer has loaded the same version of the local store.
    from francis_resident import _workers

    state = _workers()
    if state["count"] != 1 or state["files"] != "installed":
        raise PendingWriter()
    return store.forget_exchange(shown)


class History:
    def __init__(self, center):
        self.center = center
        self.store = center.store
        self.job = self.shown = None
        self.query = ""
        self.closed = self.removing = False
        self.confirm_at = None
        w = self.window = Gtk.Window(
            title="Local Reply history", modal=True, transient_for=center.bubble.window, destroy_with_parent=True
        )
        w.set_default_size(606, 560)
        w.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        w.set_name("fr-form")
        w.get_style_context().add_class("history")
        w.set_keep_above(True)
        self.css = Gtk.CssProvider()
        self.css.load_from_data(CSS)
        w.set_titlebar(Gtk.HeaderBar(title="Local Reply history", show_close_button=True))
        w.connect("delete-event", self.close_request)
        w.connect("key-press-event", self.key)
        w.connect("destroy", self.destroy)
        body = box(v=True, gap=13)
        body.set_border_width(20)
        w.add(body)
        row = box(body)
        self.entry = pack(row, Gtk.Entry(), True)
        self.entry.set_max_length(100)
        self.entry.set_placeholder_text("Search saved messages on this DGX")
        self.entry.get_accessible().set_name("Local message search")
        self.entry.connect("activate", lambda *_: self.read() if _human_event() else None)
        self.search = btn(row, "Search", self.read, "strong")
        self.latest = btn(row, "Latest", self.reset)
        self.count = txt(body, "", "meta")
        scroll = self.scroll = pack(body, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.messages = box(v=True)
        self.messages.set_margin_end(10)
        scroll.add(self.messages)
        self.status = txt(body, "", "meta status")
        row = self.normal = box(body)
        self.older = btn(row, "Older", lambda: self.read("older"))
        self.newer = btn(row, "Newer", lambda: self.read("newer"))
        box(row, grow=True)
        self.remove = btn(row, "Remove exchange", self.prepare, "danger")
        row = self.confirm = box(body)
        self.keep = btn(row, "Keep", self.cancel, "strong")
        box(row, grow=True)
        self.erase = btn(row, "Remove local copy", self.commit, "danger")
        rule(body)
        txt(
            body,
            "Reply history is shared across workspaces on this DGX. Removing an exchange here leaves Hermes, provider copies and saved memories unchanged.",
            "meta",
        )
        self.entry.connect("changed", self.sync)
        Gtk.StyleContext.add_provider_for_screen(w.get_screen(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        w.show_all()
        w.present()
        self.entry.grab_focus()
        self.read()

    def destroy(self, *_):
        self.closed = True
        if self.job is not None:
            self.job.cancel()
        self.shown = None
        self.query = ""
        self.center.history_panel = None
        Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), self.css)

    def close_request(self, *_):
        return self.removing

    def key(self, _w, event):
        if event.keyval != Gdk.KEY_Escape:
            return False
        if self.confirm_at is not None:
            self.cancel()
        elif not self.removing:
            self.window.destroy()
        return True

    def busy(self):
        c = self.center
        return c.stopping or c.closed or c.sending or c.bubble._pending is not None

    def sync(self, *_):
        if self.closed:
            return
        open_to_read = self.job is None and self.confirm_at is None
        valid = bool(open_to_read and self.shown and self.entry.get_text() == self.query)
        self.confirm.set_visible(self.confirm_at is not None)
        self.normal.set_visible(self.confirm_at is None)
        for w in (self.entry, self.latest, self.search):
            w.set_sensitive(open_to_read)
        self.older.set_sensitive(valid and self.shown.older)
        self.newer.set_sensitive(valid and self.shown.newer)
        self.remove.set_sensitive(valid and self.shown.removable and not self.busy())

    def clear(self):
        self.shown = None
        self.count.set_text("")
        for child in self.messages.get_children():
            child.destroy()

    def read(self, direction="latest", notice=""):
        if self.closed or self.job is not None or self.confirm_at is not None:
            return
        if direction != "latest" and (not self.shown or self.query != self.entry.get_text()):
            return
        anchor = self.shown.key if self.shown else None
        self.query = self.entry.get_text()
        self.clear()
        self.status.set_text("Reading local history…")
        self.job = self.center.worker.submit(self.store.history, self.query, anchor=anchor, direction=direction)
        self.sync()
        GLib.timeout_add(35, self.finish, notice)

    def finish(self, notice):
        if self.closed:
            return False
        if not self.job.done():
            return True
        job, self.job = self.job, None
        deleting, self.removing = self.removing, False
        try:
            result = job.result()
        except PendingWriter:
            self.clear()
            self.status.set_text("The Francis message worker is updating or unavailable. Refresh when it is ready.")
            self.sync()
            return False
        except Exception:
            self.clear()
            self.status.set_text("Could not verify local history. Choose Latest to refresh.")
            self.sync()
            return False
        if deleting:
            self.center.bubble._remove_saved(result)
            self.read(notice="Removed from local Reply history.")
            return False
        self.shown = result
        if result is None:
            self.status.set_text(notice)
            txt(self.messages, "No matching messages." if self.query.strip() else "No saved messages.", "body")
        else:
            self.count.set_text(
                f"{result.stored:,} of {result.capacity:,} message slots used   ·   "
                + ("Search results" if self.query.strip() else "Saved conversations")
            )
            for author, text, state, visit in result.messages:
                card = box(self.messages, v=True, gap=7, cls="exchange human" if author == "You" else "exchange")
                txt(card, author.upper(), "kicker")
                txt(card, text, "reply", limit=60)
                if visit:
                    txt(card, visit, "warn" if "unconfirmed" in visit else "status")
                if state == "unconfirmed":
                    txt(card, "No confirmed answer for this message.", "warn")
            if not result.removable or self.busy():
                notice = "An exchange is still active. Refresh when it has finished."
            self.status.set_text(notice)
        self.messages.show_all()
        self.scroll.get_vadjustment().set_value(0)
        self.sync()
        return False

    def reset(self):
        self.entry.set_text("")
        self.read()

    def prepare(self):
        if (
            not self.shown
            or not self.shown.removable
            or self.busy()
            or self.job is not None
            or self.entry.get_text() != self.query
            or self.confirm_at is not None
        ):
            return
        self.confirm_at = time.monotonic()
        self.status.set_text("Remove this entire exchange from local history? This cannot be undone.")
        self.sync()
        self.keep.grab_focus()

    def cancel(self):
        if self.removing:
            return
        self.confirm_at = None
        self.status.set_text("Kept on this DGX.")
        self.sync()

    def commit(self):
        if (
            self.closed
            or self.job is not None
            or not self.shown
            or self.busy()
            or self.confirm_at is None
            or self.query != self.entry.get_text()
        ):
            return
        elapsed = time.monotonic() - self.confirm_at
        if elapsed < 0.45:
            return  # never accept the second half of a double-click
        if elapsed > 60:
            self.cancel()
            return
        shown = self.shown
        self.confirm_at = None
        self.removing = True
        self.clear()
        self.status.set_text("Checking the saved exchange…")
        self.job = self.center.worker.submit(remove_local, self.store, shown)
        self.sync()
        GLib.timeout_add(35, self.finish, "")
