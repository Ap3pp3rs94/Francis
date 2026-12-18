"""Offline correction-recall checks using only the synthetic exchanges."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_continuity as continuity
from francis_practice_cases import CASES, Case, matches, score


class PracticeCases(unittest.TestCase):
    def test_every_prompt_carries_evidence_and_correction_through_reply_selection(self):
        self.assertIsInstance(CASES, tuple)
        self.assertEqual(len(CASES), 12)
        for i, case in enumerate(CASES):
            with self.subTest(case=i):
                self.assertIsInstance(case, Case)
                self.assertIsInstance(case.history, tuple)
                self.assertEqual(bool(case.example), i < 6)
                if case.example:
                    self.assertIn(case.updated, case.example)
                    self.assertIn(case.retained, case.example)
                    self.assertNotIn(case.example, case.question)
                self.assertTrue(2 <= len(case.history) <= 5)
                self.assertTrue(case.history[0][0].startswith("Synthetic exercise."))
                self.assertTrue(any(continuity._CORRECTION.search(q) for q, _ in case.history[1:]))
                self.assertEqual(continuity._select(reversed(case.history), case.question), list(case.history))
                self.assertIn("JSON", case.question)
                self.assertIn('"updated"', case.question)
                self.assertIn('"retained"', case.question)
                evidence = " ".join(q for q, _ in case.history).casefold()
                for value in (case.updated, case.retained):
                    self.assertRegex(value, r"^[A-Za-z0-9]+(?: [A-Za-z0-9]+)?$")
                    self.assertIn(value.casefold(), evidence)
                    self.assertNotIn(value.casefold(), case.question.casefold())

    def test_evaluation_examples_are_distinct(self):
        self.assertEqual(len({case.question for case in CASES}), 12)
        self.assertEqual(len({case.history for case in CASES}), 12)
        examples = {pair for case in CASES[:6] for pair in case.history}
        answers = {value.casefold() for case in CASES[:6] for value in (case.updated, case.retained)}
        for case in CASES[6:]:
            self.assertTrue(examples.isdisjoint(case.history))
            self.assertTrue(answers.isdisjoint({case.updated.casefold(), case.retained.casefold()}))

    def test_distinct_bits_partial_credit_and_normalization(self):
        for case in CASES:
            for updated, retained in ((True, True), (True, False), (False, True), (False, False)):
                answer = {
                    "retained": "  " + case.retained.swapcase().replace(" ", "  ") if retained else case.updated,
                    "updated": case.updated.upper() + "\t" if updated else case.retained,
                }
                self.assertEqual(matches(case, answer), (updated, retained))
                self.assertEqual(score(case, answer), updated + retained)
                self.assertIs(type(score(case, answer)), int)
        case = CASES[0]
        self.assertEqual(score(case, dict(updated=case.updated + ".", retained=case.retained + " maybe")), 0)

    def test_invalid_json_shapes_and_non_string_values_have_no_credit(self):
        case = CASES[5]
        for answer in (
            None,
            [],
            "{}",
            dict(updated=case.updated),
            dict(updated=case.updated, retained=case.retained, note="extra"),
            dict(updated=int(case.updated), retained=case.retained),
            dict(updated=case.updated, retained=[case.retained]),
        ):
            self.assertEqual(matches(case, answer), (False, False))
            self.assertEqual(score(case, answer), 0)


if __name__ == "__main__":
    unittest.main()
