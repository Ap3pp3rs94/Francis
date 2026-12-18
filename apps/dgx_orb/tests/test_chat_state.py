"""Reply's local state link with a synthetic session bus and no message contents."""

import gc
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
import weakref

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_chat_state as link  # noqa: E402


def variant(kind, value):
    return SimpleNamespace(get_type_string=lambda: kind, unpack=lambda: value)


class ChatState(unittest.TestCase):
    def setUp(self):
        self.gio = Mock()
        self.gio.bus_watch_name.return_value = 12
        self.glib = Mock(Variant=variant, Error=RuntimeError)
        repository = SimpleNamespace(Gio=self.gio, GLib=self.glib)
        self.enterContext(
            patch.dict(
                sys.modules,
                {
                    "gi.repository": repository,
                    "gi.repository.Gio": self.gio,
                    "gi.repository.GLib": self.glib,
                },
            )
        )
        self.bus = Mock()
        self.bus.call_finish.side_effect = lambda result: result
        self.group = self.gio.DBusActionGroup.get.return_value
        self.group.has_action.return_value = True
        self.group.get_action_enabled.return_value = False
        self.group.get_action_parameter_type.return_value = None
        self.group.get_action_state.return_value = variant("s", "focused")
        self.feed = Mock()
        self.addCleanup(self.close)

    def close(self):
        if link._observer:
            link._observer.close()

    def watch(self):
        link.observe(self.feed)
        bus_type, app, flags, self.appeared, self.vanished = self.gio.bus_watch_name.call_args.args
        self.assertEqual(
            (bus_type, app, flags),
            (self.gio.BusType.SESSION, "org.francis.OrbCenter", self.gio.BusNameWatcherFlags.NONE),
        )

    def verification(self, owner):
        self.appeared(self.bus, link._APP, owner)
        args = self.bus.call.call_args.args
        self.assertEqual((args[3], args[4].unpack()), ("GetConnectionUnixUser", (owner,)))
        self.assertIs(args[6], self.gio.DBusCallFlags.NO_AUTO_START)
        callback, token = args[-2:]
        return lambda uid: callback(self.bus, variant("(u)", (uid,)), token)

    def test_only_mapped_active_reply_and_real_transport_are_published(self):
        app, window = Mock(), Mock()
        window.get_mapped.return_value = False
        window.is_active.return_value = True
        action = self.gio.SimpleAction.new_stateful.return_value
        values = ["quiet"]
        action.get_state.side_effect = lambda: variant("s", values[-1])
        action.set_state.side_effect = lambda state: values.append(state.unpack())
        bubble = SimpleNamespace(window=window, _notify_reply=lambda: bubble._reply_state(False, False))
        link.publish(app, bubble)
        name, arg, initial = self.gio.SimpleAction.new_stateful.call_args.args
        self.assertEqual((name, arg, initial.unpack()), ("local-reply-state", None, "quiet"))
        action.set_enabled.assert_called_once_with(False)
        app.add_action.assert_called_once_with(action)
        signals = dict(item.args for item in window.connect_after.call_args_list)
        self.assertEqual(set(signals), {"map", "unmap", "notify::is-active"})
        window.get_mapped.return_value = True
        signals["map"]()
        window.is_active.return_value = False
        signals["notify::is-active"]()
        bubble._reply_state(True, False)
        window.get_mapped.return_value = False
        signals["unmap"]()
        bubble._reply_state(False, False)
        bubble._reply_state(True, True)  # A separate local review is not a Reply transport.
        self.assertEqual(values, ["quiet", "focused", "quiet", "sending", "quiet"])

    def test_late_registration_and_state_changes_require_a_disabled_parameterless_action(self):
        self.watch()
        self.vanished(self.bus, link._APP)
        self.group.has_action.return_value = False
        self.verification(":1.8")(os.getuid())
        self.gio.DBusActionGroup.get.assert_called_once_with(self.bus, ":1.8", "/org/francis/OrbCenter")
        changed = dict(item.args for item in self.group.connect.call_args_list)
        self.group.has_action.return_value = True
        changed["action-added"](self.group, link._ACTION)
        self.group.get_action_state.return_value = variant("s", "sending")
        changed["action-state-changed"](self.group, "other")
        changed["action-state-changed"](self.group, link._ACTION)
        self.group.get_action_enabled.return_value = True
        changed["action-enabled-changed"](self.group, link._ACTION)
        self.group.get_action_enabled.return_value = False
        self.group.get_action_parameter_type.return_value = object()
        changed["action-added"](self.group, link._ACTION)
        self.group.get_action_parameter_type.return_value = None
        for invalid in (variant("s", "other"), variant("u", 1), None):
            self.group.get_action_state.return_value = invalid
            changed["action-state-changed"](self.group, link._ACTION)
        self.assertEqual(
            self.feed.chat_state.call_args_list, [call("quiet"), call("focused"), call("sending"), call("quiet")]
        )
        self.group.activate_action.assert_not_called()
        self.group.change_action_state.assert_not_called()

    def test_foreign_uid_and_superseded_bus_owner_never_supply_state(self):
        self.watch()
        late = self.verification(":1.2")
        self.vanished(self.bus, link._APP)
        self.verification(":1.3")(os.getuid() + 1)
        late(os.getuid())
        self.gio.DBusActionGroup.get.assert_not_called()
        self.verification(":1.4")(os.getuid())
        self.vanished(self.bus, link._APP)
        self.assertEqual(self.feed.chat_state.call_args_list, [call("quiet"), call("focused"), call("quiet")])
        self.assertEqual(self.group.disconnect.call_count, 4)

    def test_hot_replacement_and_weak_retirement(self):
        self.watch()
        late = self.verification(":1.7")
        other = Mock()
        ref = weakref.ref(other)
        link.observe(other)
        self.gio.bus_unwatch_name.assert_called_once_with(12)
        late(os.getuid())
        self.gio.DBusActionGroup.get.assert_not_called()
        del other
        gc.collect()
        self.assertIsNone(ref())
        self.glib.idle_add.call_args.args[0]()
        self.assertIsNone(link._observer)

    def test_offline_renderer_needs_no_session_bus(self):
        with patch.dict(sys.modules, {"gi.repository.Gio": None}):
            link.observe(self.feed)
        self.gio.bus_watch_name.assert_not_called()


if __name__ == "__main__":
    unittest.main()
