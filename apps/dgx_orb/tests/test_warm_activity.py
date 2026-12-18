"""Only actual predictive starts report status. No live workers, files or sockets."""

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_activity as activity
import francis_models as models
import francis_warm as warm


class PredictiveActivity(unittest.TestCase):
    def setUp(self):
        self.pool = warm.Pool()
        self.free = self.enterContext(patch.object(warm.pm, "_available", return_value=96000))
        self.resident = self.enterContext(patch.object(models, "_resident_bolt", return_value=False))
        self.events = self.enterContext(patch.object(activity, "emit"))
        self.start = self.enterContext(patch.object(self.pool, "_start"))

    def test_only_speculative_start_reports_launch(self):
        timeline = Mock()
        timeline.attach_mock(self.events, "status")
        timeline.attach_mock(self.start, "launch")
        self.assertEqual(self.pool.acquire("qwen", speculate=True), "qwen")
        self.assertEqual(
            timeline.mock_calls,
            [
                call.status("warmup", "preparing", engine="qwen"),
                call.launch("qwen"),
                call.status("warmup", "complete", engine="qwen"),
            ],
        )
        self.events.reset_mock()
        self.assertEqual(self.pool.acquire("bolt"), "bolt")
        self.events.assert_not_called()

    def test_skips_reuse_resident_and_memory_refusal(self):
        self.resident.return_value = True
        self.assertEqual(self.pool.acquire("bolt", speculate=True), "managed")
        self.assertIsNone(self.pool.acquire("flash", speculate=True))
        self.free.return_value = warm.pm.MIN_MIB["qwen"] + 16383
        self.assertIsNone(self.pool.acquire("qwen", speculate=True))
        worker = Mock(expires=float("inf"))
        worker.proc.poll.return_value = None
        self.pool.workers["qwen"] = worker
        self.assertEqual(self.pool.acquire("qwen", speculate=True), "qwen")
        self.start.assert_not_called()
        self.events.assert_not_called()

    def test_start_error_is_reported_and_propagated_once(self):
        self.start.side_effect = OSError("test model absent")
        with self.assertRaises(OSError):
            self.pool.acquire("bolt", speculate=True)
        self.start.assert_called_once_with("bolt")
        self.assertEqual(
            self.events.call_args_list,
            [
                call("warmup", "preparing", engine="bolt"),
                call("warmup", "unavailable", engine="bolt"),
            ],
        )

    def test_map_error_cannot_block_or_repeat_start(self):
        self.events.side_effect = RuntimeError("test map unavailable")
        self.assertEqual(self.pool.acquire("bolt", speculate=True), "bolt")
        self.start.assert_called_once_with("bolt")


if __name__ == "__main__":
    unittest.main(verbosity=2)
