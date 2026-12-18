"""A read-only link between the local Reply window and the Orb renderer."""

import os
import sys
import weakref

_APP = "org.francis.OrbCenter"
_PATH = "/org/francis/OrbCenter"
_ACTION = "local-reply-state"
_BUS = "org.freedesktop.DBus"
_observer = None


def publish(app, bubble):
    """Publish only the state of Reply's window and its transport."""
    from gi.repository import Gio, GLib

    action = Gio.SimpleAction.new_stateful(_ACTION, None, GLib.Variant("s", "quiet"))
    action.set_enabled(False)
    app.add_action(action)
    window = weakref.ref(bubble.window)
    sending = review = False

    def sync(*_):
        win = window()
        state = "quiet"
        if win is not None and not review:
            if sending:
                state = "sending"
            elif win.get_mapped() and win.is_active():
                state = "focused"
        if action.get_state().unpack() != state:
            action.set_state(GLib.Variant("s", state))

    def transport(busy, local):
        nonlocal sending, review
        sending, review = busy, local
        sync()

    for signal in ("map", "unmap", "notify::is-active"):
        bubble.window.connect_after(signal, sync)
    bubble.window.connect("destroy", lambda *_: transport(False, True))
    bubble._reply_state = transport
    bubble._notify_reply()


class _Observer:
    def __init__(self, feed, gio, glib):
        self.gio, self.glib = gio, glib
        self.ref = weakref.ref(feed, self.retire)
        self.group = self.owner = None
        self.state = None
        self.watch = gio.bus_watch_name(
            gio.BusType.SESSION, _APP, gio.BusNameWatcherFlags.NONE, self.appeared, self.vanished
        )

    def retire(self, _):
        self.glib.idle_add(self.close)

    def close(self):
        global _observer
        if self.watch:
            self.gio.bus_unwatch_name(self.watch)
            self.watch = None
        self.vanished()
        if _observer is self:
            _observer = None
        return False

    def announce(self, state):
        feed = self.ref()
        if feed is not None and state != self.state:
            self.state = state
            feed.chat_state(state)

    def vanished(self, *_):
        self.owner = None
        if self.group is not None:
            for handler in self.handlers:
                self.group.disconnect(handler)
            self.group = None
        self.announce("quiet")

    def appeared(self, bus, name, owner):
        self.vanished()
        if not self.watch or self.ref() is None:
            return
        self.owner = owner
        # Resolve only the unique owner supplied by the session bus. Never launch Reply.
        bus.call(
            _BUS,
            "/org/freedesktop/DBus",
            _BUS,
            "GetConnectionUnixUser",
            self.glib.Variant("(s)", (owner,)),
            self.glib.VariantType.new("(u)"),
            self.gio.DBusCallFlags.NO_AUTO_START,
            1500,
            None,
            self.verified,
            owner,
        )

    def verified(self, bus, result, owner):
        try:
            (uid,) = bus.call_finish(result).unpack()
        except self.glib.Error:
            return
        if self.owner != owner or uid != os.getuid() or self.ref() is None:
            return
        group = self.group = self.gio.DBusActionGroup.get(bus, owner, _PATH)
        self.handlers = [
            group.connect(signal, self.changed)
            for signal in ("action-added", "action-removed", "action-enabled-changed", "action-state-changed")
        ]
        self.changed(group, _ACTION)

    def changed(self, group, name, *_):
        if group is not self.group or name != _ACTION:
            return
        value = None
        if (
            group.has_action(name)
            and not group.get_action_enabled(name)
            and group.get_action_parameter_type(name) is None
        ):
            state = group.get_action_state(name)
            if state is not None and state.get_type_string() == "s":
                value = state.unpack()
        self.announce(value if value in ("focused", "sending") else "quiet")


def observe(feed):
    """Start asynchronous discovery, replacing the preceding hot renderer's observer."""
    global _observer
    if _observer is not None:
        _observer.close()
    gio, glib = sys.modules.get("gi.repository.Gio"), sys.modules.get("gi.repository.GLib")
    if gio and glib:
        _observer = _Observer(feed, gio, glib)
