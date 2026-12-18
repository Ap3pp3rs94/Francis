"""The same live paths drive the map, its inspector and the compact Orb."""

from collections import namedtuple
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_capability_view as layer  # noqa: E402
import francis_life_view as life  # noqa: E402


Node = namedtuple("Node", "key parent title detail kind epoch source connections", defaults=(0, None, None))
CORE = Node("francis", None, "Francis", "", "core")
LEAF = Node(
    "cap-chat.message.send",
    "capdomain-chat",
    "Send message",
    "Previously used",
    "cap-seen",
    10,
    SimpleNamespace(kind="capability_catalog", record_id="chat.message.send"),
)
NODES = (CORE, Node("capdomain-chat", "francis", "Chat", "", "cap-domain"), LEAF, *layer.local_nodes(Node))
INFERENCE = "cap-@local.inference"
REPLY = dict(lane="reply", phase="thinking", engine="qwen", live=True, age=0)
KEY = LEAF.source.record_id


class MapCapabilities(unittest.TestCase):
    def setUp(self):
        self.registry = layer.index(NODES)

    def test_no_activity_from_catalog_history_focus_or_generic_tool_phase(self):
        self.assertEqual(layer.active(self.registry, (), [dict(REPLY, phase="using_tool")], None), ())
        self.assertEqual(
            layer.active(self.registry, ("message.send", "local.orb_post_message", "local.routing"), [], None), ()
        )
        self.assertIsNone(layer.caption((), False))
        self.assertEqual(layer.caption((), True)[0], "MAP")

    def test_only_exact_typed_current_ids(self):
        (edge,) = layer.active(self.registry, (KEY, KEY), [REPLY], None)
        self.assertEqual((edge.a, edge.b, edge.detail), (LEAF.parent, LEAF.key, "Catalog · " + KEY))
        for wrong in (
            LEAF._replace(detail="Stale catalog · last used"),
            LEAF._replace(source=None),
            LEAF._replace(key="cap-other"),
            LEAF._replace(source=SimpleNamespace(kind="capability_catalog")),
            LEAF._replace(parent="francis"),
        ):
            self.assertEqual(layer.active(layer.index((CORE, wrong)), (KEY,), [], None), ())
        self.assertFalse(layer.index((*NODES, LEAF)))

    def test_concurrent_work_identifies_model_lane_and_journal(self):
        edges = layer.active(
            self.registry, ("local.inference", "local.nightly"), [REPLY], life.Snapshot(phase="verifying")
        )
        self.assertEqual([e.b for e in edges], [INFERENCE, "cap-@local.nightly", "cap-@local.journal_verifying"])
        self.assertEqual(edges[0].a, life.work.lanes.KEYS["reply"])
        self.assertEqual(edges[-1].a, life.KEY)
        self.assertEqual(layer.caption(edges, False), ("LIVE", "Local inference · Qwen", "+2 more"))
        self.assertNotIn(LEAF.key, [e.b for e in edges])

    def test_only_current_explicit_phases(self):
        rows = [dict(REPLY, phase="preparing", live=False), dict(REPLY, lane="warmup", phase="preparing")]
        (edge,) = layer.active(self.registry, (), rows, life.Snapshot(phase="saved"))
        self.assertEqual(edge.b, "cap-@local.preload")
        self.assertEqual(edge.a, life.work.lanes.KEYS["warmup"])

    def test_disappears_on_finish_and_stale_reads_without_rebuilding(self):
        feed = life.Feed()
        feed.observe(NODES, NODES[1:])
        with (
            patch.object(feed.reader, "read", return_value=[]),
            patch.object(feed.reader, "trail", return_value=[]),
            patch.object(life, "_read", return_value=None),
            patch.object(layer.calls, "read", side_effect=[("local.inference",), ()]),
        ):
            feed._refresh()
            now = time.monotonic()
            self.assertEqual(feed._paths(now)[0][0][0].b, INFERENCE)
            view, active = feed._details(None)
            self.assertTrue(active)
            self.assertIn("Local inference", [i.text for i in view.items])
            self.assertNotIn("No active work", [i.text for i in view.items])
            self.assertFalse(feed._paths(now + 1.01)[0][0])
            feed._refresh()
            self.assertFalse(feed._paths(time.monotonic())[0][0])
            self.assertFalse(feed._details(None)[1])
            feed._calls = now + 9, ("local.inference",)
            self.assertFalse(feed._paths(now + 9)[0][0])

    def test_active_label_uses_presented_positions_in_both_modes(self):
        edges = layer.active(self.registry, ("local.inference",), [], None)
        xy = {INFERENCE: (585, 350, 1), "capdomain-@local": (605, 390, 1)}
        frame = dict(nodes=NODES, xy=xy, hit_keys=frozenset(xy))
        for focus in (False, True):
            ui = Mock()
            with patch.object(layer.work.graph, "_light") as mark:
                boxes = layer.draw(Mock(), ui, 1200, 800, dict(frame, cap_focus=focus), (10, 20), None, edges, [])
                self.assertEqual(mark.call_args_list[0].args[1], (595, 370))
                self.assertTrue(boxes)
                self.assertEqual(ui.label.call_args.args[3], "Local inference")
        for hidden in (dict(frame, hit_keys=()), dict(frame, xy={})):
            ui = Mock()
            layer.draw(Mock(), ui, 1200, 800, hidden, (0, 0), None, edges, [])
            ui.label.assert_not_called()

    def test_quiet_focus_has_no_live_markers(self):
        xy = {INFERENCE: (585, 350, 1), "capdomain-@local": (605, 390, 1)}
        frame = dict(nodes=NODES, xy=xy, hit_keys=frozenset(xy), cap_focus=True)
        ui = Mock()
        with patch.object(layer.work.graph, "_light") as mark:
            layer.draw(Mock(), ui, 1200, 800, frame, (0, 0), None, (), [])
            self.assertTrue(mark.called)
            self.assertTrue(all(call.args[2] == layer.work.graph.SKY for call in mark.call_args_list))
            ui.label.assert_not_called()


if __name__ == "__main__":
    unittest.main()
