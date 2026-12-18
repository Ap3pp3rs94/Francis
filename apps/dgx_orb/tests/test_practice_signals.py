"""Offline learning-signal checks. Each exchange is fictional."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_practice_signals as s


class Signals(unittest.TestCase):
    def test_feedback_uses_specific_pushback_and_can_inherit_the_previous_question(self):
        for question, feedback, topic in (
            ("Which room?", "No, I said North, not South.", "correction"),
            ("What color?", "No, I meant green.", "correction"),
            ("Write three bullets.", "That’s not what I asked for.", "constraints"),
            ("What is the total?", "Wrong.", "numbers"),
            ("What is the total?", "You forgot the word limit.", "constraints"),
            ("What is the date?", "You made that up.", "evidence"),
            ("What is the date?", "You mixed up two projects.", "reference"),
        ):
            with self.subTest(feedback=feedback):
                result = s.signal(feedback, [(question, "Here is my answer.")], "Let me check.")
                self.assertEqual(result, (topic, "feedback"))
        self.assertIsNone(s.signal("That is wrong.", [], "Let me check."))

    def test_scoped_retry_and_concrete_uncertainty(self):
        history = [("Calculate the total.", "It comes to ten.")]
        self.assertEqual(s.signal("calculate  the TOTAL?", history, "Ten."), ("numbers", "retry"))
        self.assertEqual(s.signal("Try again.", history, "Ten."), ("numbers", "retry"))
        self.assertIsNone(s.signal("Calculate a different total.", history, "Ten."))
        self.assertEqual(s.signal("Was it published?", [], "I couldn’t verify the release."), ("evidence", "uncertain"))
        self.assertEqual(
            s.signal("Did we pick it?", [], "I'm not sure which one you mean."), ("reference", "uncertain")
        )
        self.assertEqual(s.signal("Can we afford it?", [], "I cannot calculate the total."), ("numbers", "uncertain"))
        self.assertIsNone(s.signal("Can we afford it?", [], "I'm not sure."))

    def test_excludes_revision_hypothetical_greeting_routine_topic_and_refusal(self):
        for body in (
            "Actually, make the total bold.",
            "I changed my mind about the numbers.",
            "Actually, what about blue?",
            "What if you forgot the format?",
            "Pretend you mixed up the plans.",
            "Good morning, how are you?",
            "Translate 'you made that up'.",
            "Let's talk about numbers.",
            "What is your name?",
            "/life learning",
        ):
            self.assertIsNone(s.signal(body, [(body, "All right.")], "Understood."), body)
        self.assertIsNone(s.signal("What is the total?", [], "The total is ten."))
        prior = [("Calculate the total.", "I can’t access that account.")]
        self.assertIsNone(s.signal("Try again.", prior, "I need permission."))
        self.assertIsNone(s.signal("That’s wrong.", prior, "Understood."))
        self.assertIsNone(s.signal("Try again.", [("Find the source.", "Here.")], "I won't provide that."))

    def test_relevance_is_scoped_to_the_current_task(self):
        revised = [("Actually, make it teal.", "Yes.")]
        self.assertEqual(s.relevant("Which color did we choose?", revised), "correction")
        self.assertIsNone(s.relevant("What is the weather?", revised))
        self.assertIsNone(s.relevant("Hello.", revised))
        self.assertEqual(s.relevant("Output only JSON.", revised), "constraints")
        self.assertEqual(s.relevant("Calculate 3 * 11", revised), "numbers")
        self.assertEqual(s.relevant("Please verify that claim.", revised), "evidence")
        self.assertEqual(s.relevant("Use the second version.", revised), "reference")

    def test_invalid_or_unbounded_inputs_are_skipped(self):
        for value in (None, {}, 12, False, "", "x" * 4001):
            self.assertIsNone(s.signal(value, [], "I cannot verify that."))
            self.assertIsNone(s.relevant(value, []))
            self.assertIsNone(s.signal("Try again.", [value], "No."))
            self.assertIsNone(s.signal("Calculate the total.", [], value))


if __name__ == "__main__":
    unittest.main()
