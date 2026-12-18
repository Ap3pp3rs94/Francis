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

    def test_finishing_an_evaluation_preserves_prior_outcomes_and_other_workers(self):
        activity.finish("prediction")
        self.assertFalse(self.root.exists())
        activity.emit("prediction", "missed", ref=3)
        self.advance(4)
        activity.emit("prediction", "evaluating")
        with patch.object(activity.os, "getpid", return_value=1):
            activity.finish("prediction")
        self.assertTrue(activity.read()[0]["live"])
        activity.finish("prediction")
        activity.finish("prediction")
        (result,) = activity.read()
        self.assertEqual((result["ref"], result["phase"], result["age"]), (3, "missed", 4.0))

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
        self.assertEqual({p.name for p in self.root.iterdir()}, {"reply.json", "reply-trail.json"})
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

    def test_fast_phases_and_model_fallback_keep_durations(self):
        self.assertEqual(activity.trail(), [])
        self.assertFalse(self.root.exists())
        for phase, engine, duration in [
            ("reading", "", 0.003),
            ("choosing", "", 0.01),
            ("preparing", "flash", 0.02),
            ("thinking", "qwen", 0.3),
            ("thinking", "qwen", 0.1),
            ("answering", "qwen", 0.15),
        ]:
            activity.emit("reply", phase, engine=engine)
            self.advance(duration)
        steps = activity.trail()
        self.assertEqual([s["phase"] for s in steps], ["reading", "choosing", "preparing", "thinking", "answering"])
        self.assertEqual([s["engine"] for s in steps], ["", "", "flash", "qwen", "qwen"])
        self.assertEqual([s["duration"] for s in steps], [0.003, 0.01, 0.02, 0.4, 0.15])
        self.assertEqual([s["live"] for s in steps], [False] * 4 + [True])
        self.assertEqual(set(steps[-1]), {"lane", "phase", "engine", "label", "age", "live", "duration"})
        self.assertEqual(steps[-1]["age"], steps[-1]["duration"])
        activity.emit("reply", "complete", engine="qwen")
        self.advance(5)
        ended = activity.trail()
        self.assertFalse(any(s["live"] for s in ended))
        self.assertEqual([s["duration"] for s in ended[-2:]], [0.15, 0.0])
        self.assertEqual([r["phase"] for r in activity.read()], ["complete"])

    def test_only_latest_twelve_steps_and_new_turn_after_discard(self):
        activity.emit("reply", "reading")
        for _ in range(10):
            activity.emit("reply", "thinking", engine="bolt")
            activity.emit("reply", "using_tool", engine="bolt")
            self.advance(0.1)
        activity.emit("reply", "discarded", engine="bolt")
        steps = activity.trail()
        self.assertEqual(len(steps), 12)
        self.assertEqual([s["phase"] for s in steps[-3:]], ["thinking", "using_tool", "discarded"])
        self.assertFalse(any(s["live"] for s in steps))
        activity.emit("reply", "reading")
        self.assertEqual([s["phase"] for s in activity.trail()], ["reading"])
        activity.emit("reply", "cancelled")
        activity.emit("reply", "choosing")
        self.assertEqual([s["phase"] for s in activity.trail()], ["choosing"])
        self.assertTrue(activity.clear("reply"))
        self.assertEqual(activity.trail(), [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_status_shortcuts_preserve_original_model_turn_until_expired(self):
        for phase in ("reading", "choosing", "preparing", "thinking", "answering", "complete"):
            activity.emit("reply", phase, engine="qwen")
            self.advance(1)
        expected = activity.trail()
        for sequence in (("reading", "complete"), ("reading", "preparing", "complete")):
            for phase in sequence:
                activity.emit("reply", phase)
                if phase != "complete":
                    self.assertTrue(activity.trail()[-1]["live"])
            rows = activity.trail()
            self.assertEqual([s["phase"] for s in rows], [s["phase"] for s in expected])
            self.assertEqual(rows[-1]["engine"], "qwen")
            self.assertFalse(any(row["live"] for row in rows))
            self.assertEqual(activity.read()[0]["engine"], "")
            self.advance(10)
        self.advance(86384)
        self.assertEqual([r["phase"] for r in activity.trail()], ["reading", "preparing", "complete"])
        self.assertTrue(activity.clear("reply"))
        self.assertFalse(list(self.root.iterdir()))

    def test_trail_cannot_mix_processes(self):
        activity.emit("reply", "reading")
        activity.emit("reply", "preparing", engine="qwen")
        snapshot = activity.trail()
        other = os.getpid() + 1
        lookup = activity._started
        with (
            patch.object(activity.os, "getpid", return_value=other),
            patch.object(activity, "_started", side_effect=lambda pid: 12 if pid == other else lookup(pid)),
        ):
            activity.emit("reply", "reading")
            activity.emit("reply", "thinking", engine="bolt")
            activity.emit("reply", "unavailable")
        self.assertEqual(activity.trail(), snapshot)
        activity.emit("reply", "answering", engine="qwen")
        self.assertEqual([s["phase"] for s in activity.trail()], ["reading", "preparing", "answering"])

    def test_stale_dead_and_wrong_boot_trails(self):
        activity.emit("reply", "thinking", engine="bolt")
        with patch.object(activity, "_started", return_value=None):
            self.assertEqual(activity.trail(), [])
        self.advance(151)
        self.assertEqual(activity.trail(), [])
        activity.emit("reply", "reading")
        activity.emit("reply", "complete")
        with patch.object(activity, "_started", return_value=None):
            self.assertEqual(len(activity.trail()), 2)
        with patch.object(activity, "_boot", return_value="other"):
            self.assertEqual(activity.trail(), [])
        self.advance(86401)
        self.assertEqual(activity.trail(), [])

    def test_bad_or_racing_sidecar_never_becomes_a_live_status(self):
        activity.emit("reply", "reading")
        path = self.root / "reply-trail.json"
        original = path.read_bytes()
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.advance(0.1)
        activity.emit("reply", "thinking")
        content = json.loads(path.read_bytes())
        path.write_bytes(original)
        self.assertEqual(activity.trail(), [])
        content[-1][0][0] = "untrusted text"
        path.write_text(json.dumps(content))
        self.assertEqual(activity.trail(), [])
        path.chmod(0o644)
        self.assertEqual(activity.trail(), [])
        path.chmod(0o600)
        path.write_bytes(b"{")
        self.assertEqual(activity.trail(), [])
        self.assertEqual(activity.read()[0]["phase"], "thinking")
        activity.emit("reply", "reading")
        self.assertEqual([s["phase"] for s in activity.trail()], ["reading"])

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
