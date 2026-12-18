"""Exercise Map activity against isolated lane files without a desktop or Cairo."""

from collections import namedtuple
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "map"))
import francis_map_activity as display

activity = display.activity
Node = namedtuple("Node", "key parent title detail kind")


class MapActivity(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "activity"
        self.enterContext(patch.object(activity, "ROOT", self.folder))
        self.now = 100.0
        self.enterContext(patch.object(display.time, "monotonic", side_effect=lambda: self.now))
        self.enterContext(patch.object(activity.time, "clock_gettime_ns", side_effect=lambda _: int(self.now * 1e9)))
        self.feed = display.Feed()
        # Sample synchronously via nodes() so no daemon can outlive the temporary directory.
        self.enterContext(patch.object(self.feed, "_visible"))

    def paint(self, w=1680, h=1050):
        ui = Mock()
        with patch.object(activity, "read", side_effect=AssertionError("Painting must use the cached sample")):
            self.feed.paint(Mock(), w, h, ui)
        return [call.args[3] for call in ui.label.call_args_list], ui.glass.call_args.args[1]

    def test_active_reply_becomes_a_timestamped_result(self):
        activity.emit("reply", "answering", engine="qwen")
        (node,) = self.feed.nodes(Node)
        self.assertEqual(
            (node.key, node.parent, node.title, node.kind), (display.KEY, "desktop", display.TITLE, "live")
        )
        self.assertIn("Writing a reply", node.detail)
        self.assertIn("Qwen", node.detail)
        self.now += 2
        self.assertEqual(self.paint()[0], ["LIVE", node.detail, "2s"])
        activity.emit("reply", "complete", engine="qwen")
        (done,) = self.feed.nodes(Node)
        self.assertEqual(done.key, node.key)
        self.assertEqual(done.kind, "surface")
        self.assertIn("Complete", done.detail)
        self.now += 1
        self.assertEqual(self.paint()[0], ["LAST", done.detail, "1s ago"])
        title, lines = self.feed.inspect()
        self.assertEqual(title, display.TITLE)
        self.assertTrue(lines[0].startswith("Snapshot at "))
        self.assertIn("No active steps reported.", lines)
        self.assertNotIn("Writing a reply", str(lines))

    def test_stale_sample_never_advertises_active_work(self):
        self.assertEqual(self.paint()[0][0], "STALE")
        activity.emit("model", "preparing", engine="flash")
        self.feed.nodes(Node)
        self.assertEqual(self.paint()[0][0], "LIVE")
        self.now += display.STALE + 1
        labels, _ = self.paint()
        self.assertEqual(labels[0], "STALE")
        self.assertNotIn("Flash", str(labels))
        activity.emit("model", "unavailable", engine="flash")
        self.feed.nodes(Node)
        self.assertEqual(self.paint()[0][0], "CHECK")
        self.now += 86401
        self.feed.nodes(Node)
        self.assertEqual(self.paint()[0][0], "QUIET")

    def test_older_sampler_finishing_late_cannot_restore_completed_work(self):
        activity.emit("reply", "thinking")
        read = activity.read

        def delayed_read():
            older = read()
            self.now += 1
            activity.emit("reply", "complete")
            with patch.object(activity, "read", read):
                self.feed.nodes(Node)
            return older

        with patch.object(activity, "read", side_effect=delayed_read):
            self.feed.nodes(Node)
        self.assertEqual(self.paint()[0][0], "LAST")
        self.assertIn("Complete", self.paint()[0][1])

    def test_live_lanes_precede_newer_outcomes_and_inspector_shows_both(self):
        activity.emit("review", "comparing", focus="atom_access")
        self.now += 1
        activity.emit("reply", "thinking", engine="bolt")
        self.now += 1
        activity.emit("prediction", "confirmed", ref=7, focus="venture")
        self.feed.nodes(Node)
        state, label, age = self.paint()[0]
        self.assertEqual((state, age), ("LIVE", "+1 more"))
        self.assertIn("Reply", label)
        _, lines = self.feed.inspect()
        boundary = lines.index("Recent outcomes")
        self.assertIn("In progress", lines[:boundary])
        self.assertIn("ATOM signup and access", str(lines[:boundary]))
        self.assertIn("Bolt", str(lines[:boundary]))
        self.assertIn("Prediction #7", str(lines[boundary:]))
        self.assertIn("/judgment show 7", str(lines[boundary:]))

    def test_specific_result_survives_a_generic_completion_but_not_a_failure(self):
        activity.emit("business", "saved")
        self.now += 0.25
        activity.emit("reply", "complete")
        self.feed.nodes(Node)
        self.assertIn("Business", self.paint()[0][1])
        self.now += 0.25
        activity.emit("reply", "unavailable")
        self.feed.nodes(Node)
        self.assertEqual(self.paint()[0][0], "CHECK")
        self.assertIn("Unavailable", self.paint()[0][1])

    def test_inspection_and_graph_reads_never_create_or_change_files(self):
        self.feed.nodes(Node)
        self.feed.inspect()
        self.assertFalse(self.folder.exists())
        activity.emit("business", "drafting")

        def snapshot():
            return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes()) for p in self.folder.iterdir()}

        before = snapshot()
        self.assertIn("business.json", before)
        self.feed.nodes(Node)
        self.assertIn("Drafting an offer", str(self.feed.inspect()))
        self.assertEqual(snapshot(), before)

    def test_label_avoidance_tracks_the_painted_strip_across_layouts(self):
        self.feed.nodes(Node)
        for width, height in ((1920, 1080), (1680, 1050), (1366, 768), (320, 480)):
            with self.subTest(width=width):
                _, (x, y, w, h) = self.paint(width, height)
                (bounds,) = self.feed.blocked(width, height)
                left, top, right, bottom = bounds
                self.assertTrue(0 <= left < x < x + w < right <= width)
                self.assertTrue(0 <= top < y < y + h < bottom <= height)
                if width >= 1680:
                    self.assertLess(right, width - 428)  # Leave room for Reply.
                    self.assertGreater(left, 716)  # Clear the optional new-skills control.
                else:
                    self.assertLess(bottom, height - 68)  # Stay above zoom.


if __name__ == "__main__":
    unittest.main(verbosity=2)
