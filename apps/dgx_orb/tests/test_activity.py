"""Offline checks for the shared local status feed."""

import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_activity as activity


class Activity(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.temp / "activity"
        self.enterContext(patch.object(activity, "ROOT", self.root))
        self.now = self.enterContext(patch.object(activity.time, "clock_gettime_ns", return_value=1000000000))

    def advance(self, seconds):
        self.now.return_value += int(1e9 * seconds)

    def test_no_side_effect_on_read_and_live_before_latest(self):
        self.assertEqual(activity.read(), [])
        self.assertFalse(self.root.exists())
        activity.emit("reply", "answering", engine="flash")
        self.advance(0.5)
        activity.emit("review", "revised", ref=5)
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
        self.assertTrue(all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in self.root.iterdir()))
        live, result = activity.read()
        self.assertTrue(live["live"])
        self.assertEqual(live["age"], 0.5)
        self.assertEqual(live["engine"], "flash")
        self.assertFalse(result["live"])
        self.assertEqual(result["ref"], 5)
        self.assertEqual(set(result), {"lane", "phase", "engine", "ref", "age", "live", "label", "detail"})
        self.assertTrue(result["detail"] and result["label"])
        self.advance(1)
        activity.emit("reply", "complete")
        self.assertEqual([r["phase"] for r in activity.read()], ["complete", "revised"])

    def test_late_dead_and_reused_processes_are_inactive(self):
        activity.emit("prediction", "confirmed", ref=4)
        activity.emit("prediction", "evaluating")
        for changed in (None, 10**12):
            with patch.object(activity, "_started", return_value=changed):
                self.assertEqual([r["phase"] for r in activity.read()], ["confirmed"])
        with patch.object(activity, "_boot", return_value="another boot"):
            self.assertEqual(activity.read(), [])
        self.advance(-0.1)
        self.assertEqual(activity.read(), [])
        self.advance(160)
        self.assertEqual([r["phase"] for r in activity.read()], ["confirmed"])
        self.advance(86400)
        self.assertEqual(activity.read(), [])

    def test_inactive_tail_is_bounded_distinct_and_atomic(self):
        for ref in (1, 2, 3, 3):
            activity.emit("review", "saved", ref=ref)
        activity.emit("review", "challenging")
        self.assertEqual([r["ref"] for r in activity.read()], [0, 3, 2])
        with patch.object(activity.os, "replace", side_effect=OSError):
            activity.emit("review", "complete")
        self.assertEqual(activity.read()[0]["phase"], "challenging")
        activity.emit("review", "cancelled")
        self.assertEqual([r["phase"] for r in activity.read()], ["cancelled", "saved"])
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_rejects_free_text_and_untrusted_rows(self):
        for kwargs in (
            dict(lane="../../item", phase="reading"),
            dict(lane="reply", phase="custom words"),
            dict(lane="model", phase="thinking", engine="private text"),
            dict(lane="review", phase="saved", ref=True),
            dict(lane="reply", phase="answering", ref=[]),
        ):
            activity.emit(**kwargs)
        self.assertFalse(self.root.exists())
        activity.emit("model", "preparing", engine="bolt")
        activity.emit("business", "drafting")
        path = self.root / "model.json"
        boot, entries = json.loads(path.read_text())
        entries[0][1] = "untrusted-payload"
        path.write_text(json.dumps([boot, entries]))
        self.assertEqual([r["lane"] for r in activity.read()], ["business"])
        self.assertNotIn("untrusted-payload", str(activity.read()))

    def test_clear_lanes_and_interrupted_writes(self):
        self.assertTrue(activity.clear("review"))
        self.assertFalse(self.root.exists())
        activity.emit("review", "saved", ref=3, focus="atom_access")
        activity.emit("prediction", "confirmed", ref=5, focus="venture")
        activity.emit("reply", "answering")
        with patch.object(activity.os, "replace", side_effect=OSError):
            activity.emit("review", "saved", ref=6)
        self.assertFalse(activity.clear("review", "../../escape"))
        self.assertTrue((self.root / "review.json").exists())
        self.assertTrue(activity.clear("review", "prediction"))
        self.assertTrue(activity.clear("review", "prediction"))
        self.assertEqual([p.name for p in self.root.iterdir()], ["reply.json"])
        self.assertEqual([r["lane"] for r in activity.read()], ["reply"])

    def test_focus_accepts_only_known_keys_and_supports_old_snapshots(self):
        activity.emit("review", "comparing", focus="private text")
        self.assertEqual(activity.read(), [])
        for key in activity.FOCUS:
            activity.emit("review", "comparing", focus=key)
            self.assertEqual(activity.read()[0]["focus"], key)
        path = self.root / "review.json"
        boot, entries = json.loads(path.read_text())
        entries[0][-1] = "untrusted"
        path.write_text(json.dumps([boot, entries]))
        self.assertEqual(activity.read(), [])
        entries[0].pop()
        path.write_text(json.dumps([boot, entries]))
        self.assertNotIn("focus", activity.read()[0])

    def test_only_related_terminal_events_end_live_work(self):
        activity.emit("reply", "answering")
        other = os.getpid() + 1
        lookup = activity._started
        with (
            patch.object(activity.os, "getpid", return_value=other),
            patch.object(activity, "_started", side_effect=lambda pid: 17 if pid == other else lookup(pid)),
        ):
            activity.emit("reply", "unavailable")
        self.assertEqual([r["phase"] for r in activity.read()], ["answering", "unavailable"])
        activity.emit("reply", "complete")
        self.assertFalse(any(r["live"] for r in activity.read()))
        activity.emit("prediction", "evaluating", ref=12)
        activity.emit("prediction", "confirmed", ref=11)
        self.assertEqual(activity.read()[0]["ref"], 12)
        activity.emit("prediction", "missed", ref=12)
        self.assertFalse(any(r["live"] for r in activity.read()))

    def test_permissions_links_and_nonblocking_lock(self):
        self.root.mkdir(mode=0o700)
        fd = os.open(self.root, os.O_DIRECTORY | os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        activity.emit("review", "comparing")
        self.assertFalse(activity.clear("review"))
        self.assertFalse(list(self.root.iterdir()))
        fcntl.flock(fd, fcntl.LOCK_UN)
        external = self.temp / "untouched"
        external.write_text("original")
        (self.root / "review.json").symlink_to(external)
        activity.emit("review", "comparing")
        self.assertEqual(external.read_text(), "original")
        self.assertEqual(activity.read(), [])
        activity.emit("reply", "thinking")
        path = self.root / "reply.json"
        path.chmod(0o644)
        self.assertEqual(activity.read(), [])
        path.chmod(0o600)
        self.root.chmod(0o755)
        activity.emit("business", "drafting")
        self.assertFalse((self.root / "business.json").exists())
        self.assertEqual(activity.read(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
