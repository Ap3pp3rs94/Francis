"""Repeated practice must preserve the daily exercises and keep check examples separate."""

from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_continuity as continuity
import francis_drills as drills
from francis_practice_cases import matches

_DAY = "2026-05-08"
_MAX = 2_147_483_647


class ContinuousDrills(unittest.TestCase):
    def test_cycle_is_keyword_only_and_bounded(self):
        with self.assertRaises(TypeError):
            drills.cases("numbers", _DAY, 1)
        for bad in (True, False, 0, -1, _MAX + 1, 1.0, "1", [], {}):
            with self.subTest(cycle=bad), self.assertRaises(ValueError):
                drills.cases("numbers", _DAY, cycle=bad)
        with self.assertRaises(ValueError):
            drills.cases("numbers", "20260508", cycle=1)
        with self.assertRaises(ValueError):
            drills.cases("other", _DAY, cycle=1)

    def test_subjects_do_not_reuse_daily_prompts_or_another_cycles_exercises(self):
        for topic in drills.TACTICS:
            daily = drills.cases(topic, _DAY)
            self.assertEqual(daily, drills.cases(topic, _DAY, cycle=None))
            questions = {r.question for r in daily}
            histories = {r.history for r in daily}
            for day in (_DAY, "2026-05-09"):
                for cycle in (*range(1, 33), _MAX):
                    bank = drills.cases(topic, day, cycle=cycle)
                    self.assertEqual(bank, drills.cases(topic, day, cycle=cycle))
                    self.assertEqual(len(bank), 12)
                    for case in bank:
                        self.assertNotIn(case.question, questions)
                        self.assertNotIn(case.history, histories)
                        questions.add(case.question)
                        histories.add(case.history)

            def answers(cycle):
                return [(row.updated, row.retained) for row in drills.cases(topic, _DAY, cycle=cycle)]

            # Inputs also vary. A new identifying suffix alone is insufficient.
            self.assertNotEqual(sorted(answers(1)), sorted(answers(2)))

    def test_checks_stay_separate_and_handoffs_preserve_whole_exchanges(self):
        for topic in drills.TACTICS:
            for cycle in (1, 2, _MAX):
                rows = drills.cases(topic, _DAY, cycle=cycle)
                practice = {x for row in rows[:6] for x in (row.updated, row.retained)}
                checks = {x for row in rows[6:] for x in (row.updated, row.retained)}
                self.assertTrue(practice.isdisjoint(checks))
                for i, case in enumerate(rows):
                    self.assertEqual(bool(case.example), i < 6)
                    self.assertTrue(case.history[0][0].startswith("Synthetic exercise."))
                    self.assertEqual(matches(case, dict(updated=case.updated, retained=case.retained)), (True, True))
                    self.assertEqual(matches(case, dict(updated=case.retained, retained=case.updated)), (False, False))
                    for old, new in (("bolt", "qwen"), ("qwen", "bolt")):
                        turns = [(f"/model {old}", "Selected."), *case.history, (f"/model {new}", "Selected.")]
                        self.assertEqual(continuity._select(reversed(turns), case.question), list(case.history))

    def test_suffix_adds_no_numbers_and_scores_match_actual_quantities(self):
        for cycle in (1, 7, 26, 100, _MAX):
            for i, case in enumerate(drills.cases("numbers", _DAY, cycle=cycle)):
                facts = " ".join(q for q, _ in case.history)
                n, m, k = map(int, re.findall(r"\d+", facts))
                self.assertEqual("trays" in facts, i < 6)
                expected = (n * m + (k if "Add" in facts else -k), n) if i < 6 else divmod(n, k)
                self.assertEqual((int(case.updated), int(case.retained)), expected)


if __name__ == "__main__":
    unittest.main()
