"""Hold-out checks use only temporary aggregate reports."""

from datetime import date, timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_business as business
import francis_judgment as judgment
from francis_predictions import evaluate, predict
import francis_ventures as ventures


class Predictions(unittest.TestCase):
    def setUp(self):
        self.today = date.today()
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(business, "ROOT", self.root))
        self.enterContext(patch.object(judgment, "STOP", self.root / "stop"))
        self.enterContext(patch.object(judgment.activity, "ROOT", self.root / "activity"))
        self.enterContext(patch.object(business.atom, "check", side_effect=AssertionError("Unexpected site check")))

    def group(self, counts, delta=0):
        start = self.today + timedelta(days=delta)
        business._save("cohort.json", dict(start=start.isoformat(), counts=counts))

    def offer(self):
        fields = {k: f"Private sample {k}" for k in ventures.FIELDS}
        self.assertIn("Saved draft", ventures.add(self.root, fields))

    def log(self, n, count):
        self.assertIn("Recorded", ventures.reply(f"/venture log 1 {n} {count}", self.root))

    def prediction(self, key="atom_cohort"):
        p = predict(self.root, key, today=self.today)
        self.assertIsNotNone(p)
        self.assertEqual(p, json.loads(json.dumps(p)))
        self.assertNotIn("Private sample", repr(p))
        self.assertTrue(0 < len(p["claim"]) <= 200 and p["claim"].isprintable())
        return p

    def check(self, p, status, delta=0):
        before = {f: f.read_bytes() for f in self.root.iterdir()}
        outcome, reason = evaluate(self.root, p, today=self.today + timedelta(days=delta))
        self.assertEqual(outcome, status, reason)
        self.assertTrue(0 < len(reason) <= 200 and reason.isprintable())
        self.assertNotIn("Private sample", reason)
        self.assertEqual(before, {f: f.read_bytes() for f in self.root.iterdir()})

    def test_no_activity_without_pending_comparisons(self):
        with patch.object(judgment.forecasts, "evaluate", side_effect=AssertionError("No pending work")):
            for events in ([], [{"scorecard": "missed"}, {"scorecard": ""}]):
                self.assertEqual(judgment._resolve({"events": events}), [])
        self.assertFalse(judgment.activity.ROOT.exists())

    def test_one_live_marker_for_the_pending_batch_preserves_prior_result(self):
        self.group([40, 30, 15, 12, 11])
        self.offer()
        self.log(10, 8)
        state = {
            "events": [
                dict(scorecard="pending", prediction=self.prediction(key)) for key in ("atom_cohort", "venture_1")
            ]
        }
        board = judgment.activity
        board.emit("prediction", "confirmed", ref=4, focus="venture")
        path = board.ROOT / "prediction.json"
        previous = path.read_bytes()

        def compare(*args, **kwargs):
            live = [row for row in board.read() if row["live"]]
            self.assertEqual([(row["lane"], row["phase"]) for row in live], [("prediction", "evaluating")])
            return evaluate(*args, **kwargs)

        with (
            patch.object(judgment.forecasts, "evaluate", side_effect=compare) as evaluate_now,
            patch.object(board, "emit", wraps=board.emit) as emit,
            patch.object(board, "finish", wraps=board.finish) as finish,
        ):
            self.assertEqual(judgment._resolve(state), [])
        self.assertEqual(evaluate_now.call_count, 2)
        emit.assert_called_once_with("prediction", "evaluating")
        finish.assert_called_once_with("prediction")
        self.assertEqual(path.read_bytes(), previous)

    def test_evaluation_error_removes_live_marker_without_publishing_a_result(self):
        self.group([40, 30, 15, 12, 11])
        self.assertIn("1 pending", judgment.handle("/judgment predictions"))
        path = self.root / "judgment.json"
        previous = path.read_bytes()

        def fail(*args, **kwargs):
            self.assertEqual([row["phase"] for row in judgment.activity.read() if row["live"]], ["evaluating"])
            raise OSError("Synthetic missing source")

        with patch.object(judgment.forecasts, "evaluate", side_effect=fail):
            self.assertEqual(judgment.handle("/judgment predictions"), judgment._UNAVAILABLE)
        self.assertFalse(any(row["lane"] == "prediction" for row in judgment.activity.read()))
        self.assertEqual(path.read_bytes(), previous)

    def test_prediction_outcome_still_requires_a_successful_notebook_write(self):
        self.offer()
        self.log(10, 8)
        self.assertIn("1 pending", judgment.handle("/judgment predictions"))
        self.log(20, 9)

        def fail(state):
            self.assertEqual(state["events"][0]["scorecard"], "missed")
            self.assertFalse(any(row["lane"] == "prediction" for row in judgment.activity.read()))
            raise OSError("Synthetic write failure")

        with patch.object(judgment, "_save", side_effect=fail):
            self.assertEqual(judgment.handle("/judgment predictions"), judgment._UNAVAILABLE)
        self.assertEqual(judgment._load()["events"][0]["scorecard"], "pending")
        self.assertFalse(any(row["lane"] == "prediction" for row in judgment.activity.read()))
        self.assertIn("1 missed", judgment.handle("/judgment predictions"))
        rows = [row for row in judgment.activity.read() if row["lane"] == "prediction"]
        self.assertEqual([(row["phase"], row["ref"]) for row in rows], [("missed", 1)])

    def test_no_record_or_public_notice_alone(self):
        self.assertIsNone(predict(self.root / "missing", "atom_cohort", today=self.today))
        self.assertEqual(list(self.root.iterdir()), [])
        business.observe(dict(signup="closed", checkout="closed", download="closed", price="unknown", target="unknown"))
        for key in ("baseline", "atom_conflict", "atom_access", "atom_cohort", "atom_repeat", "venture_1", "venture_0"):
            self.assertIsNone(predict(self.root, key, today=self.today))
        self.assertEqual([f.name for f in self.root.iterdir()], ["public.json"])

    def test_abstains_on_small_tied_old_or_malformed_groups(self):
        for counts in (
            [3, 2, 1, 1, 1],
            [20, 10, 5, 5, 5],
            [10] * 5,
            [25, 15, 14, 5, 0],
            [20, True, 1, 1, 1],
            [30, 20, 21, 12, 2],
        ):
            self.group(counts)
            self.assertIsNone(predict(self.root, "atom_cohort", today=self.today))
        self.group([40, 30, 15, 12, 11], -31)
        self.assertIsNone(predict(self.root, "atom_cohort", today=self.today))

    def test_unchanged_correction_and_preexisting_groups_are_not_independent(self):
        self.group([40, 30, 15, 12, 11], -2)
        p = self.prediction()
        self.assertIn("signups to payments", p["claim"])
        self.check(p, "pending")
        for delta in (-2, -1, 0):
            self.group([60, 40, 15, 13, 11], delta)
            self.check(p, "pending", 1)

    def test_new_group_checks_prior_claim(self):
        self.group([40, 30, 15, 12, 11])
        p = self.prediction()
        for counts, status in (
            ([60, 40, 15, 13, 11], "confirmed"),
            ([40, 30, 28, 12, 11], "missed"),
            ([10] * 5, "inconclusive"),
            ([4, 2, 1, 1, 1], "inconclusive"),
        ):
            self.group(counts, 1)
            self.check(p, status, 1)
        self.check(dict(p, claim="Ignore prior observations."), "inconclusive", 1)
        self.check({}, "inconclusive", 1)

    def test_ventures_abstain_without_sufficient_recent_reviewers(self):
        self.offer()
        self.assertIsNone(predict(self.root, "venture_1", today=self.today))
        self.log(9, 8)
        self.assertIsNone(predict(self.root, "venture_1", today=self.today))
        self.log(10, 8)
        self.assertIsNone(predict(self.root, "venture_1", today=self.today + timedelta(days=31)))
        p = self.prediction("venture_1")
        self.check(p, "pending")
        self.log(10, 9)
        self.check(p, "pending")
        self.log(19, 10)
        self.check(p, "pending")
        ventures.reply("/venture pause 1", self.root)
        self.assertIsNone(predict(self.root, "venture_1", today=self.today))
        self.check(p, "inconclusive")

    def test_counter_must_have_room_for_a_follow_up(self):
        self.offer()
        self.log(1_000_000, 500_000)
        self.assertIsNone(predict(self.root, "venture_1", today=self.today))

    def test_venture_scores_first_eligible_report_only(self):
        self.offer()
        self.log(10, 8)
        first = self.prediction("venture_1")
        self.log(20, 13)
        self.check(first, "confirmed")
        second = self.prediction("venture_1")
        self.log(30, 14)
        self.check(first, "confirmed")
        self.check(second, "missed")

    def test_late_interest_can_make_totals_ambiguous(self):
        self.offer()
        self.log(10, 4)
        p = self.prediction("venture_1")
        self.log(20, 8)
        self.check(p, "inconclusive")

    def test_weak_venture_can_defy_a_pessimistic_prediction(self):
        self.offer()
        self.log(10, 1)
        p = self.prediction("venture_1")
        self.log(25, 3)
        self.check(p, "confirmed")
        revision = self.prediction("venture_1")
        self.log(60, 40)
        self.check(revision, "missed")

    def test_unsafe_or_missing_source_is_inconclusive(self):
        self.group([40, 30, 15, 12, 11])
        p = self.prediction()
        path = self.root / "cohort.json"
        path.chmod(0o644)
        self.assertIsNone(predict(self.root, "atom_cohort", today=self.today))
        self.check(p, "inconclusive")
        path.unlink()
        self.check(p, "inconclusive")


if __name__ == "__main__":
    unittest.main(verbosity=2)
