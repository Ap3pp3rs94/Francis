"""Check the shared projection, activity gating and renderer upgrades without starting any work."""

from collections import namedtuple
from datetime import date, timedelta
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]

import attach  # noqa: E402
import francis_growth as growth  # noqa: E402
import francis_life_view as life  # noqa: E402

TODAY = date.today().isoformat()
PLAN = dict(topic="evidence", basis="requested")
DAYTIME = dict(day=TODAY, rounds=(3, 2), scores=(), posted=False)
RUN = dict(day=TODAY, cycle=4, topic="numbers", basis="rotation", rounds=(5, 2), scores=(("qwen", 8, 10, True),))
PAIR = ("local.continuous", "lesson.study.numbers")
Node = namedtuple("Node", "key parent title detail kind epoch source", defaults=(0, None))


def view(**fields):
    payload = growth.project("", dict(PLAN, **fields))
    return growth.decode(json.loads(json.dumps(payload)))


class ContinuousView(unittest.TestCase):
    def test_old_payloads_and_new_payload_without_daytime(self):
        for extra, length in (({}, 7), (dict(continuous=None), 7), (dict(daytime=DAYTIME), 8)):
            self.assertEqual(len(growth.project("", dict(PLAN, **extra))), length)
            self.assertIsNone(view(**extra).continuous)
        for topic in growth.TITLES:
            current = view(continuous=dict(RUN, topic=topic, basis="recheck", prompt="untrusted"))
            self.assertIsNone(current.daytime)
            self.assertEqual(current.topic, "evidence")
            self.assertIn(topic, current.topics)
            self.assertEqual(current.continuous.cycle, 4)
            self.assertEqual(current.continuous.rounds, (5, 2))
            self.assertEqual(current.continuous.scores, RUN["scores"])
            self.assertNotIn("untrusted", str(current))
            self.assertIn("7/10", current.continuous.progress)
            self.assertIn("8/12 to 10/12", " ".join(current.describe(topic)))

    def test_reject_invalid_cycle_and_mismatched_scores(self):
        for field, value in (
            ("cycle", True),
            ("cycle", 0),
            ("cycle", 2147483648),
            ("day", (date.today() + timedelta(days=1)).isoformat()),
            ("topic", "invented"),
            ("basis", "raw text"),
            ("rounds", (5, True)),
            ("rounds", (5, 6)),
            ("rounds", (4, 1)),
            ("scores", ()),
            ("scores", (("bolt", 3, 5, True),)),
            ("scores", (("qwen", 11, 11, True),)),
            ("scores", (("qwen", 5, 13, False),)),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                view(continuous=dict(RUN, **{field: value}))
        self.assertEqual(view(continuous=dict(RUN, cycle=2147483647)).continuous.cycle, 2147483647)
        for extra in ([None], [None, None], [None, [], []]):
            with self.assertRaises(ValueError):
                growth.decode([*growth.project("", PLAN), *extra])

    def test_only_live_matched_calls_connect_ongoing_practice(self):
        scene = life.Snapshot(outlook=view(daytime=DAYTIME, continuous=RUN))
        registry = life.capview.index(tuple(life.capview.local_nodes(Node)))
        for keys in ((), PAIR[:1], PAIR[1:], ("local.continuous", "lesson.study.evidence")):
            self.assertFalse(life.lessons.active(scene.outlook, keys))
            self.assertFalse(life.capview.active(registry, keys, [], scene))
        row = dict(lane="model", phase="preparing", engine="bolt", live=True)
        (call,) = life.capview.active(registry, PAIR, [row], scene)
        self.assertEqual(call.a, life.work.lanes.KEYS["model"])
        self.assertEqual(call.b, "cap-@local.continuous")
        (edge,) = life.lessons.active(scene.outlook, PAIR)
        self.assertEqual((edge.a, edge.b), (call.b, "francis-lesson-numbers"))
        self.assertIn("7/10", edge.detail)
        completed = view(continuous=dict(RUN, rounds=(5, 5), scores=(*RUN["scores"], ("bolt", 8, 8, False))))
        for current in (life.Snapshot(), life.Snapshot(outlook=completed)):
            self.assertFalse(life.lessons.active(current.outlook, PAIR))
            self.assertFalse(life.capview.active(registry, PAIR, [], current))

    def test_quiet_map_keeps_tonight_and_inspector_keeps_daytime(self):
        current = view(continuous=RUN, daytime=DAYTIME)
        for height in (122, 188):
            ui = Mock()
            self.assertTrue(life.lessons.idle(Mock(), ui, (0, 0, 312, height), life.Snapshot(outlook=current)))
            labels = " ".join(call.args[3] for call in ui.label.call_args_list)
            self.assertIn("7/10", labels)
            self.assertIn("Calculations and units", labels)
            self.assertIn("Tonight · Checking evidence", labels)
            self.assertNotIn("LIVE", labels)
        with (
            patch.object(life.growth, "read", return_value=current),
            patch.object(life.state, "view", return_value=dict(phase="waiting", entries=[])),
        ):
            journal = life._journal(life.Snapshot())
        self.assertIn("Daytime · 5/10", str(journal.items))
        self.assertIn("Cycle 4 · 7/10", str(journal.items))
        self.assertIn("Chosen for tonight", str(journal.items))
        overlap = view(continuous=dict(RUN, topic="capability"), daytime=DAYTIME)
        self.assertEqual(overlap.topics.count("capability"), 1)
        detail = str(life.lessons.lines(overlap, "capability"))
        self.assertIn("Cycle 4", detail)
        self.assertIn("Daytime", detail)

    def test_hot_reload_refreshes_marker_reader_before_projector_and_preserves_focus(self):
        calls = SimpleNamespace(LOCAL={})
        capview = SimpleNamespace(calls=calls)
        host = SimpleNamespace(growth=SimpleNamespace(), capview=capview, lessons=object(), focus=object())
        with patch("importlib.reload") as refresh:
            exec(attach.CONTINUOUS_RELOAD, dict(life_map=host))
            self.assertEqual(
                [call.args[0] for call in refresh.call_args_list], [calls, capview, host.growth, host.lessons, host]
            )
            refresh.reset_mock()
            exec(attach.CONTINUOUS_RELOAD, dict(life_map=life))
            refresh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
