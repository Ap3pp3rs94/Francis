"""Only saved results grow the graph. Only live paired calls illuminate it."""

from collections import namedtuple
from dataclasses import replace
from itertools import combinations
import math
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_life_view as life  # noqa: E402


Node = namedtuple("Node", "key parent title detail kind epoch source connections", defaults=(0, None, None))
lessons, overview, growth = life.lessons, life.overview, life.growth
GOAL = growth.Goal("numbers", 7, "repair", 2, 3, 2, 1, 0)
VIEW = growth.Outlook(goals=(GOAL,))
KEYS = ("francis-lesson-numbers", "francis-result-numbers", "francis-goal-numbers")
ALL = growth.Outlook(goals=tuple(replace(GOAL, topic=name, cycle=i) for i, name in enumerate(growth.TITLES, 1)))


def world_for(view):
    world = {key: (0, 0, 0) for key in ("francis", *overview.MOONS)}
    branches = {"francis": [(key, False) for key in overview.MOONS]}
    for node in lessons.nodes(Node, view):
        branches.setdefault(node.parent, []).append((node.key, False))
    life.place(world, branches)
    return overview.fixed(world)


def frame_for(view, selected=None):
    positions = overview.orbit(world_for(view), {"francis": (720, 450, 1)}, 1440, 900, 0)
    return dict(
        key=("revision", 1440, 900, 1, selected, (), None, False, None),
        nodes=list(lessons.nodes(Node, view)),
        xy=positions,
        hit_keys=set(positions),
    )


