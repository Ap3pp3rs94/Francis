"""A recorded system reading stays distinct from a currently executing review."""

from collections import namedtuple
from datetime import date
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_growth as growth  # noqa: E402
import francis_life_view as life  # noqa: E402


STAMP = 1700000000
SAMPLE = [STAMP, 8, 4096, 0, "memory"]
DAY = date.today().isoformat()
DAYTIME = dict(day=DAY, rounds=(1, 0), scores=(), posted=False)
CYCLE = dict(day=DAY, cycle=3, topic="numbers", basis="rotation", rounds=(2, 0), scores=())
Node = namedtuple("Node", "key parent title detail kind epoch source", defaults=(0, None))


def view(**fields):
    return growth.decode(json.loads(json.dumps(growth.project("", fields))))


class SystemView(unittest.TestCase):
    def test_system_review_coexists_with_all_old_practice_layouts(self):
        for daytime in (None, DAYTIME):
            for continuous in (None, CYCLE):
                data = dict(daytime=daytime, continuous=continuous, topic="evidence", basis="requested")
                old = view(**data)
                self.assertIsNone(old.system)
                current = view(**data, system=SAMPLE)
                self.assertEqual(current.system, growth.SystemReview(*SAMPLE))
                self.assertEqual(current.continuous, old.continuous)
                self.assertEqual(current.daytime, old.daytime)
                self.assertEqual(current.topics, old.topics)
        self.assertFalse(view(system=SAMPLE).topics)

    def test_only_fixed_ids_and_bounded_measurements_are_accepted(self):
        for signal in ("", "memory", "disk", "load", "latency", "frames", "refresh", "practice", "stalled", "preload"):
            sample = view(system=[STAMP, 360, None, None, signal]).system
            self.assertEqual(sample.signal, signal)
            self.assertTrue(list(sample.describe()))
        for index, bad in (
            (0, True),
            (0, -1),
            (0, int(time.time()) + 60),
            (0, "yesterday"),
            (1, 0),
            (1, 361),
            (1, False),
            (1, 1.0),
            (2, -1),
            (2, True),
            (3, 2**63),
            (3, "123"),
            (4, []),
            (4, "arbitrary note"),
        ):
            row = SAMPLE.copy()
            row[index] = bad
            with self.subTest(index=index, value=bad), self.assertRaises(ValueError):
                view(system=row)
        for bad in ([], SAMPLE[:-1], [*SAMPLE, "raw text"], {}, 42):
            with self.assertRaises(ValueError):
                view(system=bad)

    def test_journal_preserves_sample_time_exact_readings_and_missing_values(self):
        def journal(row):
            with (
                patch.object(life.state, "view", return_value=dict(phase="waiting", entries=[])),
                patch.object(life.growth, "read", return_value=view(system=row)),
            ):
                snapshot = life._journal(life.Snapshot())
            self.assertFalse(snapshot.active)
            return " ".join(line.text for line in snapshot.items)

        record = journal(SAMPLE)
        self.assertIn("SYSTEM REVIEW", record)
        self.assertIn(time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(STAMP)), record)
        self.assertIn("8 samples", record)
        self.assertIn("4,096 MiB", record)
        self.assertIn("Free disk space · 0 MiB", record)
        self.assertIn("Review available memory", record)
        self.assertIn("GPU before practice · 92% · 63 °C", journal([STAMP, 5, None, None, "gpu", 92, 63]))
        for usage, temp in ((True, 60), (101, 55), (55, "text"), (99, -1)):
            with self.assertRaises(ValueError):
                view(system=[*SAMPLE, usage, temp])
        baseline = journal([STAMP, 1, None, None, ""])
        self.assertIn("Baseline recorded", baseline)
        self.assertIn("unavailable", baseline)
        self.assertNotIn("MiB", baseline)
        self.assertIn("rounds ran slowly", journal([STAMP, 8, None, None, "practice"]))
        self.assertIn("preload strategy could help", journal([STAMP, 8, None, None, "preload"]))

    def test_only_the_open_call_lights_the_system_capability_without_borrowing_reply(self):
        key = "local.system_review"
        self.assertTrue(life.capview.calls._valid(key))
        registry = life.capview.index(tuple(life.capview.local_nodes(Node)))
        reply = dict(lane="reply", phase="thinking", engine="bolt", live=True)
        current = life.Snapshot(outlook=view(system=SAMPLE))
        for snapshot in (current, None):
            self.assertFalse(life.capview.active(registry, (), [reply], snapshot))
            (edge,) = life.capview.active(registry, (key,), [reply], snapshot)
            self.assertEqual((edge.a, edge.b), (registry[key].parent, "cap-@" + key))
            self.assertNotIn("Bolt", edge.detail)

    def test_removing_the_record_invalidates_the_publisher_snapshot(self):
        with TemporaryDirectory() as folder:
            home = Path(folder)
            with (
                patch.object(growth.state, "ROOT", home),
                patch.object(growth.state.sources, "CHAT", home / "chat"),
                patch.object(growth.state.sources, "REVIEWS", home / "reviews"),
            ):
                record = home / "system-review.json"
                record.write_text("[]")
                before = growth._revision()
                record.unlink()
                self.assertNotEqual(before, growth._revision())


if __name__ == "__main__":
    unittest.main()
