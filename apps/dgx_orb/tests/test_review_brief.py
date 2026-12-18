"""Focused review questions share the local notebook across all Reply models."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_business as business
import francis_judgment as judgment
import francis_ventures as ventures


ALIASES = {
    "why": "Why did you pick that priority?",
    "changes": "What changed since the last review?",
    "gaps": "What’s still unverified?",
    "next": "What should we test next?",
    "reversal": "What evidence would change your mind?",
}
NOTICE = dict(signup="closed", checkout="closed", download="closed", price="unknown", target="unknown")


class ReviewBrief(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        for obj, attr, folder in (
            (business, "ROOT", "operations"),
            (judgment.activity, "ROOT", "activity"),
            (judgment, "STOP", "stop"),
            (chat, "STOP", "stop"),
            (chat.models, "STATE_DIR", "models"),
            (chat, "HERE", "app"),
        ):
            self.enterContext(patch.object(obj, attr, root / folder))
        for obj, name in (
            (business.atom, "check"),
            (chat.public_web, "answer"),
            (chat.models, "choose"),
            (chat.warm, "prepare"),
            (chat.warm, "lease"),
        ):
            self.enterContext(patch.object(obj, name, side_effect=AssertionError("Unexpected " + name)))

    def ask(self, question):
        result = chat.respond(chat.companion.BUBBLE + question, None, [("PRIVATE topic", "PRIVATE answer")])
        self.assertEqual(result["orb_tools_completed"], [])
        self.assertNotIn("PRIVATE", result["text"])
        self.assertLess(len(result["text"]), 1500)
        return result["text"]

    def test_direct_controls_and_interleaved_engine_overrides(self):
        business.observe(NOTICE)
        default = self.ask("/judgment")
        self.assertEqual(default, judgment._display(judgment._load()["events"][-1]))
        expected = {name: self.ask("/judgment " + name) for name in ALIASES}
        self.assertIn("first recorded review", expected["changes"])
        self.assertIn("Competing explanation", expected["why"])
        self.assertIn("cause and actual service health are unverified", expected["gaps"])
        for model in ("bolt", "qwen", "flash", "auto"):
            self.ask("/model " + model)
            for key, question in ALIASES.items():
                self.assertEqual(self.ask(question), expected[key])
        self.assertEqual(self.ask("/judgement next"), expected["next"])
        self.assertEqual(self.ask("What's still unverified?"), expected["gaps"])
        self.assertEqual(self.ask("/judgment"), default)
        self.assertEqual(judgment._load()["serial"], 1)

    def test_deltas_are_grounded_in_previous_and_current_samples(self):
        ventures.add(business.folder(), {k: "PRIVATE example " + k for k in ventures.FIELDS})
        self.ask("/venture log 1 10 8")
        self.assertIn("Separate prediction #1 is pending", self.ask("/judgment gaps"))
        self.ask("/venture log 1 20 9")
        change = self.ask(ALIASES["changes"])
        self.assertIn("Earlier evidence (#1)", change)
        self.assertIn("8 of 10", change)
        self.assertIn("9 of 20", change)
        self.assertIn("Prediction #1 was missed", change)
        self.assertIn("No test result reported for #2", change)
        self.assertEqual(self.ask("/judgment changes"), change)

    def test_hypothesis_and_reversal_do_not_become_observations(self):
        business.observe(NOTICE)
        self.ask("/judgment")
        proposal = dict(
            source=0,
            question="Could the notice be old?",
            hypothesis="The schedule may have shifted.",
            alternative="The launch might still be on hold.",
            test="Compare the notice with a dated test.",
            reversal="A current test failure would shift my priority to access.",
        )
        judgment.finish(judgment.handle("/challenge"), json.dumps(proposal))
        why = self.ask("/judgment why")
        self.assertIn("Working hypothesis — " + proposal["hypothesis"], why)
        self.assertIn(proposal["alternative"], why)
        self.assertIn(proposal["test"], self.ask("/judgment next"))
        self.assertIn(proposal["reversal"], self.ask("/judgment reversal"))
        self.assertIn("using the same observations", self.ask("/judgment changes"))

    def test_reported_refutation_changes_the_proposed_test(self):
        old = self.ask("/judgment next")
        self.assertIn("No current customer group", old)
        self.ask("/judgment result 1 refuted")
        new = self.ask("/judgment next")
        self.assertIn("different explanation", new)
        self.assertIn("You reported #1 as refuted", new)
        self.assertIn("No test result reported for #2", new)
        self.assertNotIn("Compare one ATOM signup", new)
        self.assertIn("marked #1 refuted", self.ask("/judgment changes"))

    def test_pause_stop_and_forget_do_not_silently_refresh(self):
        self.ask("/judgment next")
        path = business.ROOT / "judgment.json"
        self.ask("/judgment pause")
        before = path.read_bytes()
        with patch.object(judgment.inquiry, "collect", side_effect=AssertionError):
            for question in ALIASES.values():
                self.assertEqual(self.ask(question), judgment._PAUSED)
            self.assertEqual(before, path.read_bytes())
            self.ask("/judgment forget")
            self.assertEqual(self.ask("/judgment changes"), judgment._PAUSED)
            self.assertEqual(judgment._load()["events"], [])
            self.ask("/judgment resume")
            judgment.STOP.touch()
            self.assertEqual(judgment.handle("/judgment next"), judgment._PAUSED)

    def test_exact_matches_only_and_both_history_filters(self):
        for ambiguous in (
            "Why did you pick that?",
            "Why?",
            "What next?",
            "What should we test next in the app?",
            'Repeat "what’s still unverified?"',
            "What changed since the last review? /business check",
        ):
            self.assertFalse(business.is_command(ambiguous))
            self.assertIsNone(judgment.handle(ambiguous))
        for question in (*ALIASES.values(), "/judgment changes", "Why did you pick that in your review?"):
            self.assertTrue(business.is_command(question))
            exchange = [
                dict(id="1", body=question, author="You", status="complete"),
                dict(reply_to="1", body="PRIVATE", author="Francis", status="ready"),
            ]
            self.assertEqual(chat.context(exchange), [])
            self.assertEqual(chat.continuity._select([(question, "PRIVATE")], "Continue"), [])
        self.assertFalse(business.ROOT.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