class GrowthPoints(unittest.TestCase):
    def test_ids_and_lineage_remain_stable_when_the_goal_changes(self):
        for phase in ("repair", "verify", "retest", "restore", "resolved"):
            goal = replace(GOAL, phase=phase, cycle=8, passed=2 if phase == "resolved" else 1)
            nodes = list(lessons.nodes(Node, growth.Outlook(goals=(goal,))))
            self.assertEqual(tuple(n.key for n in nodes), KEYS)
            self.assertEqual(tuple(n.parent for n in nodes), (life.KEY, *KEYS[:2]))
            for n in nodes:
                self.assertTrue(life.member(n))
                self.assertFalse(life.member(n._replace(parent="francis")))
                self.assertFalse(life.member(n._replace(source="chat")))
                self.assertFalse(life.member(n._replace(kind="live")))
            self.assertEqual(nodes[-1].title, goal.title)
            self.assertIn("5/24 missed", nodes[1].title)
            self.assertEqual("Goal met" in nodes[-1].detail, phase == "resolved")
        self.assertFalse(lessons.topic("francis-result-wrong-numbers"))
        self.assertFalse(lessons.topic("francis-goal-unknown"))

    def test_journal_and_committed_focus_for_both_points_and_withdrawal(self):
        with (
            patch.object(life.state, "view", return_value={"phase": "waiting", "entries": []}),
            patch.object(growth, "read", return_value=VIEW),
        ):
            scene = life._journal(life.Snapshot())
        self.assertIn(GOAL.evidence, str(scene.items))
        self.assertIn(GOAL.detail, str(scene.items))
        feed = life.Feed()
        feed.overlay = True
        for obj, method in [
            (feed, "_visible"),
            (feed, "_clock_for_map"),
            (feed.gaze, "draw"),
            (life.work.graph, "draw"),
        ]:
            self.enterContext(patch.object(obj, method))
        self.enterContext(patch.object(feed, "_current", return_value=((), (), False)))
        for key, label in zip(KEYS[1:], ("OBSERVED RESULT", "NEXT GOAL")):
            feed._life = (time.monotonic(), scene, None)
            frame = frame_for(VIEW, key)
            feed.present(Mock(), 1440, 900, frame, (5, -3), key, Mock(), Node)
            self.assertEqual(feed.focus, ("revision", "lesson.numbers"))
            items, active = feed._life_content(key)
            self.assertFalse(active)
            self.assertEqual(items[1].text, label)
            self.assertIn(GOAL.detail, str(items))
            self.assertIn(GOAL.evidence, str(items))
            self.assertEqual(feed.inspect(key)[1].key, key)
            feed._life = (
                time.monotonic(),
                life.Snapshot(outlook=growth.Outlook(topic="numbers", basis="requested")),
                None,
            )
            self.assertIn("unavailable", str(feed._life_content(key)))
            feed.present(Mock(), 1440, 900, frame, (5, -3), key, Mock(), Node)
            self.assertNotEqual(feed.focus[1], "lesson.numbers")

    def test_six_branches_survive_growth_pause_and_wrap_without_hit_collisions(self):
        projected = overview.emerging(lambda w, g: dict(w), world_for(ALL), {})
        self.assertEqual(len(projected.practice), 18)

        def project(angle):
            return overview.orbit(projected, {"francis": (530, 310, 1)}, 1060, 620, angle)

        start = project(0)
        self.assertEqual(start, project(0))
        self.assertNotEqual(start, project(0.1))
        self.assertEqual(len(start), 21)
        for key, pos in project(math.tau).items():
            self.assertLess(math.dist(start[key], pos), 1e-8)
        for angle in (0, 0.8, 1.7, 4.1):
            xy = project(angle)
            self.assertGreater(min(math.dist(a, b) for a, b in combinations(xy.values(), 2)), 20)
            j = xy[life.KEY]
            skill, result, goal = (xy[k] for k in KEYS)
            self.assertAlmostEqual(
                math.dist(j, skill) + math.dist(skill, result) + math.dist(result, goal), math.dist(j, goal)
            )
        for key in KEYS:
            self.assertEqual(start[key], overview.orbit(world_for(VIEW), {"francis": (530, 310, 1)}, 1060, 620, 0)[key])

    def test_pending_goal_is_quiet_and_only_paired_work_highlights_its_connections(self):
        frame = frame_for(VIEW)
        calls = {"lesson.study.numbers", "local.nightly"}
        for keys in (
            set(),
            {"lesson.study.numbers"},
            {"local.nightly"},
            {"lesson.study.reference", "local.nightly"},
            calls,
        ):
            edges = lessons.active(VIEW, keys)
            with patch.object(life.work.graph, "_line") as line:
                lessons.draw(Mock(), 1440, 900, frame, (0, 0), KEYS[-1], VIEW, edges)
            wires = [c for c in line.call_args_list if c.args[3] == overview.SEA]
            self.assertEqual(len(wires), 3 if keys == calls else 0)
        frame["hit_keys"].remove(KEYS[1])
        with patch.object(life.work.graph, "_line") as line:
            lessons.draw(Mock(), 1440, 900, frame, (0, 0), None, VIEW, ())
        self.assertEqual(line.call_count, 1)

    def test_at_most_two_captions_respect_pan_and_covered_points(self):
        frame = frame_for(ALL)
        ui = Mock()
        args = (Mock(), 1440, 900, frame, (7, 4), KEYS[-1], ALL, (), ui)
        boxes = lessons.draw(*args)
        self.assertEqual(len(boxes), 2)
        self.assertIn(GOAL.title, [c.args[3] for c in ui.label.call_args_list])
        for x, y, _ in frame["xy"].values():
            self.assertFalse(any(a <= x + 7 <= c and b <= y + 4 <= d for a, b, c, d in boxes))
        self.assertFalse(lessons.draw(*args, barriers=[(0, 0, 1440, 900)]))

    def test_new_points_only_count_once_after_a_complete_baseline(self):
        moon = Node(life.KEY, "francis", "Journal", "", "surface")
        core = Node("francis", None, "Francis", "", "surface")
        nodes = list(lessons.nodes(Node, VIEW))
        feed = overview.Connections()
        feed.observe([core, moon, *nodes[:1]], nodes[:1], 0)
        feed.observe([core, moon, *nodes], nodes, 1)
        active, new, _ = feed.read(1)
        self.assertFalse(active)
        self.assertEqual([e.b for e in new], list(KEYS[1:]))
        feed.observe([core, moon, *nodes], nodes, 7)
        self.assertEqual(feed.read(7), ((), (), False))
        feed = overview.Connections()
        feed.observe([core, moon, *nodes], nodes, 1)
        self.assertEqual(feed.read(1), ((), (), False))


if __name__ == "__main__":
    unittest.main()
