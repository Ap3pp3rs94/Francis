"""Small GTK conversation surface for the existing Francis Orb.

UI only: the owner supplies a nonblocking reply transport and a live Orb-center
reader. No network, model, persistence, focus stealing, or runtime launch is
performed here. Call public methods from any thread; GTK work is queued.
"""

from __future__ import annotations

import math
import re
import os

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from orb_chat_widgets import CSS, Draft, StatusMark, Transcript, button, glass, glyph, Invitation, mark  # noqa: E402


def _human_event():
    """Accept direct input, including the core XTEST device used by remote UI.

    The Orb's separate XI2 XTEST devices and programmatic activation are
    refused. X11 cannot distinguish a remote user from another same-user
    client injecting through the core XTEST device; this is suitable only for
    conversation, not consequential-action approval. Callers must also exclude
    the bubble process/window from Orb target discovery and action dispatch.
    """
    event = Gtk.get_current_event()
    if event is None or bool(getattr(event, "send_event", False)):
        return False
    try:
        device = event.get_source_device()
        name = device.get_name() if device is not None else ""
        if not isinstance(name, str) or not name:
            return False
        kind = event.type
        if "xtest" in name.casefold():
            if name == "Virtual core XTEST pointer":
                return kind == Gdk.EventType.BUTTON_RELEASE
            if name == "Virtual core XTEST keyboard":
                return kind in (Gdk.EventType.KEY_PRESS, Gdk.EventType.KEY_RELEASE)
            return False
        return kind in (Gdk.EventType.BUTTON_RELEASE, Gdk.EventType.KEY_PRESS, Gdk.EventType.KEY_RELEASE)
    except Exception:
        return False


# Only simple paired strong words in Francis's prose. Leave literal code,
# escaped delimiters, technical identifiers and ambiguous markup untouched.
_STRONG = re.compile(r"(?<![\w*\\])\*\*([^*\s`][^*\n`]{0,118}[^*\s`]|[^*\s`])\*\*(?![\w*])")


def _strong(text):
    if "`" in text or "\\*" in text or "***" in text:
        return ()
    spans = tuple(m.span(1) for m in _STRONG.finditer(text))
    if len(spans) > 48 or len(spans) * 2 != text.count("**"):
        return ()
    return spans


def _plain_preview(text):
    spans = _strong(text)
    if not spans:
        return text
    pieces = []
    start = 0
    for a, b in spans:
        pieces.extend((text[start : a - 2], text[a:b]))
        start = b + 2
    return "".join(pieces) + text[start:]


