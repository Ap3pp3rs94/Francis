"""Prove that observations produce goals, bounded procedures and reversible guidance."""

from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_growth as growth
import francis_life as life
import francis_nightly as n
import francis_practice_worker as w

FULL = "11" * 6
PART = "10" * 6
WORSE = "00" * 6
BETTER = dict(base=PART, scope=PART, source=FULL, check=PART, transfer=FULL)
PLAIN = dict(base=PART, scope=FULL, source=PART, check=PART, transfer=FULL)
SAME = dict.fromkeys(w.lesson.STEPS, FULL)


class Growth(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(n.state, "ROOT", home / "journal"))
        self.enterContext(patch.object(n, "_permitted", return_value=True))
        self.enterContext(patch.object(n, "_misses", return_value=0))
        self.enterContext(patch.object(n.signals, "relevant", return_value="numbers"))
        self.enterContext(patch.object(n, "_choose", return_value=("numbers", "mismatch", 1, False)))
        n.configure(True)
        n.set_continuous(True)
        self.run1 = n.begin_continuous(date.today())
        self.engine = "qwen"

    def save(self, run, qwen, bolt=None):
        run["scores"] = {"qwen": dict(qwen), "bolt": dict(bolt or {})}
        n.save_run(run)

    def outlook(self):
        return growth.decode(json.loads(json.dumps(growth.project("", n.progress()))))

    def test_goal_begins_only_with_saved_evidence_and_closes_on_comparison(self):
        self.assertFalse(self.outlook().goals)
        self.save(self.run1, dict(base=PART))
        (goal,) = self.outlook().goals
        self.assertEqual((goal.phase, goal.first, goal.second, goal.models), ("repair", 0, 6, 1))
        self.assertIn(goal.detail, life.handle("What are your learning goals?"))
        self.assertIn(goal.evidence, life.handle("/life goals"))
        self.assertIn(goal.evidence, n.continuous_summary())
        self.save(self.run1, SAME, SAME)
        (closed,) = self.outlook().goals
        self.assertEqual((closed.cycle, closed.phase, closed.passed), (1, "resolved", 2))
        n.set_continuous(False)
        self.assertIsNone(n.progress()["continuous"])
        self.assertFalse(self.outlook().goals)
        self.assertNotIn(goal.evidence, life.handle("/life goals"))

    def test_methods_use_only_training_misses_and_apply_on_exact_engine_and_topic(self):
        r = self.run1
        instruction = n.test_instruction(r, self.engine, "source", dict(base=PART))
        expected = n.methods.compose("numbers", PART, "")
        self.assertEqual(instruction, n.methods.instruction("numbers", expected))
        self.assertEqual(instruction, n.test_instruction(r, self.engine, "transfer", dict(BETTER, check=WORSE)))
        self.assertNotEqual(instruction, n.test_instruction(r, self.engine, "source", dict(base="01" * 6)))
        self.save(r, {k: v for k, v in BETTER.items() if k != "transfer"})
        self.assertFalse(n.guidance(self.engine, "", []))
        self.save(r, BETTER, SAME)
        self.assertEqual(n.guidance(self.engine, "", []), "\n" + instruction)
        self.assertFalse(n.guidance("bolt", "", []))
        with patch.object(n.signals, "relevant", return_value="reference"):
            self.assertFalse(n.guidance(self.engine, "", []))
        with patch.object(n, "_permitted", return_value=False):
            self.assertFalse(n.guidance(self.engine, "", []))
        self.assertNotIn(instruction, (n.state.ROOT / n._NAME).read_text())
        self.assertIn(n.methods.describe("numbers", expected), n.continuous_result(r))
        self.assertEqual(self.outlook().goals[0].phase, "retest")

    def test_exact_composed_instruction_reaches_practice_prompt(self):
        model = Mock()
        result = dict(role="assistant", content=json.dumps(dict(updated="?", retained="?")))
        model.generate.return_value = dict(choices=[dict(finish_reason="stop", message=result)])
        instruction = n.test_instruction(self.run1, self.engine, "source", dict(base=PART))
        for step in ("source", "transfer"):
            model.reset_mock()
            self.assertEqual(w._test(model, self.engine, step, BETTER, time.monotonic() + 60, self.run1), WORSE)
            self.assertEqual(model.generate.call_count, 6)
            for call in model.generate.call_args_list:
                self.assertTrue(call.args[0][0]["content"].endswith(instruction))

    def test_rollback_needs_strict_preservation_on_fresh_examples(self):
        self.save(self.run1, BETTER, SAME)
        original = n.guidance(self.engine, "", [])
        trial = n.begin_continuous(date.today())
        self.assertTrue(n.methods.valid(trial["prior"][self.engine]))
        self.assertEqual(n.test_instruction(trial, self.engine, "scope", PLAIN), "")
        self.assertEqual(n.test_instruction(trial, self.engine, "transfer", PLAIN), "")
        self.save(trial, dict(PLAIN, transfer="0" + "1" * 11), SAME)
        self.assertEqual(n.guidance(self.engine, "", []), original)
        fresh = n.begin_continuous(date.today())
        self.save(fresh, PLAIN, SAME)
        self.assertFalse(n.guidance(self.engine, "", []))
        self.assertEqual(self.outlook().goals[0].phase, "restore")
        self.assertIn("remove the extra instruction", n.continuous_result(fresh))
        self.assertNotIn("numbers", n.read()["methods"][self.engine])

    def test_frozen_legacy_method_unchanged_no_arbitrary_instructions(self):
        book = n.read()
        del book["cycles"][0]["adaptive"]
        n._save(book)
        legacy = n.begin_continuous(date.today())
        self.save(legacy, BETTER, SAME)
        self.assertEqual(n.guidance(self.engine, "", []), "\n" + n.drills.TACTICS["numbers"]["source"])
        forged = deepcopy(legacy)
        forged.update(adaptive=True)
        with self.assertRaises(ValueError):
            n.save_run(forged)
        for value in ("do something", False, "v1.222", "v1.01X"):
            book = n.read()
            book["cycles"][0]["prior"]["qwen"] = value
            with self.assertRaises(ValueError):
                n._validate(book)

    def test_reject_unknown_duplicate_and_contradictory_goals(self):
        good = ["numbers", 1, "repair", 3, 1, 1, 0, 0]
        for rows in ([good, good], [good] * 7, [], [good + ["private"]]):
            with self.assertRaises(ValueError):
                growth._goals(rows)
        for index, value in (
            (0, "raw"),
            (1, True),
            (2, "resolved"),
            (2, "retest"),
            (3, 7),
            (4, -1),
            (5, 0),
            (6, 2),
            (7, 1),
        ):
            forged = good.copy()
            forged[index] = value
            with self.assertRaises(ValueError):
                growth._goals([forged])


if __name__ == "__main__":
    unittest.main()
