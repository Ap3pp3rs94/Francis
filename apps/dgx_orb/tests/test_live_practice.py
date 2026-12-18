"""Run the actual practice loop against a disposable model and activity directory."""

from collections import namedtuple
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_life_view as life  # noqa: E402
import francis_practice_worker as worker  # noqa: E402

Node = namedtuple("Node", "key parent title detail kind epoch source", defaults=(0, None))
RUN = dict(day="2026-03-20", cycle=1, topic="correction", prior={"qwen": ""}, scores={"qwen": {}})
PAIR = ("local.continuous", "lesson.study.correction")
MARK = "lesson.run.continuous.correction.qwen.base."


class LivePractice(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(worker.activity, "ROOT", root / "signals"))
        self.enterContext(patch.object(worker.nightly, "continuous", return_value=RUN))
        self.enterContext(patch.object(worker, "_current", return_value=True))
        self.enterContext(patch.object(worker.signal, "signal"))
        self.enterContext(patch.object(life, "_read", return_value=life.Snapshot()))
        self.feed = life.Feed()
        self.feed.observe([Node("francis", None, "Francis", "", "core"), *life.capview.local_nodes(Node)], [])

    def sample(self):
        self.feed._refresh()
        paths, _, current = self.feed._paths(time.monotonic())
        return paths[0], current.step

    def test_loader_and_every_generation_are_visible_only_inside_the_call(self):
        seen = []

        def load():
            edges, step = self.sample()
            self.assertEqual(step.phase, "loading")
            self.assertIn("Preparing Qwen", edges[0].detail)
            self.assertNotIn("local.inference", str(edges))

        def generate(*args, **kwargs):
            edges, step = self.sample()
            seen.append(step.phase)
            self.assertEqual(step.caption[2], f"Case {len(seen)}/6")
            self.assertEqual(edges[0].detail, step.detail)
            self.assertIn(step.detail, str(self.feed._life_content("francis-lesson-correction")))
            self.assertIn(step.detail, str(self.feed._details("model")))
            self.assertNotIn("missed", step.detail)
            return dict(
                choices=[
                    dict(finish_reason="stop", message=dict(role="assistant", content='{"updated":"?","retained":"?"}'))
                ]
            )

        with (
            patch.object(worker.pm, "_RUN", worker.activity.ROOT.parent),
            patch.object(worker.pm, "_reserve") as reserve,
            patch.object(worker.pm, "_available", return_value=100000),
            patch.object(worker.pm, "_model_path"),
            patch.object(worker.pm, "_spawn"),
            patch.object(worker.pm, "_stop"),
            patch.object(worker.pm.PrivateModel, "_ready", side_effect=load) as ready,
            patch.object(worker.pm.PrivateModel, "generate", side_effect=generate) as infer,
            redirect_stdout(StringIO()),
        ):
            reserve.side_effect = worker.pm.PrivateUnavailable("Another local Reply model is in use.")
            with patch.object(worker, "_mark") as mark:
                self.assertEqual(worker._batch("qwen", "base", ongoing=True), worker._DEFERRED)
                mark.assert_not_called()
            reserve.side_effect = None
            worker._batch("qwen", "base", ongoing=True)
            ready.assert_called_once()
            self.assertEqual(seen, [f"case{i}" for i in range(1, 7)])
            self.assertEqual(self.sample(), ((), None))
            infer.side_effect = InterruptedError
            with self.assertRaises(InterruptedError):
                worker._batch("qwen", "base", ongoing=True)
        self.assertEqual(self.sample(), ((), None))
        self.assertEqual(worker.capabilities.read(), ())

    def test_waiting_is_not_inference_and_yields_immediately(self):
        def guard(seconds):
            edges, step = self.sample()
            self.assertFalse(edges)
            self.assertEqual(step.caption[0], "WAIT")

        with (
            patch.object(worker, "_enabled", return_value=True),
            patch.object(worker, "_allowed", return_value=True),
            patch.object(worker, "_idle", return_value=True),
            patch.object(worker.nightly, "begin_continuous", return_value=RUN),
            patch.object(worker, "due", return_value=("qwen", "base")),
            patch.object(worker, "_chat_stamp", side_effect=[1, 1, 2]),
            patch.object(worker.watcher, "QUIET", 2),
            patch.object(worker.time, "sleep", side_effect=guard) as sleep,
            patch.object(worker, "_supervise") as launch,
        ):
            self.assertFalse(worker.tick(ongoing=True))
        sleep.assert_called_once()
        launch.assert_not_called()
        self.assertEqual(self.sample(), ((), None))

    def test_stale_ambiguous_or_unmatched_samples_never_label_an_exercise(self):
        for keys in (
            (MARK + "case1",),
            (*PAIR, MARK + "case0"),
            (*PAIR, MARK + "case7"),
            (*PAIR, MARK + "case2", MARK + "case3"),
            (*PAIR, MARK + "private"),
            ("lesson.study.reference", PAIR[0], MARK + "case4"),
        ):
            self.assertIsNone(life.lessons.live_step(keys))
        with patch.object(worker.capabilities, "read", return_value=(*PAIR, MARK + "case4")):
            edges, step = self.sample()
        self.assertTrue(edges)
        self.assertEqual(step.phase, "case4")
        with patch.object(time, "monotonic", return_value=time.monotonic() + 1.1):
            paths, _, current = self.feed._paths(time.monotonic())
            self.assertFalse(paths[0])
            self.assertIsNone(current.step)

    def test_small_panel_keeps_live_step_ahead_of_new_history(self):
        ui = Mock()
        active = life.overview.Edge("a", "b", "Keeping corrections", "Qwen · Baseline · Case 2/6", "practice")
        receipt = life.overview.Edge("b", "c", "Past example", "Saved")
        life.overview.panel(Mock(), ui, (30, 400, 312, 122), ((active,), (receipt,), False), False, None)
        labels = [call.args[3] for call in ui.label.call_args_list]
        self.assertIn(active.detail, labels)
        self.assertNotIn(receipt.title, labels)


if __name__ == "__main__":
    unittest.main()
