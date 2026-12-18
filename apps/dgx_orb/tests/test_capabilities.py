"""Only disposable activity data and synchronous stand-ins for tool work."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_capabilities as caps
import orb_francis_chat as bridge

activity = caps.activity


class Markers(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.temp / "activity"
        self.enterContext(patch.object(activity, "ROOT", self.root))
        self.now = self.enterContext(patch.object(activity.time, "clock_gettime_ns", return_value=10**9))

    def files(self):
        return list(self.root.glob("cap-*"))

    def test_private_optional_tool_names_cannot_override_or_supply_text(self):
        path = self.temp / "tools.json"
        path.write_text(json.dumps(["orb_focus_window", "orb_move"]))
        path.chmod(0o600)
        self.assertEqual(caps._extensions(path), {"local.orb_focus_window": "Focus window"})
        path.chmod(0o644)
        self.assertEqual(caps._extensions(path), {})
        path.chmod(0o600)
        link = self.temp / "link"
        link.symlink_to(path)
        self.assertEqual(caps._extensions(link), {})
        for bad in (
            ["orb_test", "arbitrary note"],
            ["orb_abc\n"],
            ["orb_" + "z" * 90],
            ["orb_x"] * 97,
            {},
            ["orb_x", None],
        ):
            path.write_text(json.dumps(bad))
            self.assertEqual(caps._extensions(path), {})

    def test_local_coverage_and_no_unregistered_local_key_or_payload(self):
        for name in bridge.ORB_TOOLS | bridge.OPTIONAL_ORB_TOOLS:
            self.assertIn("local." + name.removeprefix("mcp__orb_desktop__"), caps.LOCAL)
        for key in (
            "local.unsupported",
            "bad/path.tool",
            "text",
            "a." + "b" * 99,
            "catalog.id trailing",
            None,
            [],
        ):
            with caps.running(key):
                self.assertEqual(caps.read(), ())
        self.assertFalse(self.root.exists())
        with caps.running("local.recall"):
            (path,) = self.files()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            record = json.loads(path.read_bytes())
            self.assertEqual(
                record,
                [
                    activity._boot(),
                    "local.recall",
                    self.now.return_value,
                    os.getpid(),
                    activity._started(os.getpid()),
                ],
            )
        self.assertFalse(self.files())

    def test_nested_newest_first_unique_and_exception_safe(self):
        with caps.running("local.orb_move"):
            self.now.return_value += 1
            with caps.running("system.health.ping"):
                self.assertEqual(caps.read(), ("system.health.ping", "local.orb_move"))
                with self.assertRaisesRegex(RuntimeError, "observer"):
                    self.now.return_value += 1
                    with caps.running("local.orb_move"):
                        self.assertEqual(caps.read(), ("local.orb_move", "system.health.ping"))
                        raise RuntimeError("observer")
                self.assertEqual(caps.read(), ("system.health.ping", "local.orb_move"))
            self.assertEqual(caps.read(), ("local.orb_move",))
        self.assertEqual(caps.read(), ())
        self.assertFalse(self.files())

    def test_overlapping_writers_and_other_lanes_are_independent(self):
        ready, finish = Event(), Event()

        def run():
            with caps.running("local.nightly"):
                ready.set()
                finish.wait(5)

        worker = Thread(target=run)
        worker.start()
        try:
            self.assertTrue(ready.wait(3))
            self.now.return_value += 10
            with caps.running("local.inference"):
                activity.emit("reply", "thinking", engine="bolt")
                self.assertEqual(caps.read(), ("local.inference", "local.nightly"))
            self.assertEqual(caps.read(), ("local.nightly",))
        finally:
            finish.set()
            worker.join(5)
        self.assertFalse(self.files())
        self.assertTrue(activity.read()[0]["live"])

    def test_dead_process_reused_pid_boot_and_expiry(self):
        for name, value in (
            ("_started", None),
            ("_started", 10**12),
            ("_boot", "different"),
        ):
            with caps.running("local.browser_open"):
                self.assertTrue(caps.read())
                with patch.object(activity, name, return_value=value):
                    self.assertFalse(caps.read())
                    self.assertFalse(self.files())
        with caps.running("local.public_lookup"):
            self.now.return_value -= 1
            self.assertFalse(caps.read())
            self.now.return_value += 150 * 10**9
            self.assertTrue(caps.read())
            self.now.return_value += 1
            self.assertFalse(caps.read())
            self.assertFalse(self.files())

    def test_untrusted_storage_and_failed_publication_leave_action_untouched(self):
        self.root.mkdir(mode=0o755)
        self.root.chmod(0o755)
        with caps.running("local.post_report"):
            self.assertFalse(caps.read())
        self.root.chmod(0o700)
        with (
            patch.object(activity.os, "replace", side_effect=OSError),
            caps.running("local.inference"),
        ):
            self.assertFalse(caps.read())
        self.assertFalse(self.files())
        other = self.temp / "other"
        other.write_bytes(b"private")
        with caps.running("local.nightly"):
            (path,) = self.files()
            path.unlink()
            path.symlink_to(other)
            self.assertFalse(caps.read())
        self.assertEqual(other.read_bytes(), b"private")

    def test_abrupt_process_exit_is_pruned_and_limit_bounded(self):
        pid = os.fork()
        if pid == 0:
            with caps.running("local.recall"):
                os._exit(0)
        self.assertEqual(os.waitpid(pid, 0)[1], 0)
        self.assertEqual(len(self.files()), 1)
        self.assertFalse(caps.read())
        self.assertFalse(self.files())
        with ExitStack() as stack:
            for _ in range(40):
                stack.enter_context(caps.running("local.recall"))
            self.assertLessEqual(len(self.files()), 32)
            self.assertEqual(caps.read(), ("local.recall",))
        self.assertFalse(self.files())


if __name__ == "__main__":
    unittest.main()
