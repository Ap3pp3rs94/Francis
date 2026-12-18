"""The six lane inspectors use the same local sample as the overview."""

from collections import namedtuple
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_lanes as lanes  # noqa: E402

activity = lanes.panel.activity
Node = namedtuple("Node", "key parent title detail kind")


class Lanes(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.folder = Path(self.enterContext(TemporaryDirectory())) / "activity"
        self.enterContext(patch.object(activity, "ROOT", self.folder))
        self.enterContext(patch.object(activity.time, "clock_gettime_ns", side_effect=lambda _: int(self.now * 1e9)))

    def view(self, lane):
        return lanes.content(lane, activity.read(), activity.trail(), False, self.now)

    def text(self, lane):
        return "\n".join(line.text for line in self.view(lane))

    def test_permanent_children_even_before_first_signal(self):
        hub, *children = lanes.nodes(Node, activity.read(), False)
        self.assertEqual((hub.key, hub.parent, hub.title), (lanes.strip.KEY, "francis", "Live activity"))
        self.assertIsNone(lanes.lane_for(hub.key))
        self.assertIsNone(lanes.lane_for("francis-activity-lane-spoof"))
        self.assertEqual(
            [child.title for child in children],
            ["Reply", "Model preload", "Reflection", "Review", "Prediction", "Business"],
        )
        self.assertEqual({lanes.lane_for(child.key) for child in children}, set(activity.LANES))
        for child in children:
            self.assertEqual((child.parent, child.kind), (hub.key, "surface"))
            lane = lanes.lane_for(child.key)
            self.assertEqual(lanes.status(lane, (), False)[0], "QUIET")
            self.assertEqual(self.text(lane), "No active work")
        self.assertFalse(self.folder.exists())

    def test_live_work_counted_once_and_node_details_do_not_tick(self):
        activity.emit("warmup", "preparing", engine="bolt")
        activity.emit("reply", "thinking", engine="flash")
        activity.emit("business", "saved", focus="offer")
        nodes = lanes.nodes(Node, activity.read(), False)
        self.assertEqual(nodes[0].detail, "2 active lanes")
        self.assertEqual([n.title for n in nodes if n.kind == "live"], ["Reply", "Model preload"])
        self.assertEqual(nodes[1].detail, "Thinking · Flash")
        self.assertIn("Bolt", nodes[2].detail)
        self.now += 12
        self.assertEqual(nodes, lanes.nodes(Node, activity.read(), False))
        self.assertEqual(self.view("reply")[0].note, "12s")
        self.now += 150
        self.assertFalse(any(n.kind == "live" for n in lanes.nodes(Node, activity.read(), False)))

    def test_stale_samples_suppress_history_and_activity(self):
        activity.emit("review", "saved", ref=22, focus="baseline")
        activity.emit("reply", "thinking", engine="flash")
        rows, trail = activity.read(), activity.trail()
        self.assertEqual(lanes.current(rows, trail, True), ((), (), True))
        self.assertTrue(all(n.kind == "stale" for n in lanes.nodes(Node, rows, True)))
        for lane in lanes.TITLES:
            self.assertEqual(lanes.status(lane, rows, True)[0], "STALE")
            items = lanes.content(lane, rows, trail, True, self.now)
            self.assertEqual([item.text for item in items], ["Live updates unavailable"])

    def test_time_breakdown_follows_only_the_current_reply(self):
        activity.emit("reply", "preparing", engine="flash")
        self.now += 1
        activity.emit("reply", "thinking", engine="qwen")
        self.now += 2
        activity.emit("review", "revised", ref=19, focus="atom_cohort")
        for lane in (None, "reply"):
            items = self.view(lane)
            self.assertIn(("REPLY IN PROGRESS", "3.0s"), [(item.text, item.note) for item in items])
            steps = [item for item in items if item.kind == "step"]
            self.assertEqual([item.note for item in steps], ["1.0s", "2.0s"])
            self.assertIn("Flash", steps[0].text)
            self.assertIn("Qwen", steps[1].text)
            self.assertNotIn("#19", str(items))
        for lane in set(lanes.KEYS) - {"reply"}:
            self.assertEqual(self.text(lane), "No active work")
        activity.emit("reply", "complete", engine="qwen")
        self.assertTrue(activity.trail())
        self.assertEqual(lanes.current(activity.read(), activity.trail(), False), ((), (), False))
        self.assertEqual(self.text("reply"), "No active work")
        self.assertEqual(self.text(None), "No active work")

    def test_completed_run_retained_by_a_shortcut_never_appears_on_the_map(self):
        activity.emit("reply", "thinking", engine="flash")
        self.now += 1
        activity.emit("reply", "complete", engine="flash")
        self.now += 1
        activity.emit("reply", "reading")
        activity.emit("reply", "complete")
        self.assertEqual(activity.trail()[-1]["engine"], "flash")
        activity.emit("review", "comparing", focus="atom_repeat")
        rows, trail, stale = lanes.current(activity.read(), activity.trail(), False)
        self.assertEqual([row["lane"] for row in rows], ["review"])
        self.assertEqual((trail, stale), ((), False))
        self.assertIn("Comparing evidence", self.text(None))
        self.assertNotIn("Flash", self.text(None))
        self.assertEqual(self.text("reply"), "No active work")

    def test_non_live_signals_never_change_quiet_nodes_or_add_inspector_content(self):
        empty = lanes.nodes(Node, (), False)
        for lane, phase in (
            ("model", "waiting"),
            ("model", "discarded"),
            ("business", "unavailable"),
            ("prediction", "inconclusive"),
            ("prediction", "missed"),
            ("prediction", "confirmed"),
            ("review", "checked"),
            ("review", "paused"),
            ("warmup", "complete"),
            ("reply", "cancelled"),
        ):
            with self.subTest(lane=lane, phase=phase):
                activity.emit(lane, phase, engine="flash", ref=9, focus="atom_cohort")
                rows = activity.read()
                self.assertTrue(rows)
                self.assertEqual(lanes.nodes(Node, rows, False), empty)
                for key in (None, lane):
                    self.assertEqual(lanes.status(key, rows, False), ("QUIET", "No active work"))
                    self.assertEqual(self.view(key), [lanes.panel.Line("headline", "No active work")])

    def test_crossed_reads_keep_current_stage_but_drop_incompatible_timings(self):
        activity.emit("reply", "preparing", engine="bolt")
        self.now += 1
        activity.emit("reply", "thinking", engine="qwen")
        rows, trail = activity.read(), activity.trail()
        for changes in ({"phase": "answering"}, {"engine": "flash"}, {"live": False}, {"lane": "model"}):
            with self.subTest(changes=changes):
                mismatched = [trail[0], dict(trail[-1], **changes)]
                self.assertEqual(lanes.current(rows, mismatched, False), (tuple(rows), (), False))
                for lane in (None, "reply"):
                    items = lanes.content(lane, rows, mismatched, False, self.now)
                    self.assertEqual([item.kind for item in items], ["headline", "body"])
                    self.assertIn("Thinking · Qwen", items[0].text)
        self.assertEqual(lanes.current((), trail, False), ((), (), False))
        self.assertFalse(lanes.current(rows, [dict(trail[0], phase="complete"), trail[-1]], False)[1])

    def test_current_review_keeps_its_focus_without_previous_reviews_or_suggestions(self):
        activity.emit("review", "checked", ref=7, focus="atom_repeat")
        activity.emit("review", "comparing", focus="venture")
        for lane in (None, "review"):
            items = self.view(lane)
            self.assertEqual([item.kind for item in items], ["headline", "body"])
            self.assertIn(activity.FOCUS["venture"], items[0].text)
            self.assertEqual(items[1].text, activity.ACTIVE["comparing"][1])
            for old in ("#7", "ATOM", "/judgment", "Next check"):
                self.assertNotIn(old, str(items))
        activity.emit("review", "paused")
        self.assertEqual(self.text("review"), "No active work")

    def test_projection_uses_enumerated_copy_without_another_read(self):
        activity.emit("business", "simulating", focus="simulation")
        activity.emit("reply", "using_tool", engine="bolt")
        rows = [dict(row, label="SECRET", detail="SECRET", message="SECRET") for row in activity.read()]
        trail = [dict(step, label="SECRET") for step in activity.trail()]
        with (
            patch.object(activity, "read", side_effect=AssertionError),
            patch.object(activity, "trail", side_effect=AssertionError),
        ):
            nodes = lanes.nodes(Node, rows, False)
            for lane in (None, "reply", "business"):
                lines = lanes.content(lane, rows, trail, False, self.now)
                self.assertNotIn("SECRET", str(lines) + str(nodes))
                if lane != "reply":
                    self.assertIn("fictional", str(lines))


if __name__ == "__main__":
    unittest.main()
