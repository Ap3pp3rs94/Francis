"""Offline desktop idle scheduling. The fake model never starts an inference process."""

from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_idle as idle


class Scheduler(unittest.TestCase):
    def setUp(self):
        self.stop = self.enterContext(patch.object(idle, "STOP"))
        self.stop.exists.return_value = False

    def test_quiet_interval_cooldown_and_cancellation(self):
        scheduler = idle.Idle()
        factory = self.enterContext(patch.object(idle.threading, "Thread"))

        def tick(now, **kwargs):
            scheduler.poll(now=now, enabled=kwargs.get("enabled", True), busy=kwargs.get("busy", False))

        tick(0)
        tick(87, busy=True)
        tick(92)
        tick(181)
        factory.assert_not_called()
        tick(182)
        first = scheduler.cancel
        factory.return_value.start.assert_called_once()
        self.assertFalse(first.is_set())
        tick(183, enabled=False)
        self.assertTrue(first.is_set())
        tick(190)
        factory.return_value.is_alive.return_value = False
        tick(1981)
        factory.return_value.start.assert_called_once()
        tick(1982)
        self.assertEqual(factory.call_count, 2)
        self.assertFalse(scheduler.cancel.is_set())
        factory.return_value.is_alive.return_value = True
        tick(4000)
        self.assertEqual(factory.call_count, 2)
        scheduler.close()
        self.assertTrue(scheduler.cancel.is_set())
        factory.return_value.is_alive.return_value = False
        tick(8000)
        self.assertEqual(factory.call_count, 2)

    def test_disabled_before_launch_and_busy_during_generation(self):
        cancel = threading.Event()
        with patch.object(idle.subprocess, "Popen") as popen:
            self.stop.exists.return_value = True
            idle._watch(cancel)
            self.stop.exists.return_value = False
            cancel.set()
            idle._watch(cancel)
            popen.assert_not_called()
            cancel.clear()
            child = popen.return_value.__enter__.return_value
            child.poll.side_effect = cancel.set
            idle._watch(cancel)
            child.terminate.assert_called_once()
            child.wait.assert_called_once()
            child.kill.assert_not_called()
            args, kwargs = popen.call_args
            self.assertIn(idle.pm._LAUNCH, args[0])
            self.assertEqual(args[0][-1], "--idle")
            self.assertEqual(set(kwargs["env"]), {"HOME", "PATH", "LANG"})
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)

    def test_deadline_forces_reap_when_unresponsive(self):
        with patch.object(idle.subprocess, "Popen") as popen, patch.object(idle.time, "monotonic", side_effect=[0, 66]):
            child = popen.return_value.__enter__.return_value
            child.poll.return_value = None
            child.wait.side_effect = subprocess.TimeoutExpired("idle", 0.5)
            idle._watch(threading.Event())
            child.terminate.assert_called_once()
            child.kill.assert_called_once()


class Reflection(unittest.TestCase):
    def setUp(self):
        self.signals = self.enterContext(patch.object(idle.activity, "emit"))
        self.judgment = Mock()
        self.judgment.prepare_idle.return_value = [{"role": "user", "content": "A question"}]
        self.models = Mock()
        self.models.read.return_value = "auto"
        self.format = {"type": "json_object"}
        self.enterContext(
            patch.dict(
                sys.modules,
                {
                    "francis_models": self.models,
                    "francis_judgment": self.judgment,
                    "francis_reflection": Mock(FORMAT=self.format),
                },
            )
        )
        self.stop = self.enterContext(patch.object(idle, "STOP"))
        self.stop.exists.return_value = False
        self.memory = self.enterContext(patch.object(idle.pm, "_available", return_value=120000))
        self.private = self.enterContext(patch.object(idle.pm, "PrivateModel"))
        self.model = self.private.return_value.__enter__.return_value
        self.row = {"finish_reason": "stop", "message": {"role": "assistant", "content": "sample"}}
        self.model.generate.return_value = {"choices": [self.row]}

    def test_auto_and_manual_single_private_engine(self):
        for mode in ("auto", "bolt", "flash"):
            with self.subTest(mode=mode):
                self.models.read.return_value = mode
                self.private.reset_mock()
                self.judgment.finish_idle.reset_mock()
                idle._reflect()
                self.private.assert_called_once()
                self.assertEqual(self.private.call_args.args[0], "qwen" if mode == "auto" else mode)
                self.model.generate.assert_called_once()
                self.assertNotIn("tools", self.model.generate.call_args.kwargs)
                self.assertEqual(self.model.generate.call_args.kwargs["response_format"], self.format)
                self.private.return_value.__exit__.assert_called_once()
                self.judgment.finish_idle.assert_called_once_with(self.judgment.prepare_idle.return_value, "sample")
                self.models.remember.assert_not_called()

    def test_map_only_shows_completed_review_after_commit(self):
        for prose, last in (("Discarded", "discarded"), ("#7", "complete")):
            self.signals.reset_mock()
            self.judgment.finish_idle.return_value = prose
            idle._reflect()
            self.assertEqual(
                [c.args[1] for c in self.signals.call_args_list], ["preparing", "challenging", "comparing", last]
            )
            self.assertTrue(all(c.kwargs == {"engine": "qwen"} for c in self.signals.call_args_list))
        self.model.generate.side_effect = SystemExit
        with self.assertRaises(SystemExit):
            idle._reflect()
        self.assertEqual(self.signals.call_args.args, ("model", "cancelled"))

    def test_not_due_low_memory_or_busy_engine(self):
        self.judgment.prepare_idle.return_value = None
        idle._reflect()
        self.models.read.assert_not_called()
        self.judgment.prepare_idle.return_value = [{"role": "user", "content": "A question"}]
        self.memory.return_value = idle.pm.MIN_MIB["qwen"] + 16383
        idle._reflect()
        self.private.assert_not_called()
        self.memory.return_value += 1
        self.private.return_value.__enter__.side_effect = idle.pm.PrivateUnavailable("busy")
        with self.assertRaises(idle.pm.PrivateUnavailable):
            idle._reflect()
        self.private.assert_called_once()
        self.judgment.finish_idle.assert_not_called()

    def test_stop_override_incomplete_or_tool_call_discards_the_result(self):
        self.stop.exists.return_value = True
        idle._reflect()
        self.judgment.prepare_idle.assert_not_called()
        self.stop.exists.side_effect = [False, False, False, True]
        idle._reflect()
        self.stop.exists.side_effect = None
        self.stop.exists.return_value = False
        self.models.read.side_effect = ["auto", "auto", "bolt"]
        idle._reflect()
        self.models.read.side_effect = None
        self.row["finish_reason"] = "length"
        idle._reflect()
        self.row["finish_reason"] = "stop"
        self.row["message"]["tool_calls"] = [MagicMock()]
        idle._reflect()
        self.judgment.finish_idle.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
