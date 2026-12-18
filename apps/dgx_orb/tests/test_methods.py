"""Private practice methods need only exact-match marks and trusted checks."""

from itertools import permutations
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_methods as methods

_CLEAN = "11" * 6
_TOPICS = {
    "correction": ("latest confirmed change", "untouched details", "before and after", "reversals"),
    "constraints": ("remove excluded items", "required choice", "requested direction", "every requirement"),
    "numbers": ("once or per group", "original counts", "quantity and unit", "reverse the calculation"),
    "evidence": ("record of that event", "predictions and attempts", "which event", "each success claim"),
    "reference": ("exact subject", "same subject", "similar name or version", "pronoun"),
    "capability": ("available in Reply", "unsupported requests", "verified result", "each claimed success"),
}


class MethodTests(unittest.TestCase):
    def test_primary_check_follows_the_field_that_was_missed(self):
        for topic, (first, second, association, repeat) in _TOPICS.items():
            with self.subTest(topic=topic):
                for marks, expected in (("01", first), ("10", second), ("00", association)):
                    single = methods.compose(topic, marks + "11" * 5, "")
                    repeated = methods.compose(topic, marks * 2 + "11" * 4, "")
                    self.assertIn(expected, methods.describe(topic, single))
                    self.assertEqual(methods.describe(topic, repeated), methods.describe(topic, single))
                    self.assertNotIn(repeat, methods.instruction(topic, single).lower())
                    self.assertIn(repeat, methods.instruction(topic, repeated).lower())

    def test_frequency_and_new_evidence_outrank_prior_checks(self):
        prior = methods.compose("numbers", "01" * 6, "")
        # Same number of missed fields. Two independent misses need
        # different checks from a single pair with both values wrong.
        independent = methods.compose("numbers", "0110" + "11" * 4, prior)
        paired = methods.compose("numbers", "00" + "11" * 5, prior)
        self.assertIn("original counts", methods.describe("numbers", independent))
        self.assertIn("quantity and unit", methods.describe("numbers", paired))
        mixed = "010010101111"
        key = methods.compose("numbers", mixed, prior)
        self.assertIn("original counts", methods.describe("numbers", key))
        self.assertIn("quantity and unit", methods.instruction("numbers", key))
        self.assertEqual(key, methods.compose("numbers", "111110100001", prior))

    def test_clean_scores_refine_the_prior_without_diagnosing_a_mistake(self):
        for topic in _TOPICS:
            scope = methods.compose(topic, _CLEAN, "scope")
            source = methods.compose(topic, _CLEAN, "source")
            self.assertNotEqual(methods.describe(topic, scope), methods.describe(topic, source))
            for indexes in permutations("012345", 3):
                key = "v1." + "".join(indexes)
                changed = methods.compose(topic, _CLEAN, key)
                self.assertEqual(changed[:-1], key[:-1])
                self.assertNotEqual(changed[-1], key[-1])
                text = methods.instruction(topic, key)
                focus = methods.describe(topic, key)
                self.assertTrue(text.startswith(focus[0].upper() + focus[1:] + "."))
                self.assertLessEqual(len(text), 350)
                self.assertLessEqual(len(focus), 75)
                self.assertNotIn(key, text)
                self.assertNotIn("\n", text)

    def test_every_training_pattern_yields_a_deterministic_distinct_challenger(self):
        for value in range(4096):
            marks = f"{value:012b}"
            key = methods.compose("evidence", marks, "")
            self.assertTrue(methods.valid(key))
            self.assertEqual(key, methods.compose("evidence", marks, ""))
            new = methods.compose("evidence", marks, key)
            self.assertTrue(methods.valid(new))
            self.assertNotEqual(new, key)

    def test_rejects_unknown_ids_extra_marks_or_text(self):
        for key in (
            "",
            "scope",
            "source",
            "v1.015\n",
            "v1.０１２",
            "v1.616",
            "v1.011",
            "v2.123",
            "v1a123",
            "v1.1234",
            "v1.123 user text",
            None,
            True,
            [],
        ):
            self.assertFalse(methods.valid(key))
            for render in (methods.describe, methods.instruction):
                with self.assertRaises(ValueError):
                    render("evidence", key)
            if key not in ("", "scope", "source"):
                with self.assertRaises(ValueError):
                    methods.compose("evidence", _CLEAN, key)
        for marks in (None, True, [], "1" * 11, _CLEAN + "\n", "０" * 12, "2" * 12, _CLEAN * 2, {"base": _CLEAN}):
            with self.assertRaises(ValueError):
                methods.compose("numbers", marks, "")
        for topic in ("", "new skill", None, []):
            with self.assertRaises(ValueError):
                methods.compose(topic, _CLEAN, "")
            with self.assertRaises(ValueError):
                methods.instruction(topic, "v1.012")


if __name__ == "__main__":
    unittest.main()
