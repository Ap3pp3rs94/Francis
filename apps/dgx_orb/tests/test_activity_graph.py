"""Exercise the projected activity branch with synthetic snapshots and a recording canvas."""

from collections import namedtuple
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_activity_graph as graph  # noqa: E402

Node = namedtuple("Node", "key parent title detail kind source", defaults=[None])
HUB = graph.KEY
REPLY = graph.lanes.KEYS["reply"]
LIVE = dict(lane="reply", phase="thinking", live=True, engine="flash", ref=None)


class ActivityGraph(unittest.TestCase):
    def setUp(self):
        for method in ("read", "trail"):
            self.enterContext(patch.object(graph.strip.activity, method, side_effect=AssertionError("Unexpected I/O")))
        self.nodes = graph.lanes.nodes(Node, [LIVE], False)
        self.xy = {"francis": (960, 580, 1)}
        self.xy.update({k: (960 + x * 450, 580 + y * 440, 1 + z) for k, (x, y, z) in graph.SLOTS.items()})
        self.blocked = [(917, 536, 1003, 641), (0, 0, 1920, 119), (0, 132, 354, 988), (1492, 128, 1920, 988)]
        self.c = Mock()
        self.ui = Mock(MIST=(0.9, 0.9, 1))

    def draw(self, selected=None, alpha=None):
        return graph.draw(self.c, 1920, 1080, self.nodes, self.xy, selected, alpha or {}, self.blocked, self.ui)

    def test_membership_requires_exact_source_free_parent_pairs(self):
        self.assertEqual({n.key for n in self.nodes}, set(graph.SLOTS))
        for node in self.nodes:
            self.assertTrue(graph.member(node))
            self.assertFalse(graph.member(node._replace(parent="desktop")))
            self.assertFalse(graph.member(node._replace(source=object())))
            self.assertFalse(graph.member(node._replace(key=node.key + "-extra")))

    def test_world_slots_are_distinct_and_independent_of_node_order_and_status(self):
        def place(nodes):
            branches = {}
            world = {"francis": (0, 0, 0)}
            for n in nodes:
                branches.setdefault(n.parent, []).append((n.key, False))
                world[n.key] = (1, 1, 1)
            graph.place(world, branches)
            return world

        active = place(self.nodes)
        self.assertEqual(len(set(active.values())), len(active))
        self.assertEqual(active, place(reversed(graph.lanes.nodes(Node, (), True))))
        self.assertEqual(active["francis"], (0, 0, 0))

    def test_place_never_adds_missing_points_or_moves_other_branches(self):
        branches = {
            "francis": [(HUB, False)],
            HUB: [(REPLY, True), ("other", False), (graph.lanes.KEYS["model"], False)],
        }
        world = {REPLY: (1, 2, 3), "other": (2, 3, 4)}
        original = dict(world)
        graph.place(world, branches)
        self.assertEqual(world, original)
        world[HUB] = (3, 4, 5)
        graph.place(world, branches)
        self.assertEqual(world, {**original, HUB: graph.SLOTS[HUB]})

    def test_crowded_view_prioritizes_selection_and_respects_existing_panels(self):
        coincident = {HUB: (280, 120, 1), REPLY: (280, 120, 0.8)}
        self.assertEqual(list(graph._boxes(320, 240, coincident, REPLY, [])), [REPLY])
        self.assertFalse(graph._boxes(320, 240, coincident, REPLY, [(0, 0, 250, 240)]))
        self.assertFalse(graph._boxes(320, 240, {REPLY: (-1, 120, 1)}, REPLY, []))

    def test_draw_uses_current_projection_for_only_the_live_path(self):
        self.xy[REPLY] = (601.5, 440.25, 1.2)
        self.assertFalse(self.draw("other"))
        starts = {c.args for c in self.c.move_to.call_args_list}
        ends = {c.args for c in self.c.line_to.call_args_list}
        self.assertEqual(starts, {self.xy["francis"][:2], self.xy[HUB][:2]})
        self.assertEqual(ends, {self.xy[HUB][:2], self.xy[REPLY][:2]})
        self.c.set_operator.assert_not_called()
        self.ui.label.assert_not_called()

    def test_missing_or_invisible_hub_cannot_highlight_a_detached_lane(self):
        self.assertFalse(self.draw(REPLY, {HUB: 0.11}))
        del self.xy[HUB]
        self.assertFalse(self.draw(REPLY))
        self.assertFalse(self.c.mock_calls)

    def test_faded_and_untrusted_lanes_do_not_trigger_focus_or_live_links(self):
        self.assertFalse(self.draw(REPLY, {REPLY: 0.05}))
        self.nodes = [n._replace(source=object()) if n.key == REPLY else n for n in self.nodes]
        self.assertFalse(self.draw(REPLY))
        self.c.line_to.assert_not_called()
        self.ui.label.assert_not_called()

    def test_stale_snapshot_has_no_live_stroke_or_work_claim(self):
        self.nodes = graph.lanes.nodes(Node, [LIVE], True)
        self.assertFalse(self.draw())
        self.c.line_to.assert_not_called()
        colors = {call.args[:3] for call in self.c.set_source_rgba.call_args_list}
        self.assertIn(graph.AMBER, colors)
        self.assertNotIn(graph.SEA, colors)
        self.assertTrue(self.draw(HUB))
        labels = [call.args[3] for call in self.ui.label.call_args_list]
        self.assertIn("Live updates unavailable", labels)
        self.assertFalse(any("Thinking" in text for text in labels))

    def test_reserved_space_suppresses_callouts_without_dropping_focus(self):
        self.blocked = [(0, 0, 1920, 1080)]
        self.assertTrue(self.draw(REPLY))
        self.ui.label.assert_not_called()
        self.ui.rect.assert_not_called()
        self.assertIn(self.xy[REPLY][:2], {call.args[:2] for call in self.c.arc.call_args_list})

    def test_focus_labels_avoid_core_panels_nodes_and_each_other_without_moving_hit_targets(self):
        xy, blocked = dict(self.xy), list(self.blocked)
        self.assertTrue(self.draw(REPLY))
        self.assertEqual((self.xy, self.blocked), (xy, blocked))
        self.assertEqual(self.c.save.call_count, self.c.restore.call_count)
        self.c.arc_negative.assert_called_once()
        self.assertEqual(self.c.arc_negative.call_args.args[:2], xy["francis"][:2])
        labels = [call.args[3] for call in self.ui.label.call_args_list]
        self.assertCountEqual(
            labels, [n.title for n in self.nodes] + [n.detail for n in self.nodes if n.key in (HUB, REPLY)]
        )
        self.assertNotIn("No active work", labels)
        blocked.extend((x - 14, y - 14, x + 14, y + 14) for x, y, _ in xy.values())
        for call in self.ui.rect.call_args_list:
            x, y, w, h = call.args[1]
            self.assertTrue(0 <= x < x + w <= 1920 and 0 <= y < y + h <= 1080)
            for left, top, right, bottom in blocked:
                self.assertTrue(x + w <= left or y + h <= top or x >= right or y >= bottom)
            blocked.append((x, y, x + w, y + h))


if __name__ == "__main__":
    unittest.main()
