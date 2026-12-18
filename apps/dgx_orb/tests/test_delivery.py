"""Offline rollout tests with temporary status files and simulated child processes."""

from contextlib import redirect_stderr
import hashlib
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import track

delivery = track.delivery
COMMIT = "a" * 40
OTHER = COMMIT[:12] + "b" * 28
REF = "refs/heads/main"


def child(stdout=b"", code=0):
    proc = MagicMock()
    proc.__enter__.return_value = proc
    proc.communicate.return_value = stdout, None
    proc.returncode = code
    proc.poll.return_value = code
    return proc


class Delivery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.status = self.root / "delivery" / "status.json"
        self.renderer = self.root / "activity_field.py"
        self.renderer.write_bytes(b"fixture")
        self.enterContext(patch.object(delivery, "ROOT", self.status.parent))
        self.enterContext(patch.object(delivery, "_boot", return_value="00000000-0000-0000-0000-000000000000"))
        self.started = self.enterContext(patch.object(delivery, "_started", return_value=1234))
        self.popen = self.enterContext(patch.object(track.subprocess, "Popen"))
        self.enterContext(redirect_stderr(StringIO()))

    def test_activity_requires_live_writer_and_fresh_pulse(self):
        self.assertIsNone(delivery.read())
        self.assertFalse(self.status.parent.exists())
        with patch.object(delivery.time, "monotonic_ns", return_value=100) as clock:
            with delivery.stage("test") as pulse:
                self.assertEqual(delivery.read()["active"], "Testing")
                clock.return_value += 11_000_000_000
                self.assertEqual(delivery.read()["status"], "Progress unavailable")
                pulse()
                self.assertEqual(delivery.read()["active"], "Testing")
                self.started.return_value = 456
                self.assertFalse(delivery.read()["active"])
                self.started.return_value = 1234
                with self.assertRaises(BlockingIOError), delivery.stage("install"):
                    self.fail("Two concurrent writers")
        self.assertEqual(delivery.read()["status"], "Tests passed")

    def test_corrupt_or_public_status_never_becomes_display_text(self):
        with delivery.stage("test"):
            pass
        self.assertEqual(self.status.stat().st_mode & 0o777, 0o600)
        self.status.chmod(0o644)
        self.assertIsNone(delivery.read())
        self.status.chmod(0o600)
        row = json.loads(self.status.read_bytes())
        for entry in (dict(row, step="private text"), dict(row, renderer="private text"), dict(row, result=True)):
            self.status.write_text(json.dumps(entry))
            self.assertIsNone(delivery.read())
        self.status.unlink()
        self.status.symlink_to(self.renderer)
        self.assertIsNone(delivery.read())

    def test_only_live_child_pulses_and_failure_propagates(self):
        proc = child(code=7)
        self.popen.return_value = proc
        timeout = subprocess.TimeoutExpired("hidden command", 2)
        proc.communicate.side_effect = [timeout, timeout, (b"hidden output", None)]
        proc.poll.side_effect = [None, 7]
        with patch.object(delivery, "_save", wraps=delivery._save) as save:
            self.assertEqual(track.main(["test", "--", "hidden command", "--arg"]), 7)
        self.assertEqual(save.call_count, 3)  # Start, one live pulse, failure.
        self.popen.assert_called_once_with(["hidden command", "--arg"])
        self.assertEqual(delivery.read()["status"], "Tests failed")
        self.assertNotIn("hidden", self.status.read_text())

    def test_push_is_only_explicit_and_does_not_confirm_remote(self):
        with self.assertRaises(SystemExit):
            track.main(["push"])
        self.popen.assert_not_called()
        self.popen.return_value = child()
        self.assertEqual(track.main(["push", "--", "manual-publisher"]), 0)
        self.popen.assert_called_once_with(["manual-publisher"])
        self.assertEqual(delivery.read()["status"], "Awaiting GitHub check")
        self.assertEqual(delivery.read()["pushed"], "")

    def test_remote_requires_one_exact_main_ref_and_success(self):
        for text, code in (
            (f"{OTHER}\t{REF}\n", 0),
            (f"{COMMIT}\trefs/heads/other\n", 0),
            (f"{COMMIT}\t{REF}\n" * 2, 0),
            (f"{COMMIT}\t{REF}\n", 2),
        ):
            self.popen.return_value = child(text.encode(), code)
            self.assertNotEqual(track.main(["remote", COMMIT]), 0)
            self.assertFalse(delivery.read()["pushed"])
            self.assertEqual(delivery.read()["status"], "GitHub unverified")
        self.popen.return_value = child(f"{COMMIT}\t{REF}\n".encode())
        self.assertEqual(track.main(["remote", COMMIT]), 0)
        self.assertEqual(self.popen.call_args.args[0], ["git", "ls-remote", "--exit-code", "--refs", "origin", REF])
        self.assertEqual(delivery.read()["pushed"], COMMIT[:12])
        self.assertEqual(delivery.read()["status"], "GitHub confirmed")

    def test_malformed_or_overridden_checks_never_run(self):
        for args in (
            ["remote", COMMIT[:12]],
            ["remote", COMMIT, "--", "unexpected"],
            ["verify", COMMIT, str(self.renderer)],
            ["verify", "main", str(self.renderer), "--", "check"],
            ["install", "unexpected"],
        ):
            with self.assertRaises(SystemExit):
                track.main(args)
        self.popen.assert_not_called()
        self.assertFalse(self.status.exists())

    def verify(self, *processes):
        self.popen.side_effect = processes
        return track.main(["verify", COMMIT, str(self.renderer), "--", "compare-files"])

    def test_install_requires_clean_unchanged_checkout_and_successful_check(self):
        head = child((COMMIT + "\n").encode())
        wrong = child((OTHER + "\n").encode())
        clean, dirty = child(), child(b" M candidate/changed.py\n")
        for steps in (
            (wrong,),
            (head, dirty),
            (head, clean, child(code=3)),
            (head, clean, child(), wrong),
            (head, clean, child(), head, dirty),
        ):
            self.assertNotEqual(self.verify(*steps), 0)
            self.assertFalse(delivery.read()["installed"])
            self.assertEqual(delivery.read()["status"], "Verification failed")
        self.assertEqual(self.verify(head, clean, child(), head, clean), 0)
        row = delivery.read()
        self.assertEqual(row["installed"], COMMIT[:12])
        self.assertEqual(row["renderer"], hashlib.sha256(b"fixture").hexdigest()[:12])
        self.assertEqual(row["status"], "Install verified")
        self.popen.side_effect = [child(code=5)]
        self.assertEqual(track.main(["install", "--", "copy"]), 5)
        self.assertEqual(delivery.read()["status"], "Install failed")
        self.assertFalse(delivery.read()["installed"])
        self.assertFalse(delivery.read()["renderer"])

    def test_renderer_replacement_during_check_rejects_install_receipt(self):
        head = child((COMMIT + "\n").encode())
        check = child()

        def changed(timeout):
            self.renderer.write_bytes(b"different")
            return b"", None

        check.communicate.side_effect = changed
        self.assertEqual(self.verify(head, child(), check, head, child()), 1)
        self.assertFalse(delivery.read()["installed"])


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("subprocess.", "socket.")):
            raise AssertionError("No real commands or network in rollout tests")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
