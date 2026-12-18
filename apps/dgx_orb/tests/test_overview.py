"""Projection, connection provenance, hidden endpoints and view handoff without a desktop."""

from collections import namedtuple
import math
from pathlib import Path
import sys
from types import SimpleNamespace as Object
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_life_view as life  # noqa: E402
import francis_overview as graph  # noqa: E402

Node = namedtuple("Node", "key parent title detail kind epoch source connections", defaults=(0, None, None))


def root_node(*links, signals=(), partial=False):
    return Node(
        "francis",
        None,
        "Francis",
        "",
        "core",
        connections=Object(links=links, signals=Object(links=signals, partial=partial)),
    )


class Overview(unittest.TestCase):
    def setUp(self):
        self.feed = graph.Connections()
        self.a = Node("a", "francis", "First", "", "structure-skill")
        self.b = Node("b", "francis", "Second", "", "structure-skill")
        self.link = Object(a="a", b="b", fresh=True, declared_by=True)
        self.signal = Object(a="a", b="b", kind="Observation")
        self.enterContext(patch.object(graph.time, "time", return_value=300))

    def observe(self, now, *nodes, core=None):
        self.feed.observe([core or root_node(), *nodes], nodes, now)
        return self.feed.read(now)

    def test_orbit_moves_both_hit_points_together_and_respects_pause_growth_and_wrap(self):
        src = {"francis": (0, 0, 0), graph.ACTIVITY: (0, 1, 0), graph.JOURNAL: (0, -1, 0)}
        fixed = graph.fixed(src)
        self.assertEqual(list(fixed), ["francis"])
        self.assertEqual(len(src), 3)
        world = graph.emerging(lambda d, g: dict(d), fixed, {"new": ("francis", 0.2)})

        def frame(angle):
            return graph.orbit(world, {"francis": (355, 221, 1)}, 1300, 930, angle)

        self.assertNotEqual(frame(0), frame(0.1))
        # One real second on the standard 450-second rotation moves the satellites under four pixels.
        self.assertLess(math.dist(frame(0)[graph.ACTIVITY], frame(math.tau / 450)[graph.ACTIVITY]), 4)
        for angle in (0, 0.1, 0.31, 0.82, math.pi):
            a, b = (frame(angle)[k] for k in graph.MOONS)
            self.assertEqual(frame(angle), frame(angle))
            self.assertAlmostEqual(a[0] + b[0], 710)
            self.assertAlmostEqual(a[1] + b[1], 442)
            self.assertGreater(math.dist(a, b), 160)
            self.assertLess(math.dist(a, frame(angle + math.tau)[graph.ACTIVITY]), 1e-8)
        for key in graph.MOONS:
            x, _, z = world.get(key)
            self.assertLess(frame(math.atan2(-x, z) - 0.23)[key][1], 221)
        self.assertEqual(graph.orbit({}, {}, 1280, 760, 0), {})

    def test_first_observation_recovery_heartbeat_and_aged_out_pairs_are_quiet(self):
        self.assertFalse(self.observe(0, self.a, self.b, core=root_node(self.link))[1])
        self.assertFalse(self.observe(1, self.b, self.a, core=root_node(self.link))[1])
        self.observe(2, self.a)
        self.assertFalse(self.observe(3, self.b, self.a, core=root_node(self.link))[1])
        self.assertFalse(self.observe(15, self.b, self.a, core=root_node(signals=[self.signal]))[1])
        self.assertEqual(self.feed.read(22), ((), (), True))
        self.assertFalse(self.observe(23, self.a, self.b, self.a)[1])
        self.assertFalse(self.observe(24, self.a, self.b)[1])

    def test_real_change_without_new_nodes_is_distinct_from_source_activity(self):
        self.observe(0, self.a, self.b)
        live, new, _ = self.observe(1, self.a, self.b, core=root_node(self.link, signals=[self.signal]))
        self.assertFalse(live)
        self.assertEqual({e.kind for e in new}, {"link", "signal"})
        self.assertEqual(self.observe(4, self.a, self.b, core=root_node(self.link))[1], (new[0],))
        self.assertFalse(self.observe(7, self.a, self.b, core=root_node(self.link))[1])
        self.assertFalse(self.observe(8, self.a, self.b, core=root_node(signals=[self.signal], partial=True))[1])

    def test_new_task_then_running_on_existing_path_then_stopped(self):
        row = Node("job", "a", "Task", "", "queued", 298, Object(kind="board_task"))
        self.observe(0, self.a)
        self.assertEqual(len(self.observe(0.3, self.a, row)[1]), 1)
        active = row._replace(kind="live", epoch=300)
        self.observe(2, self.a, active)
        busy, new, _ = self.observe(7, self.a, active)
        self.assertEqual([(e.a, e.b) for e in busy], [("a", "job")])
        self.assertFalse(new)
        self.assertFalse(self.observe(8, self.a, row)[0])
        self.assertFalse(self.observe(9, self.a._replace(kind="stale"), active)[0])
        self.assertTrue(self.feed.read(16)[2])

    def test_no_hidden_endpoint_and_no_invented_edges_from_selection(self):
        e = graph.Edge("a", "b", "x", "y")
        frame = dict(hit_keys={"a"}, xy={"a": (200, 380, 1), "b": (312, 288, 1)})
        with patch.object(graph, "_wire") as wire:
            graph.draw(Mock(), 1280, 840, frame, (4, 2), life.synapses._point, ((e,), (), False), "b", 0)
            wire.assert_not_called()
            frame["hit_keys"].add("b")
            graph.draw(Mock(), 1280, 840, frame, (4, 2), life.synapses._point, ((e,), (), False), None, 0)
            self.assertEqual(wire.call_args.args[1:3], ((204, 382), (316, 290)))

    def test_handoff_shares_transition_and_does_not_loop_when_steady(self):
        m = graph.Motion()
        stage = life.Snapshot(stage="Testing", phase="checking")
        reading = graph.reading(self.feed, [], stage, 1)
        self.assertEqual(len(m.sample(reading, 1)), 2)
        next_stage = graph.reading(self.feed, [], life.Snapshot(stage="Pushing", phase="checking"), 1.1)
        self.assertEqual([i[2] for i in m.sample(next_stage, 1.1)], [1, 0])
        self.assertLess(m.sample(next_stage, 1.2)[0][2], 1)
        self.assertEqual(m.sample(next_stage, 2)[0][2], 0)
        self.assertFalse(m.sample(((), (), True), 2.1))
        self.assertEqual(m.sample(next_stage, 5)[0][2], 0)

    def test_overview_leaves_hive_briefing_and_trace_clicks_uncovered(self):
        for w, h in ((1680, 1050), (1920, 1080), (1440, 910), (1280, 810), (975, 700)):
            for selected in (True, False):
                box = graph.rect(w, h, selected)
                if not box:
                    continue
                x, y, width, height = box
                self.assertGreaterEqual(y, (118 if w >= 1680 else 142) + 392)
                if w >= 1440 and not selected:
                    self.assertGreaterEqual(y, (118 if w >= 1680 else 142) + 392 + 222)
                self.assertLessEqual(y + height, h - (385 if selected else 81))

    def test_verified_output_joins_journal_and_revocation_retires_click_content(self):
        feed = life.Feed()
        item = dict(
            status="saved",
            artifact="atom-access-" + "f" * 16 + ".md",
            saved_at=300,
            when="Monday",
            observed="Observed result",
        )
        data = dict(phase="waiting", entries=[dict(fact="Source", date="Today", work=item)])
        with (
            patch.object(life.state, "view", return_value=data),
            patch.object(life.delivery, "read", return_value=None),
            patch.object(life.panel.Feed, "_refresh"),
        ):
            nodes = feed.nodes(Node)
            child = nodes[-1]
            self.assertTrue(life.member(child))
            self.assertEqual(child.parent, graph.JOURNAL)
            self.assertNotIn("Observed result", str(nodes))
            self.assertNotIn(item["artifact"], str(nodes))
            self.assertIn("Observed result", str(feed.inspect(child.key)))
            self.observe(1, nodes[-2])
            self.assertEqual(self.observe(2, *nodes[-2:])[1][0].detail, "Private brief")
            data["entries"].clear()
            self.assertNotIn(child, feed.nodes(Node))
            self.assertIn("no longer verified", str(feed.inspect(child.key)))


if __name__ == "__main__":
    unittest.main()
