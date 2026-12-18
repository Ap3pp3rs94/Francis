"""Review intervals and journal labels under synthetic epoch timestamps."""

from datetime import UTC, datetime
import math
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_life_clock as clock

START = datetime(2026, 12, 18, 4, 45, tzinfo=UTC).timestamp()


class ReviewClock(unittest.TestCase):
    def test_twenty_eight_slots_per_real_day_without_boundary_drift(self):
        for start in (0, START, START + 0.123):
            for index in (*range(1, 29), 28 * 365):
                boundary = start + index * 86400 / 28
                self.assertEqual(clock.slot(start, math.nextafter(boundary, -math.inf)), index - 1)
                self.assertEqual(clock.slot(start, boundary), index)
                view = clock.describe(start, boundary)
                self.assertEqual(view["sim_day"], 1 + index // 4)
                self.assertEqual(view["sim_time"], ("12:00 am", "6:00 am", "12:00 pm", "6:00 pm")[index % 4])

    def test_continuous_between_opportunities_and_clamped_at_origin(self):
        for elapsed, label in (
            (-600, "12:00 am"),
            (0, "12:00 am"),
            (8.5, "12:00 am"),
            (60 / 7, "12:01 am"),
            (900, "1:45 am"),
        ):
            self.assertEqual(clock.slot(START, START + elapsed), 0)
            self.assertEqual(clock.describe(START, START + elapsed)["sim_time"], label)

    def test_pause_across_days_and_resume_at_same_partial_interval(self):
        paused = START + 86400 + 900
        now = paused + 2 * 86400 + 120
        view = clock.describe(START, now, paused)
        self.assertEqual((view["sim_day"], view["sim_time"], view["next_local"]), (8, "1:45 am", ""))
        self.assertEqual(view["local_time"], clock.describe(START, now)["local_time"])
        shifted = START + (now - paused)
        resumed = clock.describe(shifted, now)
        self.assertEqual((resumed["sim_day"], resumed["sim_time"]), (8, "1:45 am"))
        self.assertTrue(resumed["next_local"])
        self.assertEqual(clock.slot(shifted, now), 28)
        self.assertEqual(clock.slot(shifted, now + 86400 / 28 - 900), 29)


@unittest.skipUnless(hasattr(time, "tzset"), "Requires a configurable system time zone")
class LocalLabels(unittest.TestCase):
    def setUp(self):
        self.addCleanup(time.tzset)
        self.enterContext(patch.dict(os.environ, {"TZ": "CST6CDT,M3.2.0,M11.1.0"}))
        time.tzset()

    def test_real_journal_date_and_next_opportunity_are_local(self):
        self.assertEqual(clock.stamp(START), "Dec 17 · 10:45 pm CST")
        self.assertEqual(
            clock.describe(START, START),
            dict(local_time="Thu · 10:45 pm CST", sim_day=1, sim_time="12:00 am", next_local="Thu · 11:36 pm CST"),
        )
        self.assertEqual(clock.describe(START, START + 900)["next_local"], "Thu · 11:36 pm CST")
        self.assertEqual(clock.describe(START, START + 86400 / 28)["next_local"], "Fri · 12:27 am CST")

    def test_dst_changes_only_local_labels(self):
        for month, day, hour, before, after in (
            (3, 8, 7, "Sun · 1:50 am CST", "Sun · 3:41 am CDT"),
            (11, 1, 6, "Sun · 1:50 am CDT", "Sun · 1:41 am CST"),
        ):
            start = datetime(2026, month, day, hour, 50, tzinfo=UTC).timestamp()
            view = clock.describe(start, start)
            self.assertEqual((view["local_time"], view["next_local"]), (before, after))
            self.assertEqual(clock.describe(start, start + 86400 / 28)["sim_time"], "6:00 am")
            self.assertEqual(clock.slot(start, start + 86400), 28)


if __name__ == "__main__":
    unittest.main()