class OrbMessageBubble:
    """Nonmodal message bubble, with a persistent reply toggle.

    ``on_reply(text)`` must return promptly and arrange to call
    ``reply_finished(ok, message)`` when the transport resolves.  A failed
    send keeps the original text available for editing and retrying.
    ``center_provider()`` returns a fresh ``(x, y)`` in screen pixels, or
    None; missing, stale or malformed data leaves the window in place.
    """

    def __init__(self, on_reply, center_provider, *, right_click_only=False):
        if not callable(on_reply) or not callable(center_provider):
            raise ValueError("A reply transport and Orb center provider are required")
        self._send = on_reply
        self._center = center_provider
        self.glide_window = None
        self._flight = self._watch = self._watchdog = None
        self._watch_path = self._watch_key = None
        self._next_read = 0
        self._pass_below = None
        self._placed_panel = False
        self._pending = None
        self._closed = False
        self._right_click_only = right_click_only
        self._collapsed = right_click_only
        self._messages = []
        self._saved_ids = []
        self._purpose_marker = None
        self._local_navigation = None
        self._card_mode = self._card_edited = False
        self._waiting = False
        self._answering = None
        self._preexisting_draft = False

        self._at_bottom = True
        self._scroll_job = None
        self._unread = 0
        self._match = 0
        self._matches = []

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        screen = Gdk.Screen.get_default()
        if screen is None:
            raise RuntimeError("GTK screen unavailable")
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._css_provider = provider

        self.window = self._panel("Francis Orb conversation", "orb-message")
        self.window.set_default_size(394, 412)
        self.window.connect("draw", glass)
        self.window.connect("delete-event", self._hide)
        self.window.connect("key-press-event", self._shortcut)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.get_style_context().add_class("orb-card")
        self.window.add(card)
        header = Gtk.Box(spacing=6)
        card.pack_start(header, False, False, 0)
        header.pack_start(mark(40), False, False, 0)
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        names.set_margin_start(4)
        names.set_valign(Gtk.Align.CENTER)
        names.pack_start(self._label("Francis", "orb-title"), False, False, 0)
        self.kicker = self._label("Hermes", "orb-kicker")
        names.pack_start(self.kicker, False, False, 0)
        header.pack_start(names, True, True, 0)
        self.find = button("find", "Find in recent messages (Ctrl+F)", self._show_search, toggle=True)
        self.pin = button("pin", "Keep conversation in place", self._pin_changed, toggle=True)
        for control in (self.find, self.pin, button("hide", "Hide Orb conversation", self._hide)):
            control.set_valign(Gtk.Align.CENTER)
            header.pack_start(control, False, False, 0)
        rule = Gtk.Separator()
        rule.get_style_context().add_class("orb-divider")
        card.pack_start(rule, False, False, 0)

        self.search_box = Gtk.Box(spacing=4)
        self.search = Gtk.Entry()
        self.search.set_placeholder_text("Find in recent messages")
        self.search.get_accessible().set_name("Search recent conversation")
        self.search.get_style_context().add_class("orb-search")
        self.search.set_max_length(120)
        self.search.set_width_chars(6)
        self.search.connect("changed", self._search)
        self.search.connect("activate", lambda *_: self._navigate(1))
        self.matches = self._label("", "orb-counter")
        self.previous = button("previous", "Previous result", lambda *_: self._navigate(-1))
        self.next = button("next", "Next result", lambda *_: self._navigate(1))
        self.search_box.pack_start(self.search, True, True, 0)
        for widget in (
            self.matches,
            self.previous,
            self.next,
            button("close", "Close search", lambda *_: self.find.set_active(False)),
        ):
            self.search_box.pack_start(widget, False, False, 0)
        self.search_box.show_all()
        self.search_box.hide()
        self.search_box.set_no_show_all(True)
        card.pack_start(self.search_box, False, False, 0)

        # The transcript's offsets must describe the visible GTK text.
        # Raw turns stay intact in _messages and in the original store.
        self._rendered = []
        self.history = Transcript(self._rendered)
        self.history.set_editable(False)
        self.history.set_cursor_visible(False)
        self.history.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.history.set_left_margin(2)
        self.history.set_right_margin(10)
        self.history.get_style_context().add_class("orb-history")
        self.history.get_accessible().set_name("Orb conversation messages")
        buf = self.history.get_buffer()
        self._tags = {}
        for who, hue, inset, right in [("Francis", "#b5d6e6", 5, 23), ("You", "#bcc6d0", 54, 20)]:
            self._tags[who] = (
                buf.create_tag(
                    None,
                    foreground=hue,
                    weight=Pango.Weight.SEMIBOLD,
                    scale=0.91,
                    left_margin=inset,
                    pixels_above_lines=10,
                    pixels_below_lines=4,
                ),
                buf.create_tag(
                    None,
                    foreground="#eff2f5",
                    left_margin=inset,
                    right_margin=right,
                    pixels_inside_wrap=3,
                    pixels_below_lines=5,
                ),
            )
        # Avoid invisible spans. GTK can miscalculate pointer offsets on wrapped lines.
        self._strong_body = buf.create_tag(None, weight=Pango.Weight.SEMIBOLD)
        self.history.set_bottom_margin(6)
        self._gap = buf.create_tag(None, scale=0.87)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(102)
        scroll.add(self.history)
        self._history_adjustment = scroll.get_vadjustment()
        self._history_adjustment.connect("changed", self._layout_changed)
        self._history_adjustment.connect("value-changed", self._history_scrolled)
        self._expanded_draft = False
        self.empty = Invitation()
        self.empty.show()
        history = Gtk.Overlay()
        history.add(scroll)
        history.add_overlay(self.empty)
        card.pack_start(history, True, True, 0)

        self.composer = Gtk.Box(spacing=8)
        self.composer.get_style_context().add_class("orb-composer")
        card.pack_start(self.composer, False, False, 0)
        self.entry = Draft()
        self.entry.connect("key-press-event", self._draft_key)
        self.entry.connect("notify::has-focus", self._editing_changed)
        self.entry.get_buffer().connect("changed", self._draft_changed)
        self.editor = edit = Gtk.ScrolledWindow()
        edit.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        edit.set_min_content_height(47)
        self.entry.set_top_margin(4)
        self.entry.set_right_margin(6)
        edit.add(self.entry)
        self.placeholder = self._label("Message Francis…", "orb-muted")
        self.placeholder.set_valign(Gtk.Align.START)
        self.placeholder.set_margin_top(4)
        self.placeholder.show()
        self.placeholder.set_no_show_all(True)
        self.composer.pack_start(self._over(edit, self.placeholder), True, True, 0)
        self.send_button = button("send", "Send reply to Francis", self._submit)
        self.send_button.set_tooltip_text("Send (Enter) • New line (Shift+Enter)")
        self.send_button.get_style_context().add_class("orb-send")
        self.send_button.set_valign(Gtk.Align.CENTER)
        self.send_button.set_focus_on_click(False)
        self.composer.pack_start(self.send_button, False, False, 0)
        footer = Gtk.Box(spacing=6)
        self.status_mark = StatusMark()
        footer.pack_start(self.status_mark, False, False, 0)
        self.status = self._label("", "orb-status")
        self.status.set_max_width_chars(12)
        self.status.set_line_wrap(True)
        self.status.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.status.get_accessible().set_name("Orb reply status")
        footer.pack_start(self.status, True, True, 0)
        self.latest = Gtk.Button(label="Latest ↓")
        self.latest.set_no_show_all(True)
        self.latest.get_style_context().add_class("orb-latest")
        self.latest.get_accessible().set_name("Jump to latest message")
        self.latest.connect("clicked", self._jump_latest)
        footer.pack_start(self.latest, False, False, 0)
        # Keep a reference to the failed turn only. Do not retain its text in
        # a second queue or automatically resubmit anything on recovery.
        self._empty_after = self._recover = None
        self.revise = Gtk.Button(label="Edit last message")
        self.revise.get_accessible().set_name("Edit last message")
        self.revise.get_style_context().add_class("orb-latest")
        self.revise.set_tooltip_text("Put this unanswered message back in the editor. Nothing is sent.")
        self.revise.set_no_show_all(True)
        self.revise.connect("clicked", self._revise)
        footer.pack_start(self.revise, False, False, 0)
        self.counter = self._label("", "orb-counter")
        footer.pack_start(self.counter, False, False, 0)
        card.pack_start(footer, False, False, 0)
        self._draft_changed()

        self.toggle = self._panel("Francis Orb reply", "orb-reply-toggle")
        self.toggle.set_accept_focus(False)
        self.toggle_button = Gtk.Button(label="Reply")
        self.toggle_button.get_accessible().set_name("Open Orb conversation and reply")
        self.toggle_button.get_style_context().add_class("orb-toggle")
        self.toggle_button.set_image(glyph("reply"))
        self.toggle_button.set_always_show_image(True)
        self.toggle_button.connect("clicked", self._open_from_user)
        self.toggle.add(self.toggle_button)
        self._preview()
        self._timer = None
        if not self._right_click_only:
            self._follow()
            self.toggle.show_all()
            self._timer = GLib.timeout_add(250, self._follow)
        self.entry.get_buffer().connect("changed", self._resume_follow)
        self.find.connect("toggled", self._resume_follow)

    @staticmethod
    def _panel(title, style):
        window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL, title=title)
        window.get_style_context().add_class(style)
        window.set_decorated(False)
        window.set_resizable(False)
        window.set_keep_above(True)
        window.set_focus_on_map(False)
        window.set_skip_taskbar_hint(True)
        visual = window.get_screen().get_rgba_visual()
        if visual is not None:
            window.set_visual(visual)
        window.set_app_paintable(True)
        return window

    @staticmethod
    def _label(text, style):
        label = Gtk.Label(label=text)
        label.set_xalign(0)
        label.get_style_context().add_class(style)
        return label

    @staticmethod
    def _over(base, label):
        overlay = Gtk.Overlay()
        overlay.add(base)
        overlay.add_overlay(label)
        overlay.set_overlay_pass_through(label, True)
        return overlay

    def _preview(self, message=""):
        # Limit the actual chip footprint, even for long or wide characters.
        preview = " ".join(_plain_preview(message[:4000]).split())[:48]
        toggle = self.toggle_button
        toggle.set_label(preview or "Reply")
        toggle.set_tooltip_text("Francis: " + preview if preview else "Open Francis conversation")
        style = toggle.get_style_context()
        if preview:
            style.add_class("unread")
        else:
            style.remove_class("unread")

        # Gtk.Button rebuilds its children every time the label changes.
        def fit(child):
            if isinstance(child, Gtk.Label):
                child.set_ellipsize(Pango.EllipsizeMode.END)
                child.set_max_width_chars(7)
            elif isinstance(child, Gtk.Container):
                child.foreach(fit)

        fit(toggle)

    def _hide(self, *_args):
        self._collapsed = True
        self.window.hide()
        self.window.set_focus_on_map(False)
        if not self._right_click_only:
            self.toggle.show_all()
        self._follow()
        return True

    def _open_from_user(self, *_args):
        if not _human_event():
            return
        self.open_chat(Gtk.get_current_event_time())

    def open_chat(self, when):
        """Present only after an explicit local opening gesture."""
        if self._closed:
            return
        self._collapsed = False
        self._preview()
        self.toggle.hide()
        # Only a direct operator gesture may request focus. Present using
        # its original timestamp so a later focus change can win.
        self.window.set_focus_on_map(True)
        self.window.show_all()
        self._follow()
        self.window.present_with_time(when)
        self.entry.grab_focus()
        self._jump_latest()

    def _pin_changed(self, control):
        self.kicker.set_text("Hermes · Pinned" if control.get_active() else "Hermes")
        control.set_tooltip_text("Resume following the Orb" if control.get_active() else "Keep conversation in place")
        self._follow()

    def _editing_changed(self, *_):
        style = self.composer.get_style_context()
        if self.entry.has_focus():
            style.add_class("editing")
        else:
            style.remove_class("editing")

    def _update_invitation(self):
        blank = not self._messages and not self.find.get_active() and self._pending is None
        size = self.entry.get_buffer().get_char_count()
        self.empty.set_visible(blank and (size == 0 or self.empty.discussion))
        # Borrow transcript space only for drafts prepared by Discuss.
        # Do not change the editor height while the owner is typing.
        if not size or self._messages:
            self._expanded_draft = False
        height = 145 if blank and self._expanded_draft else 47
        if self.editor.get_min_content_height() != height:
            self.editor.set_min_content_height(height)

    def _set_starters(self, enabled):
        if self.empty.guided != enabled:
            self.empty.guided = enabled
            if not self.empty.discussion:
                self.empty.reset()

    _discussion_note = "Review this local draft before sending."

    def _show_discussion(self, title, source):
        if not self._messages:
            self._expanded_draft = True
            self.empty.discuss(title, source)
            self._update_invitation()
        self._set_status(self._discussion_note, False)

    def _drop_recovery(self):
        self._empty_after = self._recover = None
        if self.revise.get_visible():
            self.revise.hide()
            self.counter.set_no_show_all(False)
            self.counter.show()

    def _can_revise(self, key):
        return (
            not self._closed
            and not self._waiting
            and not self._answering
            and not self._card_mode
            and not self._card_edited
            and self._pending is None
            and not self.entry.get_buffer().get_char_count()
            and self._empty_after == key
            and self._saved_ids
            and self._saved_ids[-1] == key
            and self._messages[-1][0] == "You"
        )

    def offer_edit(self, key, lookup):
        if type(key) is not int or not self._can_revise(key):
            return
        self._recover = (key, lookup)
        self.counter.set_no_show_all(True)
        self.counter.hide()
        self.revise.show()

    def _revise(self, *_):
        if not _human_event() or not self._recover:
            return
        key, lookup = self._recover
        text = lookup() if self._can_revise(key) else None
        valid = self._can_revise(key) and text and self._messages[-1] == ("You", text)
        self._drop_recovery()
        if not valid:
            self._set_status("This message is no longer available to edit.", True)
            return
        self.entry.set_text(text)
        self.entry.grab_focus()
        self._set_status("Review before sending. Nothing was retried.", False)

    def _draft_changed(self, *_):
        self._drop_recovery()
        if self.empty.discussion:
            self.empty.reset()
        if self.status.get_text() == self._discussion_note:
            self._set_status("Ready", False)
        self._update_invitation()
        size = self.entry.get_buffer().get_char_count()
        self.placeholder.set_visible(not size)
        if not size:
            self._preexisting_draft = False
        self.counter.set_text(f"{size} / {Draft.LIMIT}" if size else "Shift + Enter  ↵")
        self._sync_send()

    def card_mode(self, enabled, *, edited=False):
        if enabled or edited:
            self._drop_recovery()
        self._card_edited = edited
        self._card_mode = bool(enabled)
        self._notify_reply()
        self._sync_send()

    def _notify_reply(self):
        if listener := getattr(self, "_reply_state", None):
            try:
                listener(bool(self._waiting or self._pending is not None), bool(self._card_mode or self._card_edited))
            except (RuntimeError, TypeError, GLib.Error):
                self._reply_state = None  # A visual failure must not prevent a send.

    def _sync_send(self):
        waiting = self._waiting and self._answering is None
        self.send_button.set_sensitive(not waiting and self._pending is None and bool(self.entry.get_text().strip()))
        if self._local_navigation:
            text = self.entry.get_text()
            local = (
                self._answering is None
                and not self._waiting
                and not self._card_mode
                and not self._card_edited
                and self._local_navigation(text.strip())
            )
            # The earlier callback returns a boolean on a mixed-version launch.
            name = local if isinstance(local, str) else "Catch up"
            self.counter.set_text(
                name + " · Local" if local else f"{len(text)} / {Draft.LIMIT}" if text else "Shift + Enter  ↵"
            )
            if local:
                self.send_button.get_accessible().set_name("Open " + name + " in Home")
                self.send_button.set_tooltip_text(
                    "Open " + name + " for the workspace in Home. No chat message is saved."
                )
                return
        if self._card_edited:
            self.send_button.set_sensitive(False)
            self.send_button.set_tooltip_text("Switch to chat before sending an edited review.")
            self.send_button.get_accessible().set_name("Local edit")
            return
        if self._card_mode:
            self.send_button.set_tooltip_text("Check this reading locally on your DGX.")
            self.send_button.get_accessible().set_name("Send for local review")
            return
        self.send_button.get_accessible().set_name("Send reply to Francis")
        self.send_button.set_tooltip_text(
            "Your next draft stays here until Francis replies." if waiting else "Send (Enter) • New line (Shift+Enter)"
        )

    def transport_state(self, waiting, question=None):
        # A draft remains editable while Francis works. Only an in-band
        # question can accept a reply during the original desktop turn.
        if question is not None:
            self._drop_recovery()
        if question != self._answering:
            self._preexisting_draft = bool(
                question is not None and self.entry.get_text().strip() and self._pending is None
            )
        self._waiting = waiting
        self._answering = question
        self._notify_reply()
        self._sync_send()

    def _draft_key(self, _entry, event):
        if event.keyval not in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter):
            return False
        if event.state & Gdk.ModifierType.SHIFT_MASK:
            return False
        if self._preexisting_draft and self._card_mode:
            self._set_status("Clear the local review draft before answering.", True)
            return True
        if self._preexisting_draft:
            self._set_status("Question waiting. Click Send to use this draft as your answer.", False)
            return True
        self._submit()
        return True

    def _shortcut(self, _window, event):
        if event.keyval == Gdk.KEY_Escape:
            if self.find.get_active():
                self.find.set_active(False)
                return True
            return self._hide()
        if event.state & Gdk.ModifierType.CONTROL_MASK and event.keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self.find.set_active(True)
            self.search.grab_focus()
            self.search.select_region(0, -1)
            return True
        if event.keyval == Gdk.KEY_F3 and self.find.get_active():
            self._navigate(-1 if event.state & Gdk.ModifierType.SHIFT_MASK else 1)
            return True
        return False

    def _show_search(self, control):
        opened = control.get_active()
        self.search_box.set_visible(opened)
        self._update_invitation()
        if opened:
            self.search.grab_focus()
            self._search()
        else:
            self.entry.grab_focus()

    def _search(self, *_, keep_selection=False):
        buf = self.history.get_buffer()
        needle = self.search.get_text().strip()
        self._matches.clear()
        self._match = 0
        if needle:
            start = buf.get_start_iter()
            while len(self._matches) < 200:
                span = start.forward_search(
                    needle, Gtk.TextSearchFlags.CASE_INSENSITIVE | Gtk.TextSearchFlags.VISIBLE_ONLY, None
                )
                if span is None:
                    break
                self._matches.append(tuple(it.get_offset() for it in span))
                start = span[1]
        self.previous.set_sensitive(len(self._matches) > 1)
        self.next.set_sensitive(len(self._matches) > 1)
        if self._matches:
            # An incoming message must not send a reader back to result one.
            if keep_selection and buf.get_has_selection():
                selected = tuple(it.get_offset() for it in buf.get_selection_bounds())
                if selected in self._matches:
                    self._match = self._matches.index(selected)
                    self._show_match_index()
                    return
            self._navigate(0)
        else:
            self.matches.set_text("No matches" if needle else "")
            buf.place_cursor(buf.get_iter_at_mark(buf.get_insert()))

    def _navigate(self, delta):
        count = len(self._matches)
        if not count:
            return
        self._match = (self._match + delta) % count
        start, end = self._matches[self._match]
        buf = self.history.get_buffer()
        buf.select_range(buf.get_iter_at_offset(start), buf.get_iter_at_offset(end))
        self._at_bottom = False
        self.history.scroll_to_mark(buf.get_insert(), 0.10, True, 0.0, 0.40)
        self._show_match_index()

    def _show_match_index(self):
        count = len(self._matches)
        self.matches.set_text(f"{self._match + 1} / {count}" + ("+" if count == 200 else ""))

    def _submit(self, *_args):
        if self._card_edited:
            return
        if self._pending is not None or (self._waiting and self._answering is None) or not _human_event():
            return
        text = self.entry.get_text().strip()
        if not text:
            self._set_status("Write a reply first.", True)
            return
        self._drop_recovery()
        self._pending = text
        self._notify_reply()
        self.empty.reset()
        self._update_invitation()
        self.entry.set_editable(False)
        self.send_button.set_sensitive(False)
        self._set_status("Sending…", False)
        try:
            self._send(text)
        except Exception:
            self._finish(False, "Could not send. Please try again.")

    def _set_status(self, text, error):
        if self._closed:
            return False
        text = str(text)[:240]
        self.status.set_text(text)
        style = self.status.get_style_context()
        old = self.status_mark.state
        style.remove_class("orb-error" if old == "error" else old)
        self.status_mark.update(text, error)
        if not error and text.startswith("Visit checked · "):
            from francis_visit_receipt import safe_label

            if safe_label(text):
                self.status_mark.state = "sent"
                self.status_mark.queue_draw()
        style.add_class("orb-error" if error else self.status_mark.state)
        return False

    def set_status(self, text, error=False):
        GLib.idle_add(self._set_status, text, bool(error))

    def _remove_saved(self, removed):
        # Keep local-only card reviews and the draft, even when the same
        # words also appeared in a stored reply.
        if self._closed or not any(k in removed for k in self._saved_ids):
            return
        self._drop_recovery()
        keep = [(k, pair) for k, pair in zip(self._saved_ids, self._messages) if k not in removed]
        self.search.set_text("")
        self.find.set_active(False)
        self.history.get_buffer().set_text("")
        self._messages.clear()
        self._rendered.clear()
        self._saved_ids.clear()
        self._at_bottom = True
        self._preview()
        for k, (who, text) in keep:
            self._append(who, text, row_id=k)
        self._update_invitation()
        self._jump_latest()

    def _has_purpose(self):
        return self._purpose_marker is not None and bool(self._saved_ids) and self._saved_ids[0] is self._purpose_marker

    def _show_purpose(self, text):
        # GTK thread only. A first-contact question goes in the empty reading
        # area. Otherwise the offer slot displays it, so it cannot push older
        # messages out of history or disturb a reader's selection.
        if not self._closed and not self._messages:
            self._purpose_marker = object()
            self._append("Francis", text, row_id=self._purpose_marker)

    def _clear_purpose(self):
        # Only this exact, unsaved row can leave. Never match on the words.
        if self._has_purpose() and not self._closed:
            who, text = self._rendered.pop(0)
            self._messages.pop(0)
            self._saved_ids.pop(0)
            buf = self.history.get_buffer()
            end = len(who) + len(text) + 1 + (2 if self._messages else 0)
            buf.delete(buf.get_start_iter(), buf.get_iter_at_offset(end))
            if self.find.get_active():
                self._search(keep_selection=True)
            self._update_invitation()
        self._purpose_marker = None

    def _append(self, who, text, *, row_id=None):
        self._drop_recovery()
        was_reading = not self._at_bottom and self.window.get_mapped() and who != "You"
        self.empty.hide()
        if self.empty.discussion:
            self.empty.reset()
        buf = self.history.get_buffer()
        if len(self._messages) == 30:
            self._saved_ids.pop(0)
            self._messages.pop(0)
            old_who, old_text = self._rendered.pop(0)
            buf.delete(buf.get_start_iter(), buf.get_iter_at_offset(len(old_who) + len(old_text) + 3))
        if self._messages:
            buf.insert_with_tags(buf.get_end_iter(), "\n\n", self._gap)
        self._messages.append((who, text))
        self._saved_ids.append(row_id)
        self._update_invitation()
        title, body = self._tags[who]
        buf.insert_with_tags(buf.get_end_iter(), who + "\n", title)
        base = buf.get_char_count()
        spans = _strong(text) if who == "Francis" else ()
        visible = _plain_preview(text) if spans else text
        self._rendered.append((who, visible))
        buf.insert_with_tags(buf.get_end_iter(), visible, body)
        # Each earlier pair removed four delimiters. The opening pair of
        # the current run removed two. GTK and Python both use code points.
        for i, (start, end) in enumerate(spans):
            origin = base - 4 * i - 2
            buf.apply_tag(
                self._strong_body, buf.get_iter_at_offset(origin + start), buf.get_iter_at_offset(origin + end)
            )
        if self.find.get_active() and self.search.get_text():
            self._search(keep_selection=True)
        if was_reading:
            self._unread = min(self._unread + 1, len(self._messages))
            self.latest.set_label(f"{self._unread} new ↓")
            self.latest.show()
        else:
            self._scroll_to_latest()

    def _layout_changed(self, _adj):
        # A long wrapped reply can change the extent over several GTK frames.
        if self._at_bottom and self.window.get_mapped():
            self._scroll_to_latest()

    def _history_scrolled(self, adj):
        if self._scroll_job is not None:
            return
        self._at_bottom = adj.get_upper() - adj.get_page_size() - adj.get_value() <= 3
        if self._at_bottom:
            self._unread = 0
            self.latest.set_label("Latest ↓")
        self.latest.set_visible(not self._at_bottom)

    def _jump_latest(self, *_):
        self.find.set_active(False)
        self._scroll_to_latest()

    def _scroll_to_latest(self):
        self._at_bottom = True
        self._unread = 0
        self.latest.hide()
        self.latest.set_label("Latest ↓")
        if self._scroll_job is not None:
            return

        def scroll_after_layout():
            self._scroll_job = None
            if not self._closed and self.window.get_mapped() and self._at_bottom:
                adj = self._history_adjustment
                adj.set_value(max(adj.get_lower(), adj.get_upper() - adj.get_page_size()))
            return False

        self._scroll_job = GLib.idle_add(scroll_after_layout, priority=GLib.PRIORITY_LOW)

    def _show_review_start(self, marker):
        # A review can be longer than the conversation window. Show its
        # beginning first, leaving the usual Latest shortcut available.
        def position():
            if (
                self._closed
                or not self.window.get_mapped()
                or not self._saved_ids
                or self._saved_ids[-1] is not marker
                or self.find.get_active()
            ):
                return False
            offset = sum(len(who) + len(text) + 3 for who, text in self._rendered[:-1])
            start = self.history.get_buffer().get_iter_at_offset(offset)
            y = self.history.get_line_yrange(start)[0]
            self._history_adjustment.set_value(max(0, y - 2))
            return False

        GLib.idle_add(position, priority=GLib.PRIORITY_LOW + 1)

    def _show_message(self, text, author, reveal=True, row_id=None):
        if self._closed:
            return False
        text = str(text).strip()
        if not text:
            return False
        self._append(author, text[:4096], row_id=row_id)
        if not reveal:
            return False
        if self._collapsed:
            if author == "Francis":
                self._preview(text)
        else:
            self.toggle.hide()
            self.window.show_all()
            self._follow()
        # Never call present/grab_focus on asynchronous delivery.
        return False

    def show_message(self, text, author="Francis", *, reveal=True, row_id=None):
        if author not in ("Francis", "You"):
            raise ValueError("Conversation author must be Francis or You")
        GLib.idle_add(self._show_message, text, author, reveal, row_id)

    def _finish(self, ok, message, row_id=None):
        if self._closed or self._pending is None:
            return False
        text, self._pending = self._pending, None
        self._notify_reply()
        self.entry.set_editable(True)
        self._update_invitation()
        self._sync_send()
        if ok:
            self._append("You", text, row_id=row_id)
            self.entry.set_text("")
            self._empty_after = row_id
            self._set_status(message or "Sent", False)
        else:
            self._set_status(message or "Could not send. Please try again.", True)
        return False

    def reply_finished(self, ok, message="", *, row_id=None):
        GLib.idle_add(self._finish, ok is True, str(message), row_id)

    def watch_motion(self, status_path):
        """Wake on the paired local status file, including atomic replacement."""
        if self._closed or self._watch_path is not None or not status_path:
            return
        self._watch_path = os.fspath(status_path)
        try:
            source = Gio.File.new_for_path(self._watch_path)
            watch = source.get_parent().monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            watch.set_rate_limit(40)

            # Atomic rename reports the final name as either file or other.
            def changed(_watch, file, other, _event):
                if file.equal(source) or (other is not None and other.equal(source)):
                    if self._watchdog is not None:
                        GLib.source_remove(self._watchdog)
                        self._watchdog = None
                    self._motion_notice()

            self._watch_handler = watch.connect("changed", changed)
            self._watch = watch
        except (GLib.Error, ValueError, TypeError):
            pass
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        # GIO can report a monitor even when the inotify quota is exhausted.
        # Check only metadata until a real notification proves delivery.
        self._watchdog = GLib.timeout_add(72, self._check_change)
        self._check_change()

    def _check_change(self):
        if self._closed:
            return False
        if self._held():
            return True
        try:
            stat = os.stat(self._watch_path, follow_symlinks=False)
            key = stat.st_ino, stat.st_mtime_ns, stat.st_size
        except OSError:
            key = None
        if key != self._watch_key:
            self._watch_key = key
            self._motion_notice()
        return True

    def _held(self):
        return self.window.get_visible() and (
            self.pin.get_active()
            or self.find.get_active()
            or (self._placed_panel and self.entry.get_buffer().get_char_count() > 0)
        )

    def _resume_follow(self, *_):
        if not self._held():
            self._motion_notice()

    def _motion_notice(self, *_):
        if (
            self._closed
            or self._watch_path is None
            or self._flight is not None
            or self._timer is not None
            or self._held()
        ):
            return
        # One pending refresh per burst. Never poll a stationary file.
        delay = max(12, (self._next_read - GLib.get_monotonic_time()) // 1000)
        self._timer = GLib.timeout_add(delay, self._wake_follow)

    def _wake_follow(self):
        self._timer = None
        self._follow()
        return False

    @staticmethod
    def _valid_center(center):
        return (
            type(center) in (tuple, list)
            and len(center) == 2
            and all(type(v) in (int, float) and math.isfinite(v) for v in center)
        )

    def _travel(self):
        # Track only the paired GTK origin. Renew the movement lease at a
        # fraction of frame rate and stop as soon as it is no longer valid.
        if not self._closed and self.glide_window and not self._held():
            try:
                now = GLib.get_monotonic_time()
                renew = self._watch_path is not None and now >= self._next_read
                center = self.glide_window(renew)
                if renew:
                    self._next_read = now + 180000 if center is not None else now
                if self._valid_center(center):
                    self._follow(center)
                    return True
                if center is None and self._watch_path is not None:
                    final = self._center()
                    if final is not None:
                        self._follow(final)
            except Exception:
                pass
        self._flight = None
        return False

    def _anchor(self, win, x, y, work):
        w, h = win.get_size()
        chip = win is self.toggle
        left, top = x + 62, y + (24 if chip else -170)
        if self.glide_window:
            # Move the visible surface around the core instead of swapping
            # sides in one frame. Keep the same arc through a diagonal pass.
            span = min(work.width, max(230, w + 124))
            edge = work.x + work.width - w - 62 if chip else work.x + (work.width + span) / 2
            t = max(0.0, min(1.0, (x - edge + span) / span))
            mix = t * t * (3 - 2 * t)
            left -= round((w + 124) * mix)
            if 0 < t < 1:
                if self._pass_below is None:
                    self._pass_below = y <= work.y + work.height / 2
                side = y + 60 if self._pass_below else y - 60 - h
                top += round((side - top) * min(1.0, 6 * mix * (1 - mix)))
            else:
                self._pass_below = None
        elif left + w > work.x + work.width:
            left = x - w - 62
        left = min(max(left, work.x), max(work.x, work.x + work.width - w))
        top = min(max(top, work.y), max(work.y, work.y + work.height - h))
        if tuple(win.get_position()) != (left, top):
            win.move(left, top)
        if not chip:
            self._placed_panel = True

    def _follow(self, point=None):
        if self._closed:
            return False
        if self._held() or (self._right_click_only and not self.window.get_visible()):
            return True
        try:
            center = point
            if center is None:
                self._next_read = GLib.get_monotonic_time() + 80000
                if self.glide_window:
                    center = self.glide_window(True)
                    if self._valid_center(center) and self._flight is None:
                        if self._watch_path is not None and self._timer is not None:
                            GLib.source_remove(self._timer)
                            self._timer = None
                        self._flight = GLib.timeout_add(16, self._travel)
                if center is None:
                    center = self._center()
            if not self._valid_center(center):
                return True
            x, y = map(int, center)
            display = Gdk.Display.get_default()
            monitor = display.get_monitor_at_point(x, y) if display else None
            if monitor:
                win = self.window if self.window.get_visible() else self.toggle
                self._anchor(win, x, y, monitor.get_workarea())
        except Exception:
            pass
        return True

    def close(self):
        def destroy():
            if not self._closed:
                self._drop_recovery()
                self._closed = True
                if self._watchdog is not None:
                    GLib.source_remove(self._watchdog)
                    self._watchdog = None
                if self._watch is not None:
                    self._watch.disconnect(self._watch_handler)
                    self._watch.cancel()
                    self._watch = None
                if self._timer is not None:
                    GLib.source_remove(self._timer)
                    self._timer = None
                if self._flight is not None:
                    GLib.source_remove(self._flight)
                    self._flight = None
                if self._scroll_job is not None:
                    GLib.source_remove(self._scroll_job)
                    self._scroll_job = None
                Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), self._css_provider)
                self.window.destroy()
                self.toggle.destroy()
            return False

        GLib.idle_add(destroy)
