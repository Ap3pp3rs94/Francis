"""Exercise the local review loop with simulated readings, never live records."""

from contextlib import nullcontext
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_improvement as review
import francis_life as life
import francis_nightly as n

START = 1760000000


class Review(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(n.state, "ROOT", root / "journal"))
        self.enterContext(patch.object(n, "STOP", root / "STOP"))
        self.allowed = self.enterContext(patch.object(n, "_permitted", return_value=True))
        self.enterContext(patch.object(n.state, "watching", return_value=True))
        self.heartbeat = self.enterContext(
            patch.object(review.probes, "read_live_status", return_value={"status": "ready"})
        )
        self.probe = self.enterContext(patch.object(review.probes, "sample"))
        self.running = self.enterContext(
            patch.object(review.capabilities, "running", side_effect=lambda _: nullcontext())
        )
        self.routes = self.enterContext(patch.object(review.routes, "_read", return_value=[]))
        self.clock = self.enterContext(patch.object(review.time, "time", return_value=START))
        n.configure(True)
        self.assertIn("between chats", life.handle("/life learning always"))
        self.send = Mock(return_value=True)

    def collect(self, **metrics):
        self.clock.return_value += 120
        self.probe.return_value = metrics
        return review.review(self.send)

    def test_live_gate_private_projection_and_forget(self):
        self.heartbeat.return_value = None
        self.collect(free_mib=20000)
        self.probe.assert_not_called()
        self.heartbeat.return_value = {"status": "ready"}
        self.allowed.return_value = False
        self.collect(free_mib=20000)
        self.allowed.return_value = True
        self.collect()
        self.assertIsNone(review.snapshot())
        self.collect(free_mib=80000, disk_free_mib=120000)
        self.assertEqual(review.snapshot(), [self.clock(), 1, 80000, 120000, ""])
        self.running.assert_called_with("local.system_review")
        self.assertEqual((n.state.ROOT / review._NAME).stat().st_mode & 0o777, 0o600)
        self.assertEqual(life.handle("How is the DGX doing?"), life.handle("/life system"))
        self.assertIn("78.1 GiB", life.handle("What can you improve on your systems?"))
        self.assertTrue(life.private_turn("How's my Spark?"))
        self.assertFalse(life.is_command("How is the DGX doing this multiplication?"))
        self.clock.return_value += 360
        self.assertIn("older reading", review.summary())
        life.handle("/life learning nights")
        self.collect(free_mib=70000)
        self.assertEqual(len(review._read()["rows"]), 1)
        self.assertIn("paused", review.summary())
        self.assertTrue(n.forget())
        self.assertIsNone(review.snapshot())

    def test_sparse_or_duplicate_observations_never_create_pressure(self):
        self.collect(load_1m_x100=2500, cpu_count=20)
        review.review(self.send)
        self.clock.return_value -= 42
        review.review(self.send)
        self.assertEqual(len(review._read()["rows"]), 1)
        self.assertIsNone(review.snapshot())
        self.clock.return_value += 7200
        for _ in range(2):
            self.assertFalse(self.collect(load_1m_x100=2500, cpu_count=20))
        self.send.assert_not_called()
        self.assertTrue(self.collect(load_1m_x100=2500, cpu_count=20))
        self.assertEqual(review.snapshot()[-1], "load")
        self.assertFalse(self.collect(load_1m_x100=1999, cpu_count=20))
        self.assertEqual(review.snapshot()[-1], "")

    def test_foreground_can_pause_while_gpu_query_is_pending(self):
        def pause():
            self.assertTrue(n.set_continuous(False))
            return {"gpu_percent": 50}

        self.probe.side_effect = pause
        self.assertTrue(review.review(self.send))
        self.assertIsNone(review.snapshot())
        self.send.assert_not_called()

    def test_completion_relative_samples_each_accept_one_round(self):
        self.probe.return_value = {"free_mib": 80000}
        for _ in range(3):
            self.clock.return_value += 31
            self.assertFalse(review.review(self.send))
            review.round_time(12)
        self.assertEqual([row["practice_ms"] for _, row in review._read()["rows"]], [12000] * 3)

    def test_sustained_pressure_dedup_and_quiet_retry(self):
        self.send.return_value = False
        for i in range(3):
            self.assertEqual(self.collect(disk_total_mib=10000, disk_free_mib=400), i == 2)
        self.send.assert_called_once()
        self.send.return_value = True
        for _ in range(4):
            self.assertTrue(self.collect(disk_total_mib=10000, disk_free_mib=400))
        self.assertEqual(self.send.call_count, 2)
        self.assertIn("Storage", self.send.call_args.args[0])
        self.assertFalse(self.collect(disk_total_mib=10000, disk_free_mib=6500))
        for _ in range(3):
            self.assertFalse(self.collect(free_mib=61000))
        self.assertEqual(review.snapshot()[-1], "memory")

    def test_frame_counters_need_two_fresh_increases_without_reset(self):
        for errors, frames in [(90, 4000), (91, 4100), (0, 3), (2, 20)]:
            self.assertFalse(self.collect(failed_frame_count=errors, committed_frame_count=frames))
        self.assertTrue(self.collect(failed_frame_count=3, committed_frame_count=21))
        self.assertIn("3 failed frames", review.summary())
        for _ in range(3):
            self.collect(renderer_stale=1)
        self.assertEqual(review.snapshot()[-1], "refresh")
        self.assertFalse(self.collect(renderer_stale=0))

    def test_one_slow_reply_never_counts_three_times(self):
        for ms in [2500, 2000, 1500, 6000]:
            self.collect(reply_ms=ms, reply_age_ms=5000)
        for age in (125001, 245000):
            self.collect(reply_ms=6000, reply_age_ms=age)
        self.send.assert_not_called()
        self.collect(reply_ms=7000, reply_age_ms=23000)
        self.collect(reply_ms=5100, reply_age_ms=19000)
        self.assertIn("2.0 to 6.0", review.summary())
        self.assertEqual(review.snapshot()[-1], "latency")
        self.clock.return_value += 1000
        self.collect(renderer_stale=0)
        self.assertEqual(review.snapshot()[-1], "")

    def test_busy_gpu_yields_at_once_but_only_reports_repeated_pressure(self):
        for _ in range(2):
            self.assertTrue(self.collect(gpu_percent=90, gpu_temp_c=58, gpu_mw=42000))
        self.send.assert_not_called()
        self.assertTrue(self.collect(gpu_percent=97, gpu_temp_c=62, gpu_mw=44000))
        self.assertEqual(review.snapshot()[4:], ["gpu", 97, 62])
        self.assertIn("44.00 W", review.summary())
        self.send.assert_called_once()
        self.assertFalse(self.collect(gpu_percent=12))
        self.assertEqual(review.snapshot()[4:], ["", 12, None])

    def test_duration_only_after_completed_round(self):
        for _ in range(3):
            self.collect(renderer_stale=0)
            review.round_time(92.123)
        self.assertIn("92.1 seconds", review.summary())
        self.collect(renderer_stale=0)
        self.assertEqual(review.snapshot()[-1], "practice")
        self.clock.return_value += 180
        review.round_time(97.0)
        self.assertNotIn("practice_ms", review._read()["rows"][-1][1])

    def test_unscored_work_backs_off_and_recovers_without_inventing_a_score(self):
        for _ in range(3):
            self.assertFalse(self.collect(renderer_stale=0))
            review.round_time(None)
        self.assertTrue(self.collect(renderer_stale=0))
        self.assertIn("without a score", life.handle("Did you find anything to improve?"))
        self.assertIn("without a score", life.grounding("How could my Spark be faster?"))
        self.assertNotIn("without a score", life.grounding("Unrelated"))
        self.clock.return_value += 901
        self.assertFalse(self.collect(renderer_stale=0))
        self.assertEqual(review.snapshot()[-1], "")

    def test_preloading_comparison_uses_only_prior_verified_outcomes(self):
        rows = [review.routes._Sample("private", "qwen", "reasoning", "bolt", 250, "window", i) for i in range(10)]
        self.routes.return_value = rows
        verified = [(2 * i, row) for i, row in enumerate(rows)]
        with patch.object(review.routes, "_verified", return_value=verified) as verify:
            self.collect(renderer_stale=0)
            verify.assert_called_once_with(rows)
        self.assertIn("6 verified model transitions", review.summary())
        self.assertEqual(review.snapshot()[-1], "preload")
        self.assertNotIn("private", str(review._read()))
        with patch.object(review.routes, "_verified", return_value=verified[:3]):
            self.collect(renderer_stale=0)
        self.assertEqual(review.snapshot()[-1], "")
        self.assertNotIn("predicted", review.summary())

    def test_rolling_window_strict_schema_and_unreadable_data(self):
        with patch.object(review, "_WINDOW", 3):
            for k in range(6):
                self.collect(free_mib=70000 + k)
            self.assertEqual([v["free_mib"] for _, v in review._read()["rows"]], [70003, 70004, 70005])
        for invalid in [dict(reply_ms=88), dict(free_mib=True), dict(note="no chat content"), dict(renderer_stale=2)]:
            with self.assertRaises(ValueError):
                review._validate(dict(rows=[[START, invalid]], sent={}))
        (n.state.ROOT / review._NAME).write_text('{"untrusted":"value"}')
        self.assertIsNone(review.snapshot())
        self.assertIn("couldn’t verify", review.summary())


if __name__ == "__main__":
    unittest.main()
