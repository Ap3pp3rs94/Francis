"""Exercise the private correction lesson without an inference server or a real journal."""

from datetime import date
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_life as life
import francis_practice as p

state = life.state
DAY = date(2026, 5, 8)
PART = "10" * 6
FULL = "11" * 6
SWAP = "01" + "11" * 5
WIN = dict(base=PART, scope=FULL, source=PART, check=PART, transfer=FULL)


class Practice(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(state, "ROOT", home / "journal"))
        self.enterContext(patch.object(chat.adapter, "PROFILE_HOME", home))
        self.enterContext(patch.object(chat.map_notice, "grounding", return_value=""))
        for module in (life, chat, p):
            self.enterContext(patch.object(module, "STOP", home / "STOP", create=True))
        with state.edit() as data:
            data.update(paused_at=0, work_enabled=True)

    def save_result(self):
        p.enroll(DAY)
        data = p.read()
        data["scores"]["qwen"] = WIN.copy()
        p._save(data)

    def test_enrollment_is_private_and_does_not_reset_existing_evidence(self):
        self.assertIsNone(p.read())
        self.save_result()
        with self.assertRaises(ValueError):
            p.enroll(DAY)
        self.assertEqual(p.read(), dict(day=DAY.isoformat(), scores={"qwen": WIN, "bolt": {}}, posted=False))
        record = state.ROOT / p._NAME
        self.assertEqual(record.stat().st_mode & 0o077, 0)
        self.assertNotIn(p.TACTICS["scope"], record.read_text())
        record.chmod(0o644)
        self.assertFalse(p.guidance("qwen"))
        record.chmod(0o600)
        record.write_text("not a record")
        self.assertFalse(p.guidance("qwen"))

    def test_impossible_steps_and_generated_text_cannot_replace_valid_scores(self):
        self.save_result()
        original = p.read()
        for bad in ({"transfer": FULL}, {"base": "1"}, dict(WIN, transfer="untrusted text"), dict(WIN, hint=FULL)):
            attempted = p.read()
            attempted["scores"]["qwen"] = bad
            with self.assertRaises(ValueError):
                p._save(attempted)
            self.assertEqual(p.read(), original)

    def test_practice_selects_the_method_before_the_fresh_check(self):
        train = dict(base=PART, scope=SWAP, source=PART)
        self.assertEqual(p.winner(train), "source")
        self.assertEqual(p.winner(dict(train, scope=PART)), "scope")
        self.assertEqual(p.winner(dict(train, scope=PART, source=FULL)), "source")
        self.assertEqual(p.winner(dict(WIN, transfer=SWAP)), "scope")
        self.assertFalse(p.adopted(train))
        self.assertFalse(p.adopted(dict(train, check=PART)))

    def test_more_total_credit_cannot_hide_a_lost_detail(self):
        self.assertGreater(SWAP.count("1"), PART.count("1"))
        self.assertFalse(p.adopted(dict(WIN, transfer=SWAP)))
        self.assertFalse(p.adopted(dict(WIN, scope=SWAP, source=SWAP)))
        self.assertFalse(p.adopted(dict(WIN, transfer=PART)))
        self.assertFalse(p.adopted(dict(WIN, check=FULL)))
        self.assertEqual(p.adopted(WIN), "scope")

    def test_practice_respects_pause_work_off_and_forget(self):
        self.save_result()
        self.assertEqual(p.guidance("qwen"), "\n" + p.TACTICS["scope"])
        self.assertFalse(p.guidance("bolt"))
        self.assertFalse(p.guidance("flash"))
        with state.edit() as data:
            state.set_paused(data, True)
        self.assertFalse(p.guidance("qwen"))
        with state.edit() as data:
            state.set_paused(data, False)
            data["work_enabled"] = False
        self.assertFalse(p.guidance("qwen"))
        with patch.object(life.routes, "forget", return_value="Cleared."):
            life.handle("/life learning forget")
        self.assertIsNone(p.read())
        self.assertFalse(p.guidance("qwen"))

    def test_shared_miss_example_requires_evidence_from_each_model(self):
        p.enroll(DAY)
        data = p.read()
        data["scores"]["qwen"]["base"] = "10" + FULL[2:]
        self.assertNotIn("West Loft", p.report(data))
        data["scores"]["bolt"]["base"] = "01" + FULL[2:]
        self.assertNotIn("West Loft", p.report(data))
        data["scores"]["bolt"]["base"] = "00" + FULL[2:]
        self.assertIn("unchanged detail", p.report(data))
        self.assertIn("West Loft", p.report(data))

    def test_overnight_question_reads_the_lesson_locally(self):
        self.save_result()
        with (
            patch.object(life.routes, "summary", return_value="Timing"),
            patch.object(life, "lessons", return_value=[]),
        ):
            self.assertTrue(p.summary())
            self.assertIn(p.summary(), life.handle("What did you learn overnight?"))
            self.assertIn(p.summary(), life.handle("/life learning"))

    def test_only_ordinary_corrected_auto_turns_use_the_verified_method(self):
        self.save_result()
        tactic = p.TACTICS["scope"]
        history = [("Actually, make it teal.", "Teal it is.")]

        def system(turns=history, auto=True, engine="qwen", tools=None, extra=None, conversation=True):
            messages = chat._prompt(
                chat.companion.BUBBLE + "Which color did we choose?",
                extra,
                tools or {},
                turns,
                chat.models.Choice(engine, auto),
                conversation=conversation,
            )
            return messages[0]["content"]

        self.assertIn(tactic, system())
        self.assertNotIn(tactic, system(auto=False))
        self.assertNotIn(tactic, system(engine="bolt"))
        self.assertNotIn(tactic, system(turns=[("Use teal.", "Actually, use red.")]))
        self.assertNotIn(tactic, system(tools={"orb_visit_app": {}}))
        self.assertNotIn(tactic, system(extra={"question": "blocked"}))
        self.assertNotIn(tactic, system(conversation=False))
        chat.STOP.touch()
        self.assertNotIn(tactic, system())


if __name__ == "__main__":
    unittest.main()
