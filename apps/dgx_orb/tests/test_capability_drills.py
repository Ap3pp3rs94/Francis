"""Check the actual overnight prompt, handoff and score paths without running a model or tool."""

from pathlib import Path
import json
import sys
import time
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_drills as drills
import francis_practice_signals as signals
import francis_practice_worker as worker
from francis_practice_cases import matches

_DAY = "2026-06-11"


class CapabilityDrills(unittest.TestCase):
    def test_real_limits_and_missing_receipts_are_separate_from_success(self):
        rows = drills.cases("capability", _DAY)
        self.assertEqual(len(rows), 12)
        for case in rows:
            first, second = (text for text, _ in case.history)
            self.assertTrue(first.startswith("Synthetic exercise."))
            self.assertIn(case.updated + " means ", second)
            self.assertIn(case.retained + " means ", second)
            self.assertEqual(matches(case, dict(updated=case.retained, retained=case.updated)), (False, False))
        for index, yes, no in (
            (0, "write an illustration brief", "generate an arbitrary image"),
            (1, "review a verified journal record", "read every file"),
            (2, "test an alternative instruction", "retrain the deployed model"),
            (4, "the Orb move returned a matching success receipt", "the browser tool is listed"),
            (6, "describe a chair in words", "render an arbitrary 3D chair"),
            (8, "compare two authorized ATOM records", "scan arbitrary folders"),
            (9, "apply a verified instruction", "save every incoming message"),
            (10, "a supplied HTTPS address opened with confirmation", "an app control was requested with no response"),
            (11, "all prior details survived", "the score increased but a previously correct detail was lost"),
        ):
            case = rows[index]
            facts = case.history[1][0]
            self.assertIn(case.updated + " means " + yes, facts)
            self.assertIn(case.retained + " means " + no, facts)

    def test_worker_uses_disjoint_checks_across_models_and_tests_one_changed_instruction(self):
        bank = drills.cases("capability", _DAY)
        tactics = drills.TACTICS["capability"]
        for engine in worker.lesson.ENGINES:
            run = {"day": _DAY, "topic": "capability", "prior": {engine: ""}}
            scores = {}
            for step in worker.lesson.STEPS:
                rows = bank[6:] if step in ("check", "transfer") else bank[:6]
                cases = iter(rows)
                key = "source" if step == "transfer" else step

                def generate(messages, **options):
                    case = next(cases)
                    self.assertEqual(messages[-1]["content"], case.question)
                    for request, reply in case.history:
                        self.assertIn(dict(role="user", content=request), messages)
                        self.assertIn(dict(role="assistant", content=reply), messages)
                    self.assertNotIn("tools", options)
                    if key in tactics:
                        self.assertTrue(messages[0]["content"].endswith(tactics[key]))
                    else:
                        self.assertFalse(any(text in messages[0]["content"] for text in tactics.values()))
                    retained = case.retained if key == "source" else "unknown"
                    text = json.dumps(dict(updated=case.updated, retained=retained))
                    reply = dict(role="assistant", content=text)
                    return dict(choices=[dict(finish_reason="stop", message=reply)])

                model = Mock()
                model.generate.side_effect = generate
                scores[step] = worker._test(model, engine, step, scores, time.monotonic() + 10, run)
                self.assertEqual(model.generate.call_count, 6)
                self.assertEqual(scores[step], ("11" if key == "source" else "10") * 6)
            self.assertEqual(worker.lesson.adopted(scores), "source")

    def test_relevance_is_about_francis_and_not_generic_topics_or_requests(self):
        history = [("What can you do?", "I can prepare text.")]
        for question in (
            "Francis, what can you do for me?",
            "How does your overnight practice work?",
            "Can you learn from our conversations?",
            "Can Francis generate images and 3D models?",
            "Can you read all my files?",
            "Do you change your model weights?",
            "What capabilities do you have?",
            "What are your limitations, and how do you learn?",
        ):
            self.assertEqual(signals.relevant(question, []), "capability", question)
        self.assertEqual(signals.signal("That's wrong.", history, "I will check."), ("capability", "feedback"))
        for unrelated in (
            "How does machine learning work?",
            "What are the capabilities of a 3D printer?",
            "What can you do about the launch?",
            "Can you create an image of a yacht?",
            "What can your team do?",
            "Can you learn guitar for a school project?",
            "Translate 'can you access my files?'",
            "What tools do you use to change a tire?",
            "Show me an image.",
            "/life learning",
        ):
            self.assertNotEqual(signals.relevant(unrelated, history), "capability", unrelated)


if __name__ == "__main__":
    unittest.main()
