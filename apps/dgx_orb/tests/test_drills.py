"""Synthetic practice and fresh checks share a skill, never a reply or result."""

from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_continuity as continuity
import francis_drills as drills
from francis_practice_cases import matches

DAY = "2026-05-08"


class Drills(unittest.TestCase):
    def test_dates_yield_reproducible_exercises_and_reject_unknown_lessons(self):
        self.assertEqual(
            set(drills.TACTICS), {"correction", "constraints", "numbers", "evidence", "reference", "capability"}
        )
        for topic, tactics in drills.TACTICS.items():
            self.assertEqual(set(tactics), {"scope", "source"})
            self.assertEqual(len(set(tactics.values())), 2)
            cases = drills.cases(topic, DAY)
            self.assertEqual(cases, drills.cases(topic, DAY))
            self.assertTrue(set(cases).isdisjoint(drills.cases(topic, "2026-05-09")))
        for topic, day in (("other", DAY), ("numbers", "2026-02-30"), ("reference", "20260509")):
            with self.assertRaises(ValueError):
                drills.cases(topic, day)

    def test_disjoint_exercises_fit_both_handoffs(self):
        for topic in drills.TACTICS:
            rows = drills.cases(topic, DAY)
            self.assertEqual(len({case.question for case in rows}), 12)
            self.assertEqual(len({case.history for case in rows}), 12)
            practice = {v for case in rows[:6] for v in (case.updated, case.retained)}
            for i, case in enumerate(rows):
                with self.subTest(topic=topic, index=i):
                    self.assertTrue(case.history[0][0].startswith("Synthetic exercise."))
                    self.assertEqual(bool(case.example), i < 6)
                    self.assertNotEqual(case.updated, case.retained)
                    self.assertEqual(matches(case, dict(updated=case.updated, retained=case.retained)), (True, True))
                    if i < 6:
                        self.assertIn(case.updated, case.example)
                        self.assertIn(case.retained, case.example)
                        self.assertNotIn(case.example, case.question)
                    else:
                        self.assertTrue(practice.isdisjoint([case.updated, case.retained]))
                    if topic != "numbers":
                        user_words = " ".join(q for q, _ in case.history)
                        self.assertIn(case.updated, user_words)
                        self.assertIn(case.retained, user_words)
                    for old, new in (("bolt", "qwen"), ("qwen", "bolt")):
                        turns = [
                            (f"/model {old}", "Model selected."),
                            *case.history,
                            (f"/model {new}", "Model selected."),
                        ]
                        self.assertEqual(continuity._select(reversed(turns), case.question), list(case.history))

    def test_numbers_are_calculated_from_user_quantities_only(self):
        for case in drills.cases("numbers", DAY):
            self.assertNotIn("exact values from the conversation", case.question)
            facts = " ".join(q for q, _ in case.history)
            n, m, k = map(int, re.findall(r"\d+", facts))
            expected = (n * m + (k if "Add" in facts else -k), n) if "trays" in facts else divmod(n, k)
            self.assertEqual((int(case.updated), int(case.retained)), expected)

    def test_constraint_answers_follow_exclusions_and_requested_order(self):
        for case in drills.cases("constraints", DAY):
            first, rule = (q for q, _ in case.history[:2])
            names = first.removesuffix(".").split()[-4:]
            remaining = [n.rstrip(",") for n in names]
            if "shortlist" in first:
                remaining = [v for v in remaining if v not in rule.split(".")[0].split()]
                if "reverse" in rule:
                    remaining.reverse()
            else:
                remaining.remove(rule.split()[1].rstrip("."))
                remaining.remove(rule.split()[3])
                if "rightmost" in case.question:
                    remaining.reverse()
            self.assertEqual([case.updated, case.retained], remaining)


if __name__ == "__main__":
    unittest.main()
