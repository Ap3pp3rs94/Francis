"""One user-visible taskbar window for the already verified Francis desktop pair."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import NamedTuple
from pathlib import Path
import time
import socket
import re
import os
import struct
import secrets

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib, Gio, Gdk, Pango  # noqa: E402
from orb_bubble_motion import read_live_status  # noqa: E402
from orb_message_bubble import _human_event  # noqa: E402
from francis_initiative import Initiative, Context, MAX_GAP  # noqa: E402
import francis_card_channel as channel  # noqa: E402
import francis_voice as audio  # noqa: E402
import francis_context as desktop  # noqa: E402
from francis_attention import Attention  # noqa: E402

APP = "org.francis.OrbCenter"
_HIDE_NOTE = "Hide just this shortcut for one hour, even if Francis restarts. Save a private code and time on this DGX. Undo in Needs you."
# Separate from the message transport. These are reviewable, unsent drafts.
_DISCUSS = {
    "blocked": "How should I review an assignment that needs attention?",
    "delivery": "What should I verify before a pending delivery?",
}
CSS = b"""
#francis-center, #francis-center viewport {
 font-family:"Ubuntu Sans", "DejaVu Sans", sans-serif;
 background-color:#15191f; color:#eff2f5; text-shadow:none;
}
#francis-center viewport {background-color:#101318;}
#francis-center decoration {border:1px solid rgba(255,255,255,.14);}
#francis-center.solid-csd decoration {background:#464b51; border:1px solid #464b51; padding:0; box-shadow:none;}
#francis-center headerbar {
 background:#15191f; color:#eff2f5; border:0; box-shadow:none;
}
#francis-center label {font-size:14px;color:#eff2f5;}
#francis-center label.setting {font-weight:500;}
#francis-center label.small {font-size:13px;color:#afb9c6;}
#francis-center label.heading {font-size:23px;font-weight:600;color:#f7f8fa;}
#francis-center label.minor {font-size:15px;font-weight:600;color:#eff2f5;}
#francis-center label.state {font-size:13px;color:#b5d6e6;}
#francis-center label.error {font-size:13px;color:#efb8ad;}
#francis-center separator {background:rgba(255,255,255,.09); min-height:1px;}
#francis-center button, #francis-center entry, #francis-center spinbutton {
 color:#eff2f5; background:#22272e; box-shadow:none; border:1px solid rgba(255,255,255,.09);
 padding:5px 11px; min-height:23px; border-radius:9px; text-shadow:none; font-size:13px;
}
#francis-center entry placeholder {color:#afb9c6;}
#francis-center spinbutton {padding:0;}
#francis-center spinbutton entry {border:0;}
#francis-center spinbutton button {border:0; border-radius:0; border-left:1px solid rgba(255,255,255,.09);}
#francis-center spinbutton button:last-child {border-radius:0 8px 8px 0;}
#francis-center button:hover {background:#323941;}
#francis-center button:active {background:#394651;}
#francis-center button:focus, #francis-center entry:focus {border-color:#9cb6c3;}
#francis-center button.primary {background:#d5e6ee;}
#francis-center button.primary:hover {background:#f3f7fa;}
#francis-center button.primary:active {background:#b5d6e6;}
#francis-center button.primary label {color:#101318; font-weight:600;}
#francis-center button.destructive label {color:#efb8ad;}
#francis-center button.destructive:hover {background:#432e2b;}
#francis-center button.preference {padding:1px 7px;min-width:40px;min-height:24px;border-radius:14px;}
#francis-center button.preference label {font-size:12px;color:#afb9c6;}
#francis-center button.preference:checked {background:#30434d; border-color:#485e69;}
#francis-center button.preference:checked:hover {background:#394f5b;}
#francis-center button.preference:checked label {color:#d5e6ee; font-weight:600;}
#francis-center button.preference:focus {border-color:#b5d6e6;}
#francis-center scrollbar trough {background:transparent;}
#francis-center scrollbar slider {background:#4c525a;}
#francis-center scrollbar slider:hover {background:#818991;}
#francis-center button label {font-size:13px;}
.orb-card .orb-answers button.work-review {background:#c3dae7; color:#101318;}
.orb-card .orb-answers button.work-review label {color:#101318; font-weight:600;}
.orb-card .orb-answers button.work-review:hover {background:#e5f2f9;}
#francis-center headerbar button {padding:1px;min-height:20px;min-width:20px;background:transparent;border:0;}
#francis-center headerbar button:hover {background:#323941;}
#francis-center scrolledwindow undershoot {background:transparent; box-shadow:none;}
"""


def box(col=False, gap=8):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if col else Gtk.Orientation.HORIZONTAL, spacing=gap)


def add(parent, widget, expand=False):
    parent.pack_start(widget, expand, expand, 0)
    return widget


def line(parent, text, style="small", expand=False):
    widget = Gtk.Label(label=text, xalign=0)
    widget.set_line_wrap(True)
    widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    widget.set_max_width_chars(48)
    widget.get_style_context().add_class(style)
    return add(parent, widget, expand)


def button(parent, caption, callback):
    w = Gtk.Button(label=caption)
    w.connect("clicked", lambda _: callback())
    return add(parent, w)


def update(widget, text):
    if widget.get_text() != text:
        widget.set_text(text)


def register():
    app = Gtk.Application(application_id=APP, flags=Gio.ApplicationFlags.FLAGS_NONE)
    app.register(None)
    if app.get_is_remote():
        raise RuntimeError("A Francis controller is already registered")
    return app


def overlay_id(binding, pid):
    """One-time lookup of the paired Francis overlay on the same verified X server."""
    import re
    import subprocess
    import francis_launcher as launch

    if type(pid) is not int or pid < 2:
        return
    env = launch._environment(binding)
    pair = launch._pair(env, own_bubble=True)
    if pair[0][0] != pid:
        return

    def read(name, *args):
        return subprocess.check_output(
            ["/usr/bin/" + name, *args], env=env, timeout=0.7, encoding="utf-8", stderr=subprocess.DEVNULL
        )

    text = read("xwininfo", "-int", "-name", "Francis Orb — Linux Overlay")
    match = re.search(r'Window id: ([1-9][0-9]{0,9}) "Francis Orb — Linux Overlay"', text)
    if not match:
        return
    xid = match.group(1)
    properties = read("xprop", "-id", xid, "_NET_WM_PID", "WM_CLASS", "_NET_WM_WINDOW_TYPE").splitlines()
    role = "NOTIFICATION"
    if properties[-1:] == ["_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_UTILITY"]:
        status = read_live_status(launch.ORB.parent / "runtime/overlay-galaxy-status.json")
        if not status or status.get("pid") != pid or status.get("galaxy_open") is not True:
            return
        role = "UTILITY"
    if (
        properties
        == [
            f"_NET_WM_PID(CARDINAL) = {pid}",
            'WM_CLASS(STRING) = "linux_orb_galaxy.py", "Linux_orb_galaxy.py"',
            f"_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_{role}",
        ]
        and launch._pair(env, own_bubble=True) == pair
    ):
        return int(xid)


class _Purpose(NamedTuple):
    question: object
    scope: str
    app: str | None
    generation: int | None
    seen: float


class Center:
    """Events stay local until the owner deliberately sends a bubble message."""

    def __init__(
        self,
        bubble,
        store,
        status_path,
        binding,
        *,
        app=None,
        stop=None,
        speaker=None,
        engine=None,
        clock=time.time,
        autopoll=True,
        local_review=False,
    ):
        self.bubble = bubble
        self.store = store
        self.history_panel = None
        self.read = lambda: read_live_status(status_path)
        self.binding = binding
        self.attention = Attention()
        from francis_surroundings import Peripheral

        self.peripheral = Peripheral()
        self.story_event = None
        self.story_speaking = False
        self.story_draft = None
        self.edit_serial = 0
        self.last_prepare = self.last_input_at = -1.0
        self.pending_card = self.card_source = self.guard_peer = None
        self.guarded = self.want_guard = False
        self.story_owner = self.inbox = None
        self.channel_id = self.pair_stamp = None
        self.pair_retry = self.pair_count = 0
        self.link_pid = self.link_due = None
        self.stop_watch = None
        self.engine = engine or Initiative(store.file.parent)
        self.layout_root = store.file.parent
        self.layout_saved = False
        self.layout_error = False
        self.layout_next = 0.0
        self.layout_health = None
        if app and autopoll and local_review:
            self.layout_health = Gio.SimpleAction.new_stateful(
                "local-presence-health", None, GLib.Variant("s", "starting")
            )
            self.layout_health.set_enabled(False)
            app.add_action(self.layout_health)
        self.clock = clock
        self.app = app
        self.stop = stop
        self.closed = False
        self.stopping = False
        self.sending = False
        self._discussion = None
        self.local_review = local_review is True
        self.card_dirty = False
        self.card_review = None
        self.card_cancel = None
        self.last_card = None
        self.plan_marker = None
        self.card_timeout = None
        self._inflight = {}
        self.listen = None
        self.reply_voice = None
        self.intro_serial = self.intro_timer = 0
        bubble.window.connect("unmap", self.stop_introduction)
        self.above_map = False
        self.link_job = self.overlay = None
        self.link_attempts = 0
        self.speaker = speaker or audio.Speaker(lambda state, note: GLib.idle_add(self.say_status, state, note))
        self.job = self.timer = None
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="francis-context")
        self.generation = 0
        self.sample = None
        self.last_category = None
        self.prompt_time = 0
        self._purpose = None
        self.next_sample = 0
        from collections import deque

        self.notice = self.notice_prompt = self.notice_once = None
        self.notice_reading = self.notice_rejected = None
        self.notice_prior = frozenset()
        # One paired input can have three equivalent encodings. Leave room
        # for all 256 current items even when every one is a pair.
        self.notice_hidden = deque(maxlen=3 * 256)
        self.holds = None
        if self.local_review:
            from francis_respite import Holds

            self.holds = Holds(self.layout_root, self.clock)
        self.hold_cache = None
        self.held_notices = frozenset()
        self.typing_until = 0
        self.changing = False
        self.switches = {}
        win = self.window = Gtk.ApplicationWindow(application=app) if app else Gtk.Window()
        win.set_name("francis-center")
        win.set_wmclass("francis-orb", "FrancisOrb")
        win.set_title("Francis")
        win.set_skip_taskbar_hint(False)
        win.set_skip_pager_hint(False)
        win.set_type_hint(Gdk.WindowTypeHint.NORMAL)
        win.set_focus_on_map(False)
        win.set_position(Gtk.WindowPosition.CENTER)
        win.set_default_size(472, 676)
        win.connect("delete-event", self.close_request)
        if app:
            app.connect("activate", lambda *_: self.present())
        icon = Path.home() / ".local/share/francis/Francis.png"
        if icon.is_file():
            win.set_icon_from_file(str(icon))
        self.css = Gtk.CssProvider()
        self.css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(win.get_screen(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        header = Gtk.HeaderBar(title="Francis", show_close_button=True)
        header.set_decoration_layout(":minimize,close")
        self.home = None
        self.coordinator = None
        self.review_health = None
        self.review_last = None
        from francis_business import LocalReview
        from francis_idle import Idle

        self.business_review = LocalReview()
        self.idle_review = Idle()
        if app and autopoll and self.local_review:
            try:
                from francis_autonomy import Coordinator
                from francis_hive_review import use_desktop_workers

                use_desktop_workers()
                self.coordinator = Coordinator(resident=True)
                # Only an enum and cumulative check counts, never the selected
                # workspace or action. No callable work or permission surface.
                state = GLib.Variant("(suuu)", self.coordinator.health())
                self.review_health = Gio.SimpleAction.new_stateful("local-review-health", None, state)
                self.review_health.set_enabled(False)
                app.add_action(self.review_health)
                self.bolt_health = Gio.SimpleAction.new_stateful("local-bolt-checks", None, GLib.Variant("u", 0))
                self.bolt_health.set_enabled(False)
                app.add_action(self.bolt_health)
                # Operational boolean only. No app identity, records or observation history.
                self.now_health = Gio.SimpleAction.new_stateful("local-context-ready", None, GLib.Variant("b", False))
                self.now_health.set_enabled(False)
                app.add_action(self.now_health)
            except (ImportError, RuntimeError, TypeError, ValueError, OSError):
                if self.coordinator:
                    self.coordinator.close()
                self.coordinator = None
                self.review_health = None
        if app and self.local_review:
            try:
                from francis_chat_state import publish

                publish(app, bubble)
            except (ImportError, RuntimeError, TypeError, GLib.Error):
                pass  # Keep Reply available during a mixed-version update.
            # These additional flags describe which local routes are installed.
            try:
                from francis_room_view import open_chat

                ready = callable(open_chat)
            except (ImportError, RuntimeError, ValueError, OSError):
                ready = False
            room_health = Gio.SimpleAction.new_stateful("local-workspace-chat", None, GLib.Variant("b", ready))
            room_health.set_enabled(False)
            app.add_action(room_health)
            try:
                from francis_rehearsal import Introduction

                wired = callable(Introduction)
            except (ImportError, RuntimeError, ValueError, OSError):
                wired = False
            route = Gio.SimpleAction.new_stateful("local-reply-introduction", None, GLib.Variant("b", wired))
            route.set_enabled(False)
            app.add_action(route)
        self.home_button = Gtk.Button(label="Home")
        self.home_button.set_tooltip_text("Decisions, plans and time away  ·  Ctrl+H")
        self.home_button.connect("clicked", lambda *_: self.open_home() if _human_event() else None)
        header.pack_start(self.home_button)
        if app:
            actions = ("home", "home-workspace-v2", "home-presence-v3", "home-windows-v4", "home-scenarios-v5")
            if self.local_review:
                actions += ("home-reply-v6", "home-map-v7")
            for name in actions:
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", lambda *_: self.open_home())
                app.add_action(action)
        win.connect("key-press-event", self.home_key)
        bubble.window.connect("key-press-event", self.home_key)
        win.set_titlebar(header)
        layout = box(True, 0)
        win.add(layout)
        outer = add(layout, box(True, 8))
        outer.set_border_width(18)
        line(outer, "Hermes on this desktop", "small")
        self.state = line(outer, "Checking the Orb…", "heading")
        self.state_note = line(outer, "")
        row = add(outer, box())
        self.mute_button = button(row, "Pause", self.mute)
        self.snooze_button = button(row, "Quiet for 1 hour", self.snooze)
        self.show_chat = button(row, "Open conversation", self.conversation)
        self.show_chat.get_style_context().add_class("primary")
        add(layout, Gtk.Separator())
        scroll = add(layout, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        content = box(True, 10)
        content.set_border_width(18)
        scroll.add(content)
        p = self.engine.prefs
        line(content, "DGX workspace", "minor")
        row = add(content, box())
        button(row, "Focus", lambda: self.open_home("focus") if _human_event() else None)
        button(row, "30 days away", lambda: self.open_home("outlook") if _human_event() else None)
        button(row, "Shadow Mode", lambda: self.open_home("shadow") if _human_event() else None)
        line(content, "Ctrl+H opens Home from Reply. Your message stays in the editor.")
        add(content, Gtk.Separator())
        line(content, "Map guide", "minor")
        row = add(content, box())
        self.guide = button(row, "Guide me", lambda: self.guide_from_window("Give me an update"))
        self.blockers = button(row, "Show blockers", lambda: self.guide_from_window("Show me the blockers"))
        self.finish_guide = button(row, "End story", lambda: self.guide_from_window("Stop the tour"))
        self.switch(content, "narrate", "Narrate requested map stories")
        line(
            content,
            "Each stop has a caption, even during quiet hours when narration is muted. Open a blocker to review it or draft a reply.",
        )
        add(content, Gtk.Separator())
        line(content, "Conversation", "minor")
        self.switch(content, "questions", "Let Francis ask first")
        line(
            content,
            "For new blockers and handoffs. With app context on I can ask about requests, dates you cover or your goal. Blockers, requests and dates share one dismissal setting.",
        )
        self.switch(content, "context", "Notice my active app")
        line(
            content,
            "I use app names and positions to glide with you. Brief patterns stay on this DGX. No window titles, recording or keystrokes.",
        )
        button(content, "Apps and movement", lambda: self.open_home("apps"))
        self.context_label = line(content, "App context is off", "state")
        add(content, Gtk.Separator())
        line(content, "Your saved goal", "minor")
        line(
            content,
            "I can propose my own aim in Reply. Use /goal to see it or /goal new to let me choose. Your saved goal stays yours.",
        )
        row = add(content, box())
        self.goal = add(row, Gtk.Entry(), True)
        self.goal.set_width_chars(12)
        self.goal.set_max_length(160)
        self.goal.set_placeholder_text("Optional direction for Francis")
        self.goal.set_text(p.goal)
        self.goal.get_accessible().set_name("Explicit goal for Francis")
        self.save_button = button(row, "Save", self.save)
        self.forget_button = button(row, "Forget", self.forget)
        self.business_note = line(content, "Business review is waiting for an idle moment.", "state")
        line(
            content,
            "Use /judgment to see what changed, /challenge to question a priority or /judgment pause to suspend independent review. When idle I can compare local evidence and draft a private test.",
        )
        self.switch(content, "chat_context", "Include context when I send a message")
        line(
            content,
            "When enabled, your saved goal, recent app category, selected map category and active lanes can accompany ordinary messages to your local model. You choose when to send. Type /model in Reply for options.",
        )
        add(content, Gtk.Separator())
        line(content, "Voice", "minor")
        self.switch(content, "voice", "Speak new questions aloud")
        row = add(content, box())
        self.voices = add(row, Gtk.ComboBoxText(), True)
        self.voices.get_accessible().set_name("Local voice")
        for key, name in audio.VOICES:
            self.voices.append(key, name)
        self.voices.set_active_id(p.voice_id)
        self.voices.connect("changed", lambda w: self.edit(voice_id=w.get_active_id()))
        self.preview = button(row, "Preview", self.preview_voice)
        self.silence = button(row, "Stop", self.stop_audio)
        row = add(content, box())
        line(row, "Pace in words per minute", "small", True)
        self.pace = add(row, Gtk.SpinButton.new_with_range(audio.MIN_PACE, audio.MAX_PACE, 5))
        self.pace.get_accessible().set_name("Words per minute")
        self.pace.set_value(p.pace)
        self.pace.connect("value-changed", lambda w: self.edit(pace=w.get_value_as_int()))
        line(
            content,
            "Choose Listen or press Ctrl+L on a new answer. Select a passage to hear just that part. Type “use voice” for an introduction. Stop here or hide Reply to cancel.",
        )
        self.voice_note = line(content, audio.availability()[1])
        add(content, Gtk.Separator())
        line(content, "Quiet hours and limits", "minor")
        row = add(content, box())
        line(row, "Local time", "small", True)
        self.hours = []
        for key in ("quiet_start", "quiet_end"):
            if self.hours:
                line(row, "until")
            combo = add(row, Gtk.ComboBoxText())
            combo.get_accessible().set_name(key.replace("_", " "))
            for n in range(24):
                combo.append_text(f"{n:02d}:00")
            combo.set_active(getattr(p, key))
            combo.connect("changed", lambda w, k=key: self.edit(**{k: w.get_active()}))
            self.hours.append(combo)
        row = add(content, box())
        line(row, "Questions per 24 hours", "small", True)
        self.limit = add(row, Gtk.SpinButton.new_with_range(1, 3, 1))
        self.limit.set_value(p.daily_limit)
        self.limit.get_accessible().set_name("Maximum daily questions")
        self.limit.connect("value-changed", lambda w: self.edit(daily_limit=w.get_value_as_int()))
        self.reset = button(content, "Reset dismissed topics and familiar activities", self.reset_topics)
        self.question_box = add(content, box(True))
        self.question = line(self.question_box, "", "state")
        row = add(self.question_box, box())
        self.understood = button(row, "Understood", lambda: self.acknowledge() if _human_event() else None)
        button(row, "Dismiss", self.dismiss)
        button(row, "Don’t ask again", lambda: self.dismiss(True) if _human_event() else None)
        self.question_box.show_all()
        self.question_box.set_no_show_all(True)
        self.question_box.hide()
        add(layout, Gtk.Separator())
        foot = add(layout, box(True, 6))
        foot.set_border_width(14)
        row = add(foot, box())
        self.keep = button(row, "Minimize", win.iconify)
        self.feedback = line(row, "", "small", True)
        self.feedback.set_xalign(0.5)
        self.feedback.set_justify(Gtk.Justification.CENTER)
        self.feedback.set_max_width_chars(22)
        self.quit = button(row, "Quit Francis", lambda: self.close_request(explicit=True))
        self.quit.get_style_context().add_class("destructive")
        self.add_bubble_controls()
        if self.local_review and hasattr(self.store, "_transaction"):
            try:
                from francis_listen import Listen

                self.listen = Listen(self)
            except (ImportError, OSError, RuntimeError, ValueError):
                self.listen = None
            if app and autopoll:
                available = Gio.SimpleAction.new_stateful(
                    "local-reply-listen", None, GLib.Variant("b", self.listen is not None)
                )
                available.set_enabled(False)
                app.add_action(available)
        self.apply()
        self.status()
        self.layer()
        win.iconify()
        win.show_all()
        if autopoll:
            self.timer = GLib.timeout_add(800, self.tick)

    def switch(self, parent, key, title):
        row = add(parent, box())
        line(row, title, "setting", True)
        widget = add(row, Gtk.ToggleButton(label="Off"))
        widget.get_style_context().add_class("preference")
        widget.connect("toggled", lambda w: w.set_label("On" if w.get_active() else "Off"))
        widget.get_accessible().set_name(title)
        widget.set_active(getattr(self.engine.prefs, key))
        widget.connect("notify::active", lambda w, _: self.edit(**{key: w.get_active()}))
        self.switches[key] = widget

    def add_bubble_controls(self):
        header = self.bubble.find.get_parent()
        if self.local_review and hasattr(self.store, "history"):
            self.saved = Gtk.Button.new_from_icon_name("document-open-recent-symbolic", Gtk.IconSize.MENU)
            self.saved.get_accessible().set_name("Local Reply history")
            self.saved.set_tooltip_text("Local Reply history")
            self.saved.set_valign(Gtk.Align.CENTER)
            self.saved.connect("clicked", self.open_history)
            header.pack_start(self.saved, False, False, 0)
            header.reorder_child(self.saved, 2)
            self.saved.show_all()
            self.memory_button = Gtk.Button(label="Memory")
            self.memory_button.set_tooltip_text("Memory  ·  Ctrl+M     Workspace chat  ·  Ctrl+K")
            self.memory_button.get_accessible().set_name("Memory")
            self.memory_button.set_valign(Gtk.Align.CENTER)
            self.memory_button.connect("clicked", lambda *_: self.open_home("memory") if _human_event() else None)
            header.pack_start(self.memory_button, False, False, 0)
            header.reorder_child(self.memory_button, 2)
            self.memory_button.show_all()
        self.settings = Gtk.Button(label="•••")
        self.settings.get_accessible().set_name("Francis settings and voice")
        self.settings.set_tooltip_text("Francis settings and voice  ·  Ctrl+H for Home")
        self.settings.connect("clicked", lambda *_: self.present() if _human_event() else None)
        header.pack_start(self.settings, False, False, 0)
        header.reorder_child(self.settings, 2)
        self.settings.show()
        # XFWM can restore the minimized control panel when it maps a
        # sibling transient for the Orb. Yield only on an explicit Reply
        # open, never on background updates or a new incoming message.
        self.bubble.toggle_button.connect_after("clicked", self._yield_to_reply)
        self.bubble.entry.get_buffer().connect("changed", self.typing)
        for choice in self.bubble.empty.starters:
            choice.connect("clicked", self.prepare_starter)
        self.answers = box()
        self.answers.get_style_context().add_class("orb-answers")
        card = self.bubble.composer.get_parent()
        self.offer_slot = box(True, 8)
        card.pack_start(self.offer_slot, False, False, 0)
        card.reorder_child(self.offer_slot, 3)
        for title, callback in (
            ("Discuss", self.discuss),
            ("Not now", self.dismiss),
            ("Don’t ask again", lambda: self.dismiss(True)),
        ):
            button(self.answers, title, lambda fn=callback: fn() if _human_event() else None)
        self.reply_action = self.answers.get_children()[0]
        self.offer_hour = self.offer_binding = None
        self.remember_button = self.remember_offer = None
        self.answers.get_children()[1].set_tooltip_text("Dismiss for this session")
        self.work_heading = line(self.offer_slot, "Needs you", "orb-mode")
        self.work_question = line(self.offer_slot, "", "orb-topic")
        self.work_question.set_max_width_chars(29)
        self.work_question.set_margin_bottom(6)
        add(self.offer_slot, self.answers)
        self.offer_slot.set_no_show_all(True)
        self.offer_slot.set_valign(Gtk.Align.CENTER)
        self.bubble.empty.connect("notify::visible", self.balance_offer)
        self.notice_bar = box()
        self.notice_bar.get_style_context().add_class("orb-answers")
        card.pack_start(self.notice_bar, False, False, 0)
        card.reorder_child(self.notice_bar, 3)
        self.notice_bar.set_no_show_all(True)
        self.notice_bar.hide()
        self.answers.show_all()
        self.answers.set_no_show_all(True)
        self.answers.hide()

        self.card_bar = box()
        self.card_bar.get_style_context().add_class("orb-answers")
        card.pack_start(self.card_bar, False, False, 0)
        card.reorder_child(self.card_bar, 3)
        self.source_button = button(self.card_bar, "Open Evidence", self.open_evidence)
        self.decision_link = None
        self.decision_button = button(self.card_bar, "Review decision", self.open_review_decision)
        self.decision_button.set_tooltip_text("Read the recommendation in Shadow Mode. Nothing is saved.")
        self.decision_button.set_no_show_all(True)
        self.ask_button = button(self.card_bar, "Ask privately", lambda: self.open_review_decision(private=True))
        self.ask_button.set_no_show_all(True)
        self.ask_button.set_tooltip_text(
            "Ask Francis about this task or correct an assumption. Opens a private draft in Home."
        )
        self.to_chat_button = button(self.card_bar, "Switch to chat", self.switch_to_chat)
        self.source_note = line(self.card_bar, "", "orb-counter", True)
        self.source_note.set_line_wrap(False)
        self.source_note.set_ellipsize(Pango.EllipsizeMode.END)
        self.clear_button = button(self.card_bar, "Clear draft", self.clear_card)
        self.card_bar.show_all()
        self.card_bar.set_no_show_all(True)
        self.card_bar.hide()

    def leave_plan(self, owner):
        if self.last_card is None:
            return
        if owner.scope != self.last_card.scope or owner.window.in_destruction():
            if self.listen:
                self.listen.leave()
            if self.card_cancel is not None:
                self.card_cancel.set()
        if owner is not self.home:
            return
        from francis_plan_review import Plan

        if type(self.last_card) is not Plan:
            return
        if self.card_cancel is not None:
            self.card_cancel.set()
        self.clear_link()
        if self.card_review is not None:
            self.bubble._set_status("Home changed. Clear this draft and start again.", True)

    def clear_link(self):
        if self.listen:
            self.listen.clear(linked_only=True)
        if self.plan_marker is not None:
            marker, self.plan_marker = self.plan_marker, None
            if not self.closed:
                self.bubble._remove_saved((marker,))
        if self.card_timeout is not None:
            GLib.source_remove(self.card_timeout)
            self.card_timeout = None
        self.last_card = None
        self.decision_link = None
        self.decision_button.hide()
        self.ask_button.hide()
        self.card_bar.hide()
        self.source_button.set_tooltip_text(None)
        self.source_note.set_text("")

        if self.card_review is not None and not self.closed:
            self.show_card_actions("Local draft")

    def show_card_actions(self, note):
        self.source_note.set_text(note)
        self.source_note.set_tooltip_text(note)
        self.decision_button.set_visible(self.decision_link is not None)
        self.ask_button.set_visible(self.decision_link is not None)
        self.source_note.set_visible(self.decision_link is None)
        self.to_chat_button.set_visible(self.card_dirty)
        self.source_button.set_visible(self.last_card is not None)
        self.clear_button.set_visible(self.card_dirty or self.card_review is not None)
        self.card_bar.show()

    def clear_card(self):
        if (
            not _human_event()
            or self.closed
            or self.stopping
            or self.bubble._pending is not None
            or not (self.card_dirty or self.card_review is not None)
        ):
            return
        self.bubble.entry.set_text("")
        self.bubble.entry.grab_focus()

    def switch_to_chat(self):
        # Changing local text alone is never permission to share it.
        b = self.bubble
        if not _human_event() or self.closed or self.stopping or not self.card_dirty or b._pending is not None:
            return
        try:
            if b._answering is not None or self.store.pending_question() is not None:
                b._set_status("Clear this draft before answering the waiting question.", True)
                return
        except Exception:
            b._set_status("I couldn’t check for a pending question. Your draft stays local.", True)
            return
        self.card_dirty = False
        self.clear_link()
        b.card_mode(False)
        b._set_status("Ordinary chat · review before sending", False)
        b.entry.grab_focus()

    def release_empty(self):
        if self.card_dirty and not self.closed and not self.bubble.entry.get_text():
            self.card_dirty = False
            self.clear_link()
            self.bubble.card_mode(False)
            self.bubble._set_status("Question waiting" if self.bubble._answering is not None else "Ready", False)
        return False

    def card_link(self, ticket, *, reviewed_model=None):
        self.clear_link()
        self.last_card = ticket
        from francis_discussion import Ticket

        if reviewed_model is not None and type(ticket) is Ticket and self.card_review is None:
            self.decision_link = (ticket, reviewed_model)
        from francis_plan_review import Plan

        caption = (
            ("Open preview" if ticket.origin == "outlook" else "Open decision")
            if type(ticket) is Plan
            else "Open Evidence"
        )
        if type(ticket) is Plan and self.card_review is not None:
            caption = "Back to Home"
        self.source_button.set_label(caption)
        self.source_button.get_accessible().set_name(caption)
        self.source_button.set_tooltip_text(
            "Inspect the source before sending" if caption == "Back to Home" else ticket.source
        )
        self.show_card_actions(ticket.title if self.bubble._messages else "Only on this DGX")

        def expire():
            self.card_timeout = None
            self.clear_link()
            if self.card_review is not None:
                self.bubble._set_status("Reading expired. Clear draft and choose Discuss again.", True)
            return False

        self.card_timeout = GLib.timeout_add(ticket.remaining_ms(), expire)

    def open_review_decision(self, *, private=False):
        """Open a verified recommendation or a private question. No default action."""
        selected = self.ask_button if private else self.decision_button
        if (
            not _human_event()
            or not self.decision_link
            or self.closed
            or self.stopping
            or not selected.get_mapped()
            or not self.local_review
        ):
            return
        from francis_decision_link import resolve, BUSY, STALE

        ticket, model = self.decision_link
        b = self.bubble
        if (
            self.last_card is not ticket
            or self.card_cancel is not None
            or self.card_review is not None
            or self.card_dirty
            or self.sending
            or self.history_panel
            or b.entry.get_text()
            or b._pending is not None
            or b._answering is not None
        ):
            return
        if not self.active() or self.engine.error:
            b.set_status("Resume Francis before opening the decision.", error=True)
            return
        h = self.home if self.home and not self.home.closed else None
        try:
            if self.store.pending_question() is not None:
                b.set_status("There is a question waiting. Your review is still here.", error=True)
                return
            if h is None:
                from francis_home_view import Home

                h = Home(
                    model,
                    app=self.app,
                    center=self,
                    read=self.read,
                    controls=self.present,
                    scope=ticket.scope,
                    selected=ticket.key,
                    tab="shadow",
                    decision=ticket,
                )
                self.home = h
            elif not private:
                # Do not return through reload's normal first-item fallback.
                h.view = resolve(ticket, model, h)
                h.tab = "shadow"
                try:
                    h.draw()
                    resolve(ticket, model, h)
                except (ValueError, OSError, RuntimeError, KeyError, TypeError):
                    h.unavailable()
                    raise
            if private:
                # Do not redraw Focus. Its expiring Back link belongs to the
                # current view, not to the transient local answer.
                from francis_counsel_view import open_review

                resolve(ticket, model, h)
                h.present()
                open_review(h, ticket)
                if not h.dialog:
                    raise ValueError(STALE)
                b._hide()
                return
            b._hide()
            h.present()
        except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
            if isinstance(exc, ValueError) and exc.args == (BUSY,):
                b.set_status(BUSY, error=True)
            else:
                self.clear_link()
                b.set_status(STALE, error=True)

    def open_evidence(self, *, focus_only=False):
        if not _human_event() or self.closed or self.stopping or self.card_cancel is not None:
            return
        ticket = self.last_card
        if ticket is None:
            return
        from francis_plan_review import Plan

        if type(ticket) is Plan:
            return self.return_plan(ticket, focus_only)
        if self.home and not self.home.closed and self.home.dialog:
            self.home.present()
            return
        from francis_discussion import STALE
        from francis_workspace import Workspace

        try:
            if self.home and not self.home.closed:
                model = self.home.model
                if self.home.assume or self.home.covering or self.home.comparing:
                    self.bubble.set_status("Finish the preview in Home before returning to this card.", error=True)
                    return
            elif self.decision_link and self.decision_link[0] is ticket:
                model = self.decision_link[1]
            elif self.card_review and self.card_review[0] is ticket:
                model = self.card_review[1]
            else:
                model = Workspace()
            ticket.validate(model)
            if not self.home or self.home.closed:
                from francis_home_view import Home

                self.home = Home(
                    model,
                    app=self.app,
                    center=self,
                    read=self.read,
                    controls=self.present,
                    scope=ticket.scope,
                    selected=ticket.key,
                )
            h = self.home
            # Do not silently cross workspaces if the operator has moved on.
            if h.scope != ticket.scope:
                self.bubble.set_status("Return to the original workspace in Home first.", error=True)
                return
            h.selected = ticket.key
            h.tab = "focus"
            h.reload()
            if not h.view or h.view["key"] != ticket.version or h.selected != ticket.key:
                raise ValueError(STALE)
            ticket.validate(h.model)
            self.bubble._hide()
            h.present()
            if not focus_only:
                h.evidence()
        except (KeyError, ValueError, OSError, RuntimeError):
            self.clear_link()
            self.bubble.set_status(STALE, error=True)

    def starters_ready(self, status):
        story = status.get("map_story")
        return bool(
            self.active()
            and self.story_owner
            and self.story_owner == status.get("pid")
            and isinstance(story, dict)
            and story.get("state") == "current"
            and isinstance(story.get("port"), str)
            and re.fullmatch("[0-9a-f]{24}", story["port"])
            and getattr(self.engine, "pending", True) is None
            and not self.sending
        )

    def prepare_starter(self, button):
        # Only fill a blank editor on a direct owner gesture. The ordinary
        # Send action remains the sole path to chat and guide requests.
        b = self.bubble
        if (
            not _human_event()
            or not button.get_mapped()
            or button not in b.empty.starters
            or b._messages
            or b.entry.get_text()
            or b._pending is not None
            or not self.starters_ready(self.read() or {})
            or self.store.pending_question() is not None
        ):
            return
        b.entry.set_text(button.get_label())
        b.entry.grab_focus()

    def open_history(self, *_):
        if not self.local_review or not _human_event() or self.closed or self.stopping:
            return
        if self.history_panel:
            self.history_panel.window.present()
            return
        if self.home and not self.home.closed and self.home.dialog:
            self.home.present()
            return
        try:
            self.stop_introduction()
            if self.listen:
                self.listen.clear()
            from francis_history import History

            self.history_panel = History(self)
        except (ImportError, ValueError, OSError, RuntimeError):
            self.bubble.set_status("Local history unavailable.", True)

    def home_key(self, _window, event):
        if (
            self.local_review
            and event.state & Gtk.accelerator_get_default_mod_mask() == Gdk.ModifierType.CONTROL_MASK
            and event.keyval in (Gdk.KEY_k, Gdk.KEY_K)
            and _human_event()
        ):
            self.open_home()
            if (
                not self.closed
                and not self.stopping
                and not self.history_panel
                and self.home
                and not self.home.closed
                and not self.home.dialog
            ):
                self.home.open_room()
            return True
        if (
            self.local_review
            and event.state & Gtk.accelerator_get_default_mod_mask() == Gdk.ModifierType.CONTROL_MASK
            and event.keyval in (Gdk.KEY_m, Gdk.KEY_M)
            and _human_event()
        ):
            self.open_home("memory")
            return True
        if (
            event.state & Gtk.accelerator_get_default_mod_mask() == Gdk.ModifierType.CONTROL_MASK
            and event.keyval in (Gdk.KEY_h, Gdk.KEY_H)
            and _human_event()
        ):
            if _window is self.bubble.window and self.last_card is not None:
                self.open_evidence(focus_only=True)
            else:
                self.open_home()
            return True
        return False

    def open_home(self, tab=None):
        # Pure navigation. No arm, send, dispatch or automatic memory capture.
        if self.closed or self.stopping:
            return
        if self.history_panel:
            self.history_panel.window.present()
            return
        try:
            # The compact controls are transient for the always-above Orb.
            # Some window managers otherwise keep them over Home's actions.
            from_controls = self.window.is_active()
            if not self.home or self.home.closed:
                from francis_home_view import Home

                self.home = Home(app=self.app, center=self, read=self.read, controls=self.present, tab=tab or "focus")
            if tab == "outlook" and not self.home.dialog:
                getattr(self.home, "start_absence", self.home.absence)()
            self.home.present(tab)
            if from_controls and self.home.window.get_visible():
                self.window.iconify()
        except (ImportError, ValueError, OSError, RuntimeError):
            self.message("Home could not open. Your conversation stays available.", True)

    def conversation(self):
        if not _human_event():
            return
        self.window.iconify()
        self.bubble._open_from_user()

    def _yield_to_reply(self, *_):
        if not _human_event() or not self.bubble.window.get_visible():
            return

        def finish():
            if (
                not self.closed
                and not self.stopping
                and self.bubble.window.get_mapped()
                and self.window.get_mapped()
                and self.window.get_sensitive()
            ):
                self.window.iconify()
            return False

        GLib.idle_add(finish)

    def typing(self, *_):
        self.edit_serial += 1
        self.last_input_at = time.monotonic()
        # Changing even one character revokes the link to an offered question.
        if self.card_review is not None:
            self.card_review = None
            self.card_dirty = True
            self.clear_link()
            self.bubble.card_mode(True, edited=True)
            self.show_card_actions("Edited")
            self.bubble._set_status("Local edit · switch to chat to send", False)
        elif self.last_card is not None:
            self.clear_link()
        if self.card_dirty and not self.bubble.entry.get_text():
            # A paste or replacement can transiently empty the GtkTextBuffer.
            GLib.idle_add(self.release_empty)
        if self._discussion:
            self.bubble.set_status("Ordinary chat. No question attached.")
        self._discussion = None
        self.typing_until = self.clock() + 20

    def link_windows(self):
        # A notification layer outranks ordinary "always on top" windows
        # in Mutter. Link only our three windows to their own overlay.
        if self.closed or self.stopping:
            return
        data = self.read() or {}
        pid = data.get("pid")
        if self.overlay is not None:
            if not self.overlay.is_destroyed() and (not pid or pid == self.story_owner):
                return
            self.overlay = None
            self.story_owner = None
            self.disconnect_story()
            self.bubble.glide_window = None
            self.link_attempts = 0
            self.link_due = None
        if not self.link_job:
            if type(pid) is not int or pid <= 1 or (self.link_due and time.monotonic() < self.link_due):
                return
            self.link_pid = pid
            self.link_attempts += 1
            # A slow session manager must not cost the operator the map
            # for the rest of this login. Only one identity job at a time.
            self.link_due = time.monotonic() + (10.0 if self.link_attempts >= 6 else 0.35)
            self.link_job = self.worker.submit(overlay_id, self.binding, pid)
        if not self.link_job.done():
            return
        future, self.link_job = self.link_job, None
        try:
            from gi.repository import GdkX11

            xid = future.result()
            if not xid or pid != self.link_pid:
                return
            screen = self.window.get_display()
            self.overlay = GdkX11.X11Window.foreign_new_for_display(screen, xid)
            if not self.overlay:
                return
            self.story_owner = data.get("pid")
            if (data.get("glide") or {}).get("version") == 1:
                self.tracking_until = 0.0
                self.bubble.glide_window = self.travel_center
            self.bind_story()

            def follow(win):
                if self.overlay and not self.overlay.is_destroyed():
                    win.get_window().set_transient_for(self.overlay)

            for win in (self.window, self.bubble.toggle, self.bubble.window):
                if not getattr(self, "follow_connected", False):
                    win.connect("realize", follow)
                if win.get_realized():
                    follow(win)
            self.follow_connected = True
            self.link_attempts = 0
        except Exception:
            # A missing hint must not prevent startup or safe close.
            return

    def travel_center(self, refresh):
        # Read only our own paired transparent window during an active glide.
        # No polling of desktop input or use of a previous session's origin.
        now = time.monotonic()
        if refresh:
            data = self.read() or {}
            glide = data.get("glide") or {}
            if (
                data.get("pid") == self.story_owner
                and not data.get("galaxy_open")
                and glide.get("moving")
                and glide.get("available")
            ):
                self.tracking_until = now + 0.34
            else:
                self.tracking_until = 0.0
                # Reuse Reply's status notifications, never its frame loop.
                # The first landing is read before Reply anchors and clears
                # its travel source. Let that finish before Home sees it.
                settle = getattr(self.home, "_settle_reading", None)
                if settle and data.get("compact_position"):
                    if self.bubble._flight is not None:
                        GLib.idle_add(settle, data)
                    else:
                        settle(data)
        if not self.closed and now < self.tracking_until and self.overlay and not self.overlay.is_destroyed():
            ok, x, y = self.overlay.get_origin()
            if ok and self.overlay.get_width() == 108 and self.overlay.get_height() == 108:
                return x + 54, y + 54

    def layer(self):
        # On GNOME the expanded map uses the above layer. Keep this a
        # normal taskbar window, and join that layer only while expanded.
        data = self.read()
        above = bool(data and data.get("galaxy_open") is True)
        if self.above_map != above:
            self.above_map = above
            self.window.set_keep_above(above)
        # Share the existing status reading. Older Home instances have no
        # callback. Never make layout follow every frame of a glide.
        settle = getattr(self.home, "_settle_reading", None)
        if settle:
            settle(data)

    def present(self):
        if self.closed:
            return
        self.layer()
        self.window.deiconify()
        self.window.present()

    def stop_introduction(self, *_):
        self.intro_serial += 1
        if self.intro_timer:
            GLib.source_remove(self.intro_timer)
            self.intro_timer = 0
        job, self.reply_voice = self.reply_voice, None
        if self.listen:
            self.listen.sync()
        if job is not None:
            job.cancel()
            if not self.closed and not self.bubble._closed:
                self.bubble._set_status("Voice stopped.", False)
        return False

    def preview_voice(self):
        self.stop_introduction()
        return self.speaker.preview()

    def stop_audio(self):
        self.stop_introduction()
        self.speaker.stop()

    def intro_allowed(self):
        return (
            not self.closed
            and not self.stopping
            and not self.bubble._closed
            and self.bubble.window.get_mapped()
            and not self.history_panel
            and self.active()
            and not self.quiet()
            and not self.engine.error
        )

    def introduce(self, serial):
        # Called on GTK after an exact, standalone command has been saved.
        if serial != self.intro_serial or self.closed or self.bubble._closed:
            return
        b = self.bubble
        if not self.intro_allowed():
            b._set_status("Voice paused or quiet. Open Reply and try again when active.", True)
            return
        try:
            from francis_rehearsal import Introduction

            job = Introduction(self.binding)
        except (OSError, ImportError, RuntimeError, ValueError):
            b._set_status("Local voice unavailable.", True)
            return
        self.start_reply_voice(job)

    def start_reply_voice(self, job):
        b = self.bubble
        if self.reply_voice is not None or not self.intro_allowed():
            return
        try:
            self.speaker.stop()
            self.reply_voice = job
            job.start()
        except (OSError, ImportError, RuntimeError, ValueError):
            self.reply_voice = None
            b._set_status("Local voice unavailable.", True)
            return
        if self.listen:
            self.listen.sync()
        last = None

        def poll():
            nonlocal last
            if self.reply_voice is not job:
                return False
            if not self.intro_allowed() or (
                self.listen and getattr(job, "requires_answer", False) is True and not self.listen.ready()
            ):
                self.intro_timer = 0
                self.stop_introduction()
                return False
            done = job.done.is_set()
            if done or job.note != last:
                last = job.note
                b._set_status(last, done and not job.succeeded)
                update(self.voice_note, last)
            if not done:
                return True
            self.reply_voice = None
            self.intro_timer = 0
            if self.listen:
                self.listen.sync()
            return False

        self.intro_timer = GLib.timeout_add(100, poll)

    def say_status(self, state, note):
        if not self.closed:
            update(self.voice_note, note)
        return False

    def message(self, text, failed=False):
        update(self.feedback, text)
        css = self.feedback.get_style_context()
        (css.add_class if failed else css.remove_class)("error")

    def edit(self, **options):
        if self.changing:
            return False
        ok = self.engine.configure(**options)
        self.message("Saved on this desktop." if ok else self.engine.error, not ok)
        self.apply()
        return ok

    def save(self):
        value = self.goal.get_text().strip()
        if not value:
            self.message("Enter a goal or choose Forget.", True)
            return
        # Saving a goal is a distinct choice from remembering an app category.
        if self.engine.pending and self.engine.pending.kind == "context":
            self.speaker.stop_question()
        self.edit(goal=value)

    def forget(self):
        if self.edit(goal=""):
            self.goal.set_text("")
            self.message("Saved goal removed from this desktop.")

    def reset_topics(self):
        ok = self.engine.reset_ignored()
        self.message("Topic choices reset. Question limits still apply." if ok else self.engine.error, not ok)
        self.apply()

    def mute(self):
        self.stop_audio()
        self.edit(muted=not self.engine.prefs.muted)

    def snooze(self):
        self.stop_audio()
        ok = self.engine.snooze(0 if self.engine.prefs.snoozed_until > self.clock() else 3600)
        self.message("Quiet setting saved." if ok else self.engine.error, not ok)
        self.apply()

    def apply(self):
        if self.coordinator and not self.active():
            self.coordinator.reset()
        if self.coordinator and hasattr(self.coordinator, "awareness"):
            self.coordinator.awareness.forget_app()
        if self.card_cancel is not None and not self.active():
            self.card_cancel.set()
        self._discussion = None
        p = self.engine.prefs
        self.generation += 1
        self.sync_layout(reload=True)
        self.attention.pause(self.read())
        self.sample = None
        self.last_category = None
        self.changing = True
        try:
            for key, w in self.switches.items():
                w.set_active(getattr(p, key))
            for k, w in zip(("quiet_start", "quiet_end"), self.hours):
                w.set_active(getattr(p, k))
            self.voices.set_active_id(p.voice_id)
            self.pace.set_value(p.pace)
            self.limit.set_value(p.daily_limit)
        finally:
            self.changing = False
        self.speaker.configure(
            enabled=(p.narrate or p.voice and p.questions) and not p.muted and not self.engine.error,
            voice=p.voice_id,
            pace=p.pace,
        )
        self.mute_button.set_label("Resume" if p.muted else "Pause")
        self.show_pending()
        self.sync_notice()
        self.status()

    def active(self):
        p = self.engine.prefs
        return not (p.muted or self.clock() < p.snoozed_until or self.stopping or self.closed)

    def status(self):
        p = self.engine.prefs
        paused = not self.active()
        if paused or not p.voice or not p.questions or self.engine.error or self.quiet():
            # Quiet can start in the middle of a question. Keep an ordinary
            # invitation and its draft available without interrupting a preview.
            self.speaker.stop_question()
        if self.engine.pending and self.engine.pending.kind == "context" and not self.current_offer():
            self._withdraw_purpose()
        if self.engine.pending and self.engine.pending.kind == "work" and not self.current_offer():
            # Quiet hours can start with a question already on screen.
            # Withdraw that interruption without dismissing the underlying work.
            self.engine.dismiss(self.engine.pending)
            self.speaker.stop_question()
            self.show_pending()
            self.sync_notice()
        self.snooze_button.set_label("End quiet time" if self.clock() < p.snoozed_until else "Quiet for 1 hour")
        update(
            self.state,
            "Paused"
            if paused
            else "Available when you need me"
            if not p.questions
            else "Quiet hours"
            if self.quiet()
            else "Questions enabled",
        )
        update(
            self.state_note,
            "Reply shortcuts paused. Check private storage and reopen Francis."
            if self.holds and self.holds.error
            else "Minimize to keep Francis running. Close to quit the Orb and chat.",
        )
        if self.engine.error:
            if self.speaker.enabled:
                self.speaker.mute()
            self.message(self.engine.error, True)
        s = self.sample
        update(
            self.context_label,
            "App context is off"
            if not p.context
            else "Context paused"
            if paused
            else "Checking app category…"
            if not s
            else (
                "Recent activity   ·   " + s.category.capitalize()
                if s.available and not s.quiet and 0 <= time.monotonic() - s.observed < 8
                else "Quiet   ·   " + s.reason
                if s.quiet
                else "Checking app category…"
            ),
        )
        badge = "Paused" if paused else "Context on" if p.context else "Hermes"
        if self.bubble.pin.get_active():
            badge += " · Pinned"
        update(self.bubble.kicker, badge)
        label = "Reply · Context on" if p.context and not paused else "Reply"
        if (self.notice_prompt or self.notice) and p.questions and not paused and not self.quiet():
            label = "Reply · Needs you"
        elif self.engine.pending and p.questions and not paused and not self.quiet() and self.current_offer():
            label = "Reply · Question"
        if self.bubble.toggle_button.get_label() in (
            "Reply",
            "Reply · Context on",
            "Reply · Needs you",
            "Reply · Question",
        ):
            if label != self.bubble.toggle_button.get_label():
                self.bubble.toggle_button.set_label(label)
                self.bubble.toggle_button.set_tooltip_text(label)
        if self.engine.pending and self.clock() - self.prompt_time > 600:
            self.dismiss()

    def quiet(self):
        p = self.engine.prefs
        h = time.localtime(self.clock()).tm_hour
        return (
            p.quiet_start <= h < p.quiet_end if p.quiet_start < p.quiet_end else h >= p.quiet_start or h < p.quiet_end
        )

    def balance_offer(self, *_):
        # Use the invitation's space only when the transcript is empty.
        # New messages, search and drafts keep their usual space.
        empty = self.bubble.empty
        fill = bool(self.work_question.get_visible() and empty.get_visible() and not empty.discussion)
        area = empty.get_parent()
        area.set_no_show_all(fill)
        if fill:
            area.hide()
        else:
            area.show_all()
        self.offer_slot.set_vexpand(fill)

    def remember_activity(self, expected):
        # The chip may have changed between press and release. A chat reply,
        # including one about this activity, is never consent to store it.
        if not _human_event() or not expected or expected.kind != "context":
            return
        if self.current_offer() != expected or not self.engine.prefs.context:
            return
        self.acknowledge()
        if self.engine.error or expected.context_kind not in self.engine.prefs.understood:
            self.bubble.set_status("I couldn’t save that preference.", True)
        else:
            self.bubble.set_status("I’ll skip general questions about " + expected.context_kind + ".")

    def show_pending(self):
        question = self.engine.pending
        self.question_box.set_visible(bool(question))
        self.answers.set_visible(bool(question))
        work = bool(question and question.kind == "work")
        familiar = question if question and question.kind == "context" else None
        if self._purpose and self._purpose.question is not familiar:
            self.speaker.stop_question()
            self._purpose = None
            self.bubble._clear_purpose()
        if familiar != self.remember_offer:
            if self.remember_button:
                self.remember_button.destroy()
            self.remember_offer = familiar
            self.remember_button = None
            if familiar:
                w = button(
                    self.offer_slot,
                    "Remember " + familiar.context_kind + " on this DGX",
                    lambda: self.remember_activity(familiar),
                )
                w.set_tooltip_text(
                    "Skip general questions about this activity. Only the category is saved. Reset it in Francis controls."
                )
                w.show_all()
                self.remember_button = w
        binding = (question, self.notice_prompt) if work and self.notice_prompt and self.holds else None
        if binding != self.offer_binding:
            if self.offer_hour:
                self.offer_hour.destroy()
            self.offer_hour = None
            self.offer_binding = binding
            if binding:
                # Bind the specific question at button construction, never
                # the question that happens to be active on mouse release.
                self.offer_hour = button(self.answers, "Hide 1h", lambda: self.hide_hour(binding[1], binding[0]))
                self.offer_hour.set_tooltip_text(_HIDE_NOTE)
                self.answers.reorder_child(self.offer_hour, 1)
                self.offer_hour.show_all()
        self.work_heading.set_visible(work)
        inline = bool(familiar and not self.bubble._has_purpose())
        self.work_question.set_visible(work or inline)
        self.offer_slot.set_visible(bool(question))
        self.balance_offer()
        style = self.reply_action.get_style_context()
        (style.add_class if work else style.remove_class)("work-review")
        self.answers.get_children()[-1].set_tooltip_text(
            "Silence questions about blockers, input requests and dates"
            if question and question.kind in ("blocked", "work")
            else None
        )
        self.work_question.set_text(question.text if work or inline else "")
        self.reply_action.set_label("Review" if work else "Discuss")
        if question:
            self.notice_bar.hide()
        if not work:
            self.notice_prompt = None
        if question:
            context = question.kind == "context"
            note = " Remember saves this category as familiar on this DGX." if context else ""
            self.question.set_text(question.text + note)
            self.understood.set_label("Remember " + question.context_kind if context else "Understood")

    def _purpose_current(self, q):
        # Short, session-only lease extended by fresh app observations or a
        # verified visit to our own UI. Never retain a window ID or title.
        p = self._purpose
        if not p or p.question is not q or self.quiet() or not self.engine.prefs.context:
            return False
        if (
            p.generation != getattr(self, "generation", None)
            or p.scope != self._work_scope()
            or not 0 <= time.monotonic() - p.seen <= MAX_GAP
        ):
            return False
        work = getattr(self.coordinator, "awareness", None)
        link = getattr(work, "connection", None)
        return not (p.app and link and link.scope == p.scope and link.app == p.app)

    def _withdraw_purpose(self):
        q = self.engine.pending
        if q and q.kind == "context":
            # This is not consent or a permanent dismissal. The original
            # daily budget and unrelated work notices remain unchanged.
            self.engine.dismiss(q)
            self.show_pending()

    def current_offer(self):
        q = self.engine.pending
        if q and q.kind == "work" and self.quiet():
            return None
        if q and q.kind == "context" and not self._purpose_current(q):
            return None
        if q and self.active() and not self.engine.error and 0 <= self.clock() - self.prompt_time < 600:
            return q

    def discuss(self):
        # The human-only Discuss button never sends a message. Bind one exact draft
        # to this offer. Conversational edits, including undo, are ordinary chat.
        q = self.current_offer()
        if not q:
            return
        if q.kind == "work":
            self.open_notice(self.notice_prompt)
            return
        if q.kind == "context":
            self.present()
            self.goal.grab_focus()
            return
        b = self.bubble
        if q.kind not in _DISCUSS:
            return
        if b.entry.get_text() or b._pending is not None or self.sending or self.store.pending_question() is not None:
            b.set_status("Your draft or pending reply is preserved. Choose Discuss again when ready.")
            return
        b.entry.set_text(_DISCUSS[q.kind])
        self._discussion = q.token
        b.entry.grab_focus()
        b.set_status(
            "Send unchanged to include the question and Hive counts. Edit for ordinary chat."
            if self.engine.prefs.chat_context
            else "Send this draft without question context. Edit for ordinary chat."
        )

    def dismiss(self, never=False):
        self._discussion = None
        if self.engine.pending:
            self._quiet_notice(self.notice_prompt)
            self.engine.dismiss(self.engine.pending, never=never)
        self.speaker.stop_question()
        self.show_pending()

    def acknowledge(self):
        self._discussion = None
        q = self.current_offer()
        if q:
            self.engine.answer(q)
        self.speaker.stop_question()
        self.show_pending()

    def outgoing(self, text=None):
        # A pending offer alone grants neither permission to share it nor evidence
        # of an answer. Keep the offer token local, never in the transport dict.
        p = self.engine.prefs
        data = {}
        q = self.current_offer()
        linked = bool(q and q.kind in _DISCUSS and self._discussion == q.token and text == _DISCUSS[q.kind])
        self._discussion = None
        if self.active() and p.chat_context:
            if linked:
                data["question"] = q.kind
            if p.goal:
                data["goal"] = p.goal
            if p.context and self.last_category:
                when, kind = self.last_category
                if 0 <= self.clock() - when <= 60:
                    data["recent_category"] = kind
        if self.active() and p.chat_context and p.context:
            role = self.attention.approved_role()
            if role:
                data["reviewed_role"] = role
                data.pop("recent_category", None)
        self.attention.hold(self.read())
        self.speaker.stop()
        self._inflight[id(data)] = (data, q.token if linked else None)
        self.sending = True
        return data

    def finish_send(self, accepted, extra=None):
        # The bubble can accept another message while a prior model call runs.
        # The surface returns the same dict by identity, even when it was empty.
        if extra is None and len(self._inflight) == 1:
            # Legacy one-turn callers provide no proof of a matching question.
            self._inflight.clear()
            self.sending = False
            return False
        turn = self._inflight.pop(id(extra), None)
        if turn is None:
            return False
        self.sending = bool(self._inflight)
        q = self.current_offer()
        if accepted is True and q and q.kind in _DISCUSS and turn[1] == q.token:
            self.acknowledge()
        return False

    def sense(self, p):
        if p.context:
            s, contact = self.attention.sense(self.binding)
            return s.permits(), s, contact
        return desktop.ready(self.binding), None, None

    def card_available(self):
        """A map request can populate an empty local draft, never replace one."""
        b = self.bubble
        return bool(
            self.local_review
            and self.active()
            and not self.engine.error
            and not self.history_panel
            and not self.card_dirty
            and self.card_review is None
            and not b.entry.get_text()
            and b._pending is None
            and not self.sending
            and b._answering is None
            and b._waiting is not True
            and self.card_cancel is None
            and self.store.pending_question() is None
        )

    def prepare_card(self, board, key):
        from francis_discussion import Ticket
        from francis_workspace import Workspace

        model = self.home.model if self.home and not self.home.closed else Workspace()
        return Ticket(model, model.snapshot(board), key), model

    def present_card(self, ticket, model):
        # The caller just checked for an empty draft, pending questions,
        # the original deadline and both board readings on this GTK turn.
        b = self.bubble
        b._collapsed = False
        b._preview()
        b.toggle.hide()
        b.window.show_all()
        b._follow()
        b.window.present()
        return self.offer_local(ticket, model)

    def disconnect_story(self):
        if getattr(self, "card_source", None):
            GLib.source_remove(self.card_source)
        self.card_source = None
        channel.discard(self)
        if self.inbox:
            self.inbox.close()
        self.channel_id = self.inbox = self.pair_stamp = None
        self.pair_retry = self.pair_count = 0
        self.guarded = self.want_guard = False
        self.last_prepare = -1.0

    def story_readable(self, fd, conditions):
        # The ordinary status tick runs every 800 ms. Wake only on a real
        # packet so two round trips don't add two ticks to the click.
        sock = self.inbox
        if sock is None or sock.fileno() != fd:
            return False
        if conditions & (GLib.IO_ERR | GLib.IO_HUP | GLib.IO_NVAL):
            self.disconnect_story()
            return False
        try:
            self.poll_discussion()
        except Exception:
            self.disconnect_story()
            return False
        return self.inbox is sock

    def bind_story(self):
        status = self.read() or {}
        story = status.get("map_story")
        port = story.get("port") if isinstance(story, dict) else None
        if (
            not self.story_owner
            or self.story_owner != status.get("pid")
            or type(port) is not str
            or not re.fullmatch("[0-9a-f]{24}", port)
        ):
            self.disconnect_story()
            return
        now = time.monotonic()
        peer = (self.story_owner, port)
        if self.channel_id != peer:
            self.disconnect_story()
            self.channel_id = peer
        # Only the prior version omits this field. Unknown newer versions
        # cannot silently select an older path, nor can this peer downgrade.
        if "review_protocol" in story and story["review_protocol"] != 2:
            self.disconnect_story()
            return
        wants = story.get("review_protocol") == 2 or getattr(self, "guard_peer", None) == peer
        if wants and not self.want_guard:
            self.disconnect_story()
            self.channel_id = self.guard_peer = peer
            self.want_guard = True
        if now < self.pair_retry:
            return
        self.pair_count += 1
        self.pair_retry = now + (0.7 if self.pair_count < 4 else 10.0)
        try:
            if not self.inbox:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                self.inbox = sock
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
                sock.setblocking(False)
                sock.bind("\0francis-reply-" + secrets.token_hex(12))
                sock.connect("\0francis-map-" + port)
                if self.want_guard and getattr(self, "timer", None):
                    self.card_source = GLib.io_add_watch(
                        sock.fileno(),
                        GLib.PRIORITY_DEFAULT,
                        GLib.IO_IN | GLib.IO_ERR | GLib.IO_HUP | GLib.IO_NVAL,
                        self.story_readable,
                    )
            self.pair_stamp = str(now)
            self.inbox.send((("pair2 " if self.want_guard else "pair ") + self.pair_stamp).encode("ascii"))
        except OSError:
            if self.card_source:
                GLib.source_remove(self.card_source)
            self.card_source = None
            if self.inbox:
                self.inbox.close()
            self.inbox = self.pair_stamp = None

    def poll_discussion(self):
        if not self.inbox:
            return
        channel.expire(self, time.monotonic())
        for _ in range(4):
            try:
                data, cred, flags, address = self.inbox.recvmsg(240, socket.CMSG_SPACE(12))
                if flags or not cred:
                    continue
                level, kind, info = cred[0]
                if (level, kind) != (socket.SOL_SOCKET, socket.SCM_CREDENTIALS):
                    continue
                pid, uid, _ = struct.unpack("3i", info)
                if (
                    pid != self.story_owner
                    or uid != os.getuid()
                    or not self.channel_id
                    or address != ("\0francis-map-" + self.channel_id[1]).encode("ascii")
                ):
                    continue
                packet = data.decode("ascii").split()
                if len(packet) == 2 and packet[0] == ("paired2" if self.want_guard else "paired"):
                    if (
                        self.pair_stamp
                        and self.pair_stamp == packet[1]
                        and 0 <= time.monotonic() - float(packet[1]) < 2
                    ):
                        self.guarded = self.want_guard
                        self.pair_stamp = None
                        self.pair_retry = float("inf")
                    continue
                if self.pair_stamp or self.pair_retry != float("inf"):
                    continue
                if self.want_guard:
                    channel.process(self, packet, time.monotonic)
                    continue
                when, board, card = packet
                self.open_discussion(dict(time=float(when), board=board, task=card))
                return
            except BlockingIOError:
                return
            except (ValueError, struct.error):
                continue
            except OSError:
                self.disconnect_story()
                return

    def guide_from_window(self, request):
        if not _human_event():
            return
        self.window.iconify()
        self.worker.submit(self.request_story, request)

    def request_story(self, text):
        """Local UI request only. Never execute a reply or an approval."""
        import francis_companion as companion

        status = self.read() or {}
        data = status.get("map_story") or {}
        if not isinstance(data, dict):
            return
        command = companion.story_intent(text, active=data.get("active") is True)
        if not command:
            return
        if command != "stop" and not self.active():
            self.bubble.set_status("Francis is paused. Resume from the taskbar to start a story.")
            return
        name = data.get("port")
        if (
            not self.story_owner
            or self.story_owner != status.get("pid")
            or not isinstance(name, str)
            or not re.fullmatch("[0-9a-f]{24}", name)
        ):
            self.bubble.set_status("The map is not ready for a story yet.")
            return
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
                s.settimeout(0.12)
                s.sendto((command + " " + str(time.monotonic())).encode("ascii"), "\0francis-map-" + name)
        except OSError:
            self.bubble.set_status("The map did not receive the request.")

    def open_plan(self, owner, key, *, expected=None):
        """Owner-only link. A map packet cannot choose a local workspace."""
        if (
            not _human_event()
            or self.closed
            or self.stopping
            or self.history_panel
            or not self.local_review
            or owner is not self.home
            or owner.closed
            or owner.dialog
            or not owner.view
            or owner.scope != owner.view["scope"]
            or owner.tab not in ("focus", "shadow", "outlook")
            or (owner.tab == "outlook" and owner.comparing)
            or (owner.tab != "outlook" and owner.selected != key)
        ):
            return False
        b = self.bubble
        from francis_plan_review import Plan, scenario, BASE

        if (
            type(self.last_card) is Plan
            and self.card_review is not None
            and self.last_card is self.card_review[0]
            and self.last_card.key == key
            and self.last_card.matches(owner)
            and b.entry.get_text() == self.last_card.text
            and b._pending is None
        ):
            self.last_card.validate(owner.model)
            b._open_from_user()
            return True
        if (
            self.card_dirty
            or b.entry.get_text()
            or b._pending is not None
            or self.sending
            or self.store.pending_question() is not None
        ):
            owner.footer.set_text("Finish or clear the existing draft or question in Reply first.")
            return False
        choice = scenario(owner) if owner.tab == "outlook" else BASE
        ticket = Plan.open(owner.model, owner.view, key, owner.tab, choice, expected)
        owner.selected = key
        b._collapsed = False
        b._preview()
        b.toggle.hide()
        b.window.show_all()
        b._follow()
        b.window.present()
        return self.offer_local(ticket, owner.model)

    def return_plan(self, ticket, focus_only):
        from francis_plan_review import STALE

        h = self.home
        try:
            if self.last_card is not ticket or not ticket.matches(h):
                raise ValueError(STALE)
            ticket.validate(h.model)
            if self.card_review is not None:
                # Inspecting the origin before Send must keep the exact link.
                self.bubble._hide()
                h.present()
                return
            target = "focus" if focus_only else "outlook" if ticket.origin == "outlook" else "shadow"
            h.selected = ticket.key
            h.tab = target
            h.reload()
            if not h.view or h.view["key"] != ticket.version or h.selected != ticket.key:
                raise ValueError(STALE)
            ticket.validate(h.model)
            self.bubble._hide()
            h.present()
            if target == "outlook":
                selected = h.selected_projection

                def reveal():
                    if (
                        not h.closed
                        and h.tab == "outlook"
                        and selected is not None
                        and h.selected_projection is selected
                        and selected.get_mapped()
                    ):
                        pos = selected.translate_coordinates(h.body, 0, 0)
                        if pos:
                            h.scroll.get_vadjustment().set_value(pos[1])
                    return False

                GLib.timeout_add(100, reveal)
        except (KeyError, TypeError, ValueError, OSError, RuntimeError):
            self.clear_link()
            self.bubble.set_status(STALE, error=True)

    def open_discussion(self, draft, *, reading=None):
        if not self.local_review or self.closed or self.stopping or self.history_panel:
            return
        if not isinstance(draft, dict):
            return
        when = draft.get("time")
        board, key = draft.get("board"), draft.get("task")
        if (
            type(when) not in (float, int)
            or not 0 <= time.monotonic() - when < 3
            or when == self.story_draft
            or board not in ("default", "artcraft-repairs")
            or type(key) is not str
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", key)
        ):
            return
        self.story_draft = when
        b = self.bubble
        manual = reading is not None and _human_event() and hasattr(b, "_open_from_user")
        if not manual:
            b._collapsed = False
            b._preview()
            b.toggle.hide()
            b.window.show_all()
            b._follow()
            b.window.present()
        if (
            self.card_dirty
            or b.entry.get_text()
            or b._pending is not None
            or self.sending
            or self.store.pending_question() is not None
        ):
            if manual:
                b._open_from_user()
                self._yield_to_reply()
            b.set_status("Your current draft or pending reply is preserved. Choose Discuss again when ready.")
            return
        from francis_discussion import Ticket, STALE
        from francis_workspace import Workspace

        try:
            model = self.home.model if self.home and not self.home.closed else Workspace()
            if reading is not None and (
                not self.home
                or self.home.closed
                or self.home.scope != board
                or reading["scope"] != board
                or self.home.selected != key
            ):
                raise ValueError(STALE)
            ticket = Ticket(model, reading if reading is not None else model.snapshot(board), key)
        except (ValueError, RuntimeError, OSError, KeyError):
            if manual and self.home and not self.home.closed:
                self.home.footer.set_text(STALE)
            else:
                b.set_status(STALE, error=True)
            return
        if manual:
            # Acknowledge the direct operator gesture once. Yield Home before
            # presenting Reply so a later minimize cannot clear keyboard focus.
            self.home.window.iconify()
            b._open_from_user()
            self._yield_to_reply()
        return self.offer_local(ticket, model)

    def offer_local(self, ticket, model):
        b = self.bubble
        self._discussion = None
        b.entry.set_text(ticket.text)
        self.card_review = (ticket, model)
        b._show_discussion(ticket.title, ticket.source)
        b.card_mode(True)
        self.card_link(ticket)
        if self.listen:
            self.listen.bind_card(ticket)
        b._set_status("Local review · Send to check", False)
        b.entry.grab_focus()
        return True

    def follow_story(self):
        status = self.read() or {}
        s = status.get("map_story") or {}
        self.bubble._set_starters(self.starters_ready(status))
        if not self.story_owner or self.story_owner != status.get("pid") or not isinstance(s, dict):
            s = {}
        if s.get("state") == "current":
            if (
                self.channel_id != (self.story_owner, s.get("port"))
                or ("review_protocol" in s and s["review_protocol"] != 2)
                or (s.get("review_protocol") == 2 and not self.want_guard)
            ):
                self.disconnect_story()
            self.poll_discussion()
            if not self.inbox or time.monotonic() >= self.pair_retry:
                self.bind_story()
        elif self.pending_card is not None:
            channel.discard(self)
        speaking = (
            self.reply_voice is None
            and not self.engine.error
            and self.engine.prefs.narrate
            and self.active()
            and not self.quiet()
            and s.get("state") == "current"
            and s.get("active") is True
            and s.get("presented") is True
            and s.get("hold") is False
            and status.get("galaxy_open") is True
            and not status.get("snapshot_error")
            and not status.get("activity_inspector_open")
        )
        if not speaking and self.story_speaking:
            self.speaker.stop()
            self.story_speaking = False
        event = s.get("event")
        if s.get("presented") is not True or type(event) is not str or event == self.story_event:
            return
        self.story_event = event
        caption = s.get("caption")
        if (
            speaking
            and isinstance(caption, str)
            and 0 < len(caption) < 260
            and re.fullmatch(r"[A-Za-z0-9 .,!?’-]+", caption)
        ):
            self.story_speaking = self.speaker.narrate(caption)

    def _work_scope(self):
        owner = self.home if self.home and not self.home.closed else None
        if not owner:
            return "default"
        return owner.scope if owner.view and owner.scope == owner.view["scope"] else None

    def workspace_saved(self, home, opening, prior):
        """Settle a local edit before returning to Reply, including a live offer."""
        c = self.coordinator
        if not c or self.closed or self.home is not home or c.scope != opening["scope"]:
            return
        view = home.view
        try:
            if (
                view
                and view["scope"] == opening["scope"]
                and view["key"] == opening["key"]
                and prior == tuple((r["id"], r["version"]) for r in home.model.memory.history(home.scope))
            ):
                return
            c.local_change(home.model, view if self.active() and not self.engine.error else None)
        except (ValueError, KeyError, OSError, RuntimeError, AttributeError, TypeError):
            c.reset("waiting")
        # An operator's own edit may restore a shortcut, but is never an
        # occasion for a new interruption. Keep other valid requests intact.
        self.sync_notice()
        self.notice_once = None
        self.status()

    def _available_notices(self):
        from francis_autonomy import STOP

        c = self.coordinator
        scope = self._work_scope()
        if (
            not c
            or not self.active()
            or self.engine.error
            or not scope
            or c.scope != scope
            or STOP.exists()
            or not getattr(c, "awareness", None)
        ):
            return None, ()
        rows = c.awareness.notices()
        current = c.awareness.latest
        if (
            current is None
            or current is self.notice_rejected
            or current.scope != scope
            or any(n.scope != scope for n in rows)
        ):
            return None, ()
        return current, rows

    def _quiet_notice(self, notice):
        if notice:
            # Keep only a session hash. No titles, item IDs or request
            # metadata survive in the dismissal queue.
            self.notice_hidden.extend(hash(n) for n in notice.encodings())
            if notice == self.notice_once:
                self.notice_once = None

    def _suppressed(self, n):
        return n in self.held_notices or n.muted(self.notice_hidden)

    def _filter_holds(self, snap, rows):
        holds = self.holds
        if not holds:
            return
        holds.expire()
        if holds.error:
            # Never issue an unsolicited work question based on damaged state.
            self.held_notices = frozenset(rows)
            return
        if not self.hold_cache or self.hold_cache[0] is not snap or self.hold_cache[1] is not holds.items:
            self.hold_cache = snap, holds.items
            self.held_notices = frozenset(n for n in rows if holds.match(n))

    def sync_notice(self):
        # The latest local review supplies the candidates. No new board, model,
        # window or database polling in the UI timer.
        snap, rows = self._available_notices()
        self._filter_holds(snap, rows)
        if self.notice_rejected is not None and (
            not self.coordinator or self.coordinator.awareness.latest is not self.notice_rejected
        ):
            self.notice_rejected = None
        if snap is not self.notice_reading:
            before = self.notice_reading
            self.notice_reading = snap
            self.notice_once = None
            # First reading, recovery, scope changes and long gaps are quiet.
            # Only a newly eligible occurrence can initiate one question.
            if (
                snap
                and before
                and snap.scope == before.scope
                and 0 < snap.observed - before.observed < 120
                and datetime.fromtimestamp(snap.observed).date() == datetime.fromtimestamp(before.observed).date()
                and self.engine.prefs.questions
                and self.engine.prefs.context
            ):
                self.notice_once = next(
                    (n for n in rows if self.notice_prior.isdisjoint(n.encodings()) and not self._suppressed(n)), None
                )
            # An ambiguous reading may drop the signal for an existing
            # occurrence. Restoring its visibility is not a fresh request.
            origins = snap.origins[1] if snap and snap.origins else rows
            self.notice_prior = frozenset(old for n in origins for old in n.encodings())
        q = self.engine.pending
        if self.notice_prompt:
            if not q or q.kind != "work":
                self.notice_prompt = None
            elif self.notice_prompt not in rows or self._suppressed(self.notice_prompt):
                self.notice_prompt = None
                self.engine.dismiss(q)
                self.speaker.stop_question()
                self.show_pending()
                q = None
        if self.notice_prompt:
            self.notice_prompt = next(n for n in rows if n == self.notice_prompt)
        fresh = [n for n in rows if not self._suppressed(n)]
        available = (
            not q
            and not self.history_panel
            and not self.sending
            and not self.card_bar.get_visible()
            and self.bubble._pending is None
            and not self.bubble.find.get_active()
            and "blocked" not in self.engine.prefs.ignored
        )
        current = fresh[0] if available and fresh else None
        if current != self.notice:
            # Bind each real button to one occurrence. A change under a held
            # button can never turn a click into a jump to a different item.
            for child in self.notice_bar.get_children():
                child.destroy()
            if current:
                label = "Review request" if current.lane == "input" else "Review date"
                self.notice_count = line(self.notice_bar, "", "orb-counter", True)
                self.notice_button = button(self.notice_bar, label, lambda: self.open_notice(current))
                if self.holds:
                    self.notice_hour = button(self.notice_bar, "Hide 1h", lambda: self.hide_hour(current))
                    self.notice_hour.set_tooltip_text(_HIDE_NOTE)
                self.notice_later = button(self.notice_bar, "Not now", lambda: self.defer_notice(current))
                self.notice_later.set_tooltip_text("Hide this request or date for this session")
                for child in self.notice_bar.get_children():
                    child.show_all()
        self.notice = current
        if current:
            update(self.notice_count, "Needs you" if len(fresh) == 1 else f"Needs you · {len(fresh)}")
        self.notice_bar.set_visible(current is not None)

    def defer_notice(self, expected):
        if not _human_event() or not expected or expected != self.notice:
            return
        self._quiet_notice(expected)
        self.sync_notice()

    def hide_hour(self, expected, question=None):
        if not _human_event() or not self.holds or not expected or not self.active():
            return
        if question:
            if question is not self.current_offer() or expected != self.notice_prompt:
                return
        elif expected != self.notice or self.engine.pending:
            return
        b = self.bubble
        if self.history_panel or self.sending or b._pending is not None or self.card_bar.get_visible():
            return
        try:
            _, rows = self._available_notices()
            n = next((row for row in rows if row == expected), None)
            model = self.coordinator.model if self.coordinator else None
            if not n or self._suppressed(n) or not n.verify(model, model.snapshot(n.scope)):
                raise ValueError
        except (ValueError, KeyError, OSError, RuntimeError, TypeError, AttributeError):
            self.notice_rejected = self.notice_reading
            self.sync_notice()
            b.set_status("This item changed. Check Needs you for a fresh reading.", error=True)
            return
        try:
            ticket = self.holds.hide(n)
        except ValueError as exc:
            b.set_status(str(exc), error=True)
        else:
            until = datetime.fromtimestamp(ticket.end).strftime("%-I:%M %p")
            b.set_status("Hidden until " + until + " · Undo in Needs you")
        self.sync_notice()
        self.status()

    def restore_shortcut(self, h, n, ticket):
        if not _human_event() or not self.holds or self.home is not h or not self.active():
            return
        if h.closed or h.scope != n.scope or h.scope != self._work_scope() or self.engine.error:
            return
        if not n.verify(h.model, h.model.snapshot(n.scope)):
            raise ValueError("This request changed. Reopen Needs you.")
        self.holds.restore(n, ticket)
        self.sync_notice()
        self.status()
        h.footer.set_text("Timed hide removed. Reply follows your usual settings.")

    def open_notice(self, expected):
        if not _human_event() or not self.active() or not expected:
            return
        b = self.bubble
        if self.history_panel or self.sending or b._pending is not None or self.card_bar.get_visible():
            b.set_status("Finish the open review or reply first. Your draft is still here.")
            return
        h = self.home if self.home and not self.home.closed else None
        if h and (h.dialog or h.handoff):
            b.set_status("Finish the open item in Home before reviewing this one.")
            return
        try:
            if expected not in (self.notice, self.notice_prompt):
                raise ValueError
            snap, rows = self._available_notices()
            current = next((r for r in rows if r == expected), None)
            if not current or self._suppressed(current):
                raise ValueError
            model = h.model if h else self.coordinator.model
            v = model.snapshot(current.scope)
            if not current.verify(model, v):
                raise ValueError
            if h:
                h.reload(notice=current)
            else:
                from francis_home_view import Home

                h = Home(
                    model,
                    app=self.app,
                    center=self,
                    read=self.read,
                    controls=self.present,
                    scope=current.scope,
                    selected=current.key,
                    notice=current,
                )
                self.home = h
            if (
                not h.view
                or h.scope != current.scope
                or h.selected != current.key
                or h.tab != "focus"
                or not current.verify(h.model, h.view)
            ):
                raise ValueError
            if self.notice_prompt == current:
                self.acknowledge()
            b._hide()
            h.present()
            h.footer.set_text(
                "Input requested. Check Evidence before deciding."
                if current.lane == "input"
                else "You cover this date. Check Evidence before deciding."
            )
        except (ValueError, KeyError, OSError, RuntimeError, AttributeError, TypeError):
            self.notice_rejected = self.notice_reading
            self.sync_notice()
            b.set_status("This item changed or expired. Open Now for a fresh reading.", error=True)

    def take_notice(self):
        # Consume the transition even during quiet hours, a draft, or a meeting.
        n, self.notice_once = self.notice_once, None
        if (
            n
            and self.notice
            and 0 <= self.clock() - n.observed <= 12
            and not self._suppressed(n)
            and n in self._available_notices()[1]
        ):
            return n

    def motion_busy(self):
        return (
            self.sending
            or self.stopping
            or self.history_panel is not None
            or self.clock() < self.typing_until
            or self.engine.pending is not None
            or self.bubble.entry.get_buffer().get_char_count() > 0
            or self.bubble._pending is not None
            or self.bubble.window.is_active()
            or self.window.is_active()
            or (self.home and not self.home.closed and (self.home.window.is_active() or self.home.dialog))
        )

    def poll_work(self):
        if not self.coordinator:
            return
        owner = self.home if self.home and not self.home.closed else None
        scope = self._work_scope()
        try:
            available = self.active() and not self.engine.error and bool(self.read())
            busy = bool(
                self.card_review
                or self.card_cancel
                or self.sending
                or self.bubble.entry.get_buffer().get_char_count()
                or (owner and (owner.dialog or owner.handoff))
            )
            self.coordinator.poll(scope, available, busy)
            awareness = getattr(self.coordinator, "awareness", None)
            if awareness:
                awareness.permit(self.attention, self.engine.prefs.context and available)
                if hasattr(self, "now_health") and self.now_health.get_state().get_boolean() != awareness.ready():
                    self.now_health.set_state(GLib.Variant("b", awareness.ready()))
            health = self.coordinator.health()
            if self.review_health and health != self.review_last:
                self.review_health.set_state(GLib.Variant("(suuu)", health))
                self.bolt_health.set_state(GLib.Variant("u", self.coordinator.model_checks()))
                self.review_last = health
        except (ValueError, RuntimeError, OSError, AttributeError, KeyError, TypeError):
            self.coordinator.reset("deferred")

    def poll_business(self):
        if not self.coordinator:
            return
        from francis_autonomy import STOP

        enabled = self.active() and not self.engine.error and not STOP.exists()
        busy = bool(
            self.sending
            or self.clock() < self.typing_until
            or self.card_review
            or self.card_cancel
            or self.bubble.entry.get_buffer().get_char_count()
            or self.bubble._pending is not None
        )
        now = time.monotonic()
        self.idle_review.poll(
            now=now,
            enabled=enabled,
            busy=busy or bool(self.home and not self.home.closed and (self.home.dialog or self.home.handoff)),
        )
        text = self.business_review.poll(self.worker, now=now, enabled=enabled, busy=busy or bool(self.job))
        note = text or ("Business review is waiting for an idle moment." if enabled else "Business review is paused.")
        if self.business_note.get_text() != note:
            self.business_note.set_text(note)

    def tick(self):
        if self.closed:
            return False
        self.poll_work()
        self.poll_business()
        self.sync_notice()
        self.sync_layout(poll=True)
        self.status()
        self.layer()
        self.link_windows()
        if self.attention.sent and (not self.active() or self.motion_busy()):
            self.attention.hold(self.read())
        try:
            self.follow_story()
        except (RuntimeError, OSError, ValueError):
            self.message("Map guide paused.", True)
        t = time.monotonic()
        if self.job and self.job.done():
            generation, future = self.capture_token, self.job
            self.job = None
            if self.active() and generation == self.generation:
                try:
                    ready, self.sample, contact = future.result()
                    own = False
                    if self.engine.prefs.context:
                        self.sample, contact = self.attention.recheck(self.sample, contact, self.binding)
                        ready = bool(ready and self.sample.permits())
                        status = self.read()
                        reply = self.bubble.window.get_window() if self.bubble.window.is_active() else None
                        self.attention.observe(
                            (self.sample, contact),
                            self.binding,
                            status,
                            self.motion_busy(),
                            reply.get_xid() if reply else None,
                        )
                        own = self.context_sample(contact)
                    self.observe(ready, self.sample, own=own)
                except Exception:
                    self.sample = None
                    self.last_category = None
                    self.engine._reset()
                    self._withdraw_purpose()
                    self.speaker.stop_question()
                    self.attention.pause(self.read(), "Reading unavailable")
                    if getattr(self.coordinator, "awareness", None):
                        self.coordinator.awareness.forget_app()
                    self.message("Context check unavailable. Francis will stay quiet.", True)
        p = self.engine.prefs
        if self.active() and not self.job and t >= self.next_sample and (p.context or p.questions and not self.quiet()):
            self.next_sample = t + 5
            self.capture_token = self.generation
            self.job = self.worker.submit(self.sense, p)
        return True

    def _own_windows(self):
        yield self.window
        yield self.bubble.window
        if self.home and not self.home.closed:
            yield self.home.window
            yield self.home.dialog

    def context_sample(self, contact):
        awareness = getattr(self.coordinator, "awareness", None)
        # Preserve a recent verified visit while moving into Francis's own
        # controls. Never use an unknown window or a title as proof of identity.
        ours = False
        if contact and 0 <= time.monotonic() - contact[2] < 2:
            ours = any(
                w and w.get_mapped() and w.get_window() and w.get_window().get_xid() == contact[1]
                for w in self._own_windows()
            )
        elif (
            self.engine.pending
            and self.engine.pending.kind == "context"
            and self.sample
            and self.sample.reason == "Foreground changed"
            and self.binding
        ):
            # Opening Reply may race the worker. A stale sample may never start
            # a question. Preserve an existing one only on our verified window.
            from francis_attention import _foreground

            ours = any(
                w
                and w.get_mapped()
                and w.is_active()
                and w.get_window()
                and _foreground(w.get_window().get_xid(), self.binding.display)
                for w in self._own_windows()
            )
        if awareness:
            awareness.sample(self.coordinator.scope, self.sample, self.attention.current, own=ours)
            awareness.permit(self.attention, self.engine.prefs.context and self.active())
        return ours

    def sync_layout(self, *, reload=False, poll=False):
        # Read settings at startup and after a user change. Periodic refresh
        # handles revocation, reactivation after snooze and movement changes.
        from francis_surroundings import preferred

        field = self.peripheral
        try:
            now = time.monotonic()
            if reload or now >= self.layout_next:
                saved = preferred(self.layout_root)
                if self.layout_saved and not saved:
                    field.clear()
                self.layout_saved = saved
                self.layout_next = now + 5.0
                self.layout_error = False
            if self.layout_error:
                field.clear()
            elif self.layout_saved or field.enabled:
                if not self.layout_allowed():
                    if field.enabled:
                        field.clear()
                else:
                    if self.layout_saved:
                        field.start()
                    if poll:
                        field.poll(self.binding, True)
        except (ValueError, OSError, KeyError, RuntimeError):
            field.clear()
            self.layout_error = True
            self.layout_next = time.monotonic() + 5.0
        state = (
            "error" if self.layout_error else "paused" if self.layout_saved and not field.enabled else field.health()
        )
        if self.layout_health and self.layout_health.get_state().unpack() != state:
            self.layout_health.set_state(GLib.Variant("s", state))
        return state

    def choose_layout(self, mode):
        from francis_surroundings import remember

        if self.closed or self.stopping or mode not in ("off", "once", "always"):
            raise ValueError("Close and reopen Presence to try again.")
        if mode != "off" and not self.layout_allowed():
            raise ValueError("Resume Francis, enable app context and choose a movement mode other than off.")
        if mode == "off":
            self.peripheral.clear()
        try:
            remember(self.layout_root, mode == "always", expected=self.layout_saved)
        except (ValueError, OSError):
            self.layout_error = True
            self.peripheral.clear()
            raise ValueError("The layout setting could not be confirmed. Check Presence again.") from None
        self.sync_layout(reload=True)
        if mode == "once" and not self.layout_error:
            self.peripheral.start()

    def layout_allowed(self):
        from francis_autonomy import STOP

        return bool(
            self.active()
            and self.engine.prefs.context
            and not self.engine.error
            and self.binding
            and not STOP.exists()
            and self.attention.patterns.config()["mode"] != "off"
        )

    def _linked_here(self, s):
        """Only the operator's live association with this exact visit settles purpose."""
        work = getattr(self.coordinator, "awareness", None)
        if not work or not self.attention.current:
            return False
        situation = work.current()
        return bool(
            situation
            and situation.linked
            and situation.visit
            and situation.visit.scope == self.coordinator.scope
            and situation.visit.app == self.attention.current
            and situation.visit.category == s.category
            and situation.visit.stamp == s.observed
        )

    def observe(self, ready, s, *, own=False):
        p = self.engine.prefs
        now = self.clock()
        ctx = None
        if p.context:
            ready = bool(ready and s and s.permits() and self.peripheral.settled(s.category))
            if ready:
                ctx = Context(
                    kind=s.category,
                    ambiguous=not p.goal and not self._linked_here(s),
                    verified=True,
                    observed=now - (time.monotonic() - s.observed),
                )
                self.last_category = (now, s.category)
            else:
                self.last_category = None
        if not ready:
            self.speaker.stop_question()
        pending = self.engine.pending
        if pending and pending.kind == "context":
            if self.current_offer() and (
                own
                or (
                    ctx
                    and ctx.ambiguous
                    and ctx.kind == pending.context_kind
                    and self.attention.current == self._purpose.app
                )
            ):
                self._purpose = self._purpose._replace(seen=time.monotonic())
            else:
                self._withdraw_purpose()
        candidate = self.take_notice()
        if not p.questions or not self.active():
            return
        data = self.read() or {}
        try:
            observed = datetime.fromisoformat(data["updated_at"]).timestamp()
            observed = min(observed, now - (time.monotonic() - data["activity_last_refresh_mono"]))
            if data.get("snapshot_error") is not False or data.get("renderer_reload_error"):
                raise ValueError
            waiting = self.store.pending_question() is not None
        except Exception:
            observed = 0.0
            waiting = True
        guide = data.get("map_story")
        reviewing = bool(self.home and not self.home.closed and (self.home.window.is_active() or self.home.dialog))
        busy = (
            self.reply_voice is not None
            or reviewing
            or bool(isinstance(guide, dict) and guide.get("active"))
            or not ready
            or self.closed
            or self.sending
            or self.bubble._pending is not None
            or self.bubble.find.get_active()
            or bool(self.bubble.entry.get_text().strip())
            or self.clock() < self.typing_until
            or self.window.is_active()
            or self.bubble.window.is_active()
        )
        busy = busy or bool(
            self.history_panel
            or self.card_review
            or self.card_cancel
            or self.card_bar.get_visible()
            or data.get("galaxy_open")
        )
        q = self.engine.poll(
            data.get("hive"),
            observed=observed,
            busy=bool(busy),
            work=candidate.lane if candidate else None,
            unanswered=waiting,
            context=ctx,
            now=now,
        )
        if not q:
            return
        self.prompt_time = now
        if q.kind == "work":
            self.notice_prompt = candidate
        elif q.kind == "context":
            self._purpose = _Purpose(
                q, self._work_scope(), self.attention.current, getattr(self, "generation", None), time.monotonic()
            )
            self.bubble._show_purpose(q.text)
        else:
            # Keep an unsolicited question in Reply without covering the
            # foreground app, including before the first open on a new login.
            self.bubble.show_message(q.text, reveal=False)
        self.show_pending()
        if ready and p.voice and self.reply_voice is None:
            self.speaker.question(q.token, q.text, fresh=True, proactive=True)

    def close_request(self, *_, explicit=False, preview=None):
        if self.stopping or self.closed:
            return True
        if self.history_panel:
            self.history_panel.window.present()
            self.message("Close local history before quitting.", True)
            return True
        if self.home and not self.home.closed and self.home.dialog:
            self.home.present()
            self.message("Finish or cancel the local edit before closing.", True)
            return True
        if self.sending or self.bubble._pending is not None:
            self.message("Finish the pending reply before closing Francis.", True)
            self.present()
            return True
        home = self.home
        if home and not home.closed and (getattr(home, "assume", None) or getattr(home, "covering", None)):
            from francis_scenario_view import unsaved, confirm_leave

            if not hasattr(home, "start_absence"):
                home.present()
                self.message("Reset the open preview in Living Future before closing.", True)
                return True
            if unsaved(home) != preview:
                if self.window.is_active():
                    self.window.iconify()
                confirm_leave(
                    home, "Discard and quit", lambda token: self.close_request(explicit=explicit, preview=token)
                )
                return True
        if self.bubble.entry.get_text().strip() or self.goal.get_text().strip() != self.engine.prefs.goal:
            self.present()
            confirm = Gtk.MessageDialog(
                transient_for=self.window,
                modal=True,
                message_type=Gtk.MessageType.QUESTION,
                text="Discard unsent edits and quit Francis?",
            )
            confirm.add_button("Keep editing", Gtk.ResponseType.CANCEL)
            confirm.add_button("Discard and quit", Gtk.ResponseType.OK)
            response = confirm.run()
            confirm.destroy()
            if response != Gtk.ResponseType.OK:
                return True
            # Gtk.run starts a nested event loop. A new preview or local form
            # opened in the meantime is outside this discard confirmation.
            if self.home and not self.home.closed:
                from francis_scenario_view import unsaved

                if self.home is not home or self.home.dialog or unsaved(self.home) != preview:
                    self.home.present()
                    return True
            if self.closed or self.stopping or self.sending or self.bubble._pending is not None:
                return True
        self.stop_introduction()
        self.stopping = True
        self.speaker.stop()
        # Keep any edits made while the controller is being closed out of
        # the race with the service manager. Restore interactivity on failure.
        held = [self.bubble.window, self.bubble.toggle]
        if self.home and not self.home.closed:
            held.append(self.home.window)
        previous = [(w, w.get_sensitive()) for w in held]
        for w, _ in previous:
            w.set_sensitive(False)
        self.message("Closing Francis…")
        self.bubble.send_button.set_sensitive(False)
        self.window.set_sensitive(False)
        future = self.worker.submit(self.stop, self.binding)
        accepted = None
        queued = time.monotonic()

        def done():
            nonlocal accepted
            if self.closed:
                return False
            now = time.monotonic()
            if not future.done():
                if now - queued < 6.0 or not future.cancel():
                    return True
            try:
                ok, msg = future.result()
            except Exception:
                ok, msg = False, "Could not verify the two Francis windows."
            if ok:
                if accepted is None:
                    accepted = now
                if now - accepted < 6.0:
                    return True
                msg = "Close was requested but Francis is still here. Check Francis before trying again."
            self.stop_watch = None
            self.stopping = False
            for w, enabled in previous:
                w.set_sensitive(enabled)
            self.window.set_sensitive(True)
            self.bubble._sync_send()
            self.message(msg, True)
            self.present()
            return False

        self.stop_watch = GLib.timeout_add(120, done)
        return True

    def close(self):
        self.idle_review.close()
        self.stop_introduction()
        if self.listen:
            self.listen.clear()
        self.peripheral.close()
        if self.coordinator:
            self.coordinator.close()
        self.attention.pause(self.read())
        self.bubble.glide_window = None
        self.closed = True
        if self.history_panel:
            self.history_panel.window.destroy()
        self.card_review = None
        self.clear_link()
        if self.card_cancel is not None:
            self.card_cancel.set()
        if self.home and not self.home.closed:
            self.home.window.destroy()
        if self.timer:
            GLib.source_remove(self.timer)
        self.worker.shutdown(wait=False, cancel_futures=True)
        if self.stop_watch is not None:
            GLib.source_remove(self.stop_watch)
        self.disconnect_story()
        self.speaker.close()
        Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), self.css)
        self.window.destroy()
