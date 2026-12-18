"""Simulate a leased or interrupted practice slot without loading a model."""

from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_practice_worker as w


class Preemption(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.inbox = w.OrbMessages(root / "runtime")
        self.enterContext(patch.object(w.state.sources, "CHAT", self.inbox.file))
        self.data = dict(topic="numbers", cycle=1, scores={"qwen": {}, "bolt": {}})
        self.task = ("qwen", "base")
        self.enterContext(patch.object(w.nightly, "continuous", return_value=self.data))
        self.enterContext(patch.object(w.signal, "signal"))
        self.current = self.enterContext(patch.object(w, "_current", return_value=True))
        self.model = self.enterContext(patch.object(w.pm, "PrivateModel"))
        self.emit = self.enterContext(patch.object(w.activity, "emit"))
        self.finish = self.enterContext(patch.object(w.activity, "finish"))
        self.active = self.enterContext(patch.object(w.capabilities, "running"))
        self.test = self.enterContext(patch.object(w, "_test", side_effect=AssertionError("unexpected inference")))

    def test_warm_reply_has_priority_without_a_phantom_activity_signal(self):
        self.model.return_value.__enter__.side_effect = w.pm.PrivateUnavailable("Another local Reply model is in use.")
        self.assertEqual(w._batch(*self.task, ongoing=True), w._DEFERRED)
        self.emit.assert_not_called()
        self.finish.assert_not_called()
        self.active.assert_not_called()
        self.test.assert_not_called()
        self.model.return_value.__enter__.side_effect = w.pm.PrivateUnavailable("Invalid model")
        with self.assertRaises(w.pm.PrivateUnavailable):
            w._batch(*self.task, ongoing=True)

    def test_foreground_during_load_releases_model_before_any_exercise(self):
        self.current.side_effect = [True, False]
        self.assertEqual(w._batch(*self.task, ongoing=True), w._DEFERRED)
        self.model.return_value.__exit__.assert_called_once()
        self.active.assert_not_called()
        self.emit.assert_not_called()
        self.test.assert_not_called()

    def test_boundary_during_quiet_wait_preserves_admission(self):
        scores = {k: {} for k in w.lesson.ENGINES}
        run = dict(day="2026-04-01", cycle=1, scores=scores, posted=False)
        before = datetime(2026, 4, 1, 10, 29, 57)
        after = datetime(2026, 4, 1, 10, 30, 5)
        with patch.object(w.pm, "_available", return_value=96000):
            self.assertEqual(w.due(run, before), w.due(run, after))
            self.assertNotEqual(w.due(run, before), w.due(dict(run, cycle=2), before))
            scores["qwen"]["base"] = "1" * 12
            self.assertEqual(w.due(run, after), ("bolt", "base"))

    def test_supervisor_distinguishes_deferral_from_a_failed_batch(self):
        child = Mock()
        with patch.object(w.subprocess, "Popen", return_value=nullcontext(child)):
            for code, expected in ((w._DEFERRED, w._DEFERRED), (1, None)):
                child.poll.return_value = child.returncode = code
                self.assertEqual(w._supervise(self.data, self.task), expected)
            child.stdout.read.assert_not_called()

    def test_settled_reply_between_polls_cancels_a_running_child(self):
        child = Mock()
        child.poll.return_value = None

        def quick_turn(_):
            item = self.inbox.post_human("Hello")
            self.inbox.settle(item["id"], reply="Hello.")

        with (
            patch.object(w.subprocess, "Popen", return_value=nullcontext(child)),
            patch.object(w.time, "sleep", side_effect=quick_turn),
        ):
            self.assertEqual(w._supervise(self.data, self.task), w._DEFERRED)
        child.terminate.assert_called_once()
        child.wait.assert_called_once()
        child.stdout.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
