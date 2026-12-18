"""A report is Francis's own work, even though it has no parent human message."""

from datetime import date, timedelta
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_learning_reply as voice
from orb_message_store import OrbMessages

n = voice.nightly
GREETING = "Good morning, Francis! I noticed you did some learning overnight."
DENIAL = "I don't have a record of learning anything."
FULL = "1" * 12
LESS = "1" * 11 + "0"


class PracticeVoice(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.inbox = OrbMessages(root / "runtime")
        self.settings = voice.initiative.Initiative(self.inbox.file.parent)
        self.settings.configure(chat_context=True)
        for obj, key, value in (
            (chat, "HERE", root),
            (chat.activity, "ROOT", root / "activity"),
            (n.state, "ROOT", root / "journal"),
            (n.state.sources, "CHAT", self.inbox.file),
            (n.routes, "CHAT", self.inbox.file),
            (n, "STOP", root / "stop"),
            (chat, "STOP", root / "stop"),
            (chat.models, "STATE_DIR", root / "models"),
        ):
            self.enterContext(patch.object(obj, key, value))
        self.quiet = self.enterContext(patch.object(voice.initiative, "_quiet", return_value=False))
        self.enterContext(patch.object(chat.models, "choose", side_effect=AssertionError("unexpected inference")))
        self.enterContext(patch.object(chat.judgment, "_load", return_value={"events": [], "paused": False}))
        with n.state.edit() as data:
            data.update(paused_at=0, work_enabled=True)
        n.configure(True)
        scores = {
            key: dict(base=LESS, scope=LESS, source=LESS, check=LESS, transfer=LESS) for key in voice.practice.ENGINES
        }
        self.record = dict(day=date.today().isoformat(), posted=True, scores=scores)
        voice.practice._save(self.record)
        self.report = voice.practice.report(self.record)
        self.inbox.speak(self.report)

    def send(self, q, reply=None):
        row = self.inbox.post_human(q)
        if reply is None:
            result = chat.respond(
                chat.companion.BUBBLE + q,
                None,
                chat.context(self.inbox.rows()),
                lambda _: None,
                input_id=row["input_id"],
            )
            self.assertEqual(result["orb_tools_completed"], [])
            reply = result["text"]
        self.inbox.settle(row["id"], reply=reply)
        return reply

    def test_greeting_switch_and_followup_do_not_need_generated_memory(self):
        answer = self.send(GREETING)
        self.assertIn("Good morning", answer)
        self.assertIn("Qwen", answer)
        self.assertIn("Bolt", answer)
        self.assertIn("11/12", answer)
        self.send("/model qwen")
        self.assertIn("first round", self.send("What did you miss?"))
        self.assertIn("kept", self.send("Did you change anything?"))
        self.assertFalse(chat.context(self.inbox.rows()))

    def test_verified_anchor_disappears_after_an_unrelated_exchange(self):
        self.send("A different subject", "Unrelated")
        row = self.inbox.post_human("Why?")
        self.assertIsNone(voice.answer("Why?", row["input_id"]))
        self.assertNotIn("11/12", voice.grounding("Why?", row["input_id"]))

    def test_immediate_unrelated_turn_does_not_receive_scores_or_trigger_a_correction(self):
        row = self.inbox.post_human("I watched a movie last night")
        self.assertEqual(voice.grounding(row["text"], row["input_id"]), "")
        self.assertIn("11/12", voice.grounding("How can you use that?", row["input_id"]))
        self.inbox.settle(row["id"], reply=DENIAL)
        self.assertFalse(voice.reconcile())

    def test_quoted_denial_is_not_a_denial(self):
        self.send(GREETING, "You asked whether I should say " + DENIAL)
        self.assertFalse(voice.reconcile())

    def test_empty_record_cannot_contradict_a_denial_or_hide_general_journal(self):
        empty = dict(self.record, scores={k: {} for k in voice.practice.ENGINES}, reason="trial")
        self.assertIn("no completed baseline", voice._miss(empty))
        with patch.object(voice, "_latest", return_value=empty):
            self.send(GREETING, DENIAL)
            self.assertFalse(voice.reconcile())
        with patch.object(voice, "_latest", return_value=None):
            self.assertIsNone(voice.answer("What did you learn?"))

    def test_private_report_is_not_grounded_from_an_arbitrary_post(self):
        self.inbox.speak("Overnight practice · Invented")
        row = self.inbox.post_human("Tell me more")
        self.assertIsNone(voice.answer("Tell me more", row["input_id"]))
        self.assertEqual(voice.grounding("Tell me more", row["input_id"]), "")
        self.assertNotIn("Invented", voice.grounding("your morning report", row["input_id"]))

    def test_adjacent_denial_corrected_once_only_when_permitted(self):
        self.send(GREETING, DENIAL)
        old = self.inbox.rows()
        self.quiet.return_value = True
        self.assertFalse(voice.reconcile())
        self.quiet.return_value = False
        self.settings.configure(muted=True)
        self.assertFalse(voice.reconcile())
        self.settings.configure(muted=False)
        self.assertTrue(voice.reconcile())
        self.assertFalse(voice.reconcile())
        rows = self.inbox.rows()
        self.assertEqual(rows[:-1], old)
        self.assertIsNone(rows[-1]["reply_to"])
        self.assertIn("I was wrong", rows[-1]["body"])
        self.assertIn("11/12", self.send("Did it help?"))

    def test_repeated_recall_after_small_talk_keeps_the_posted_result(self):
        self.send(GREETING, DENIAL)
        self.send("How are you?", "How is your day going?")
        question = "Pretty good!\n\nDo you recall learning overnight?"
        self.assertIn("11/12", voice.answer(question))
        self.send(question, "Sorry, I don’t recall anything about the lesson.")
        self.assertTrue(voice.reconcile())
        self.assertFalse(voice.reconcile())
        self.assertIn("11/12", self.send("Why?"))

    def test_does_not_cross_a_different_notice(self):
        self.inbox.speak("I saved a private brief.")
        self.send(GREETING, DENIAL)
        self.assertFalse(voice.reconcile())

    def test_no_repair_after_new_turn_or_deletion(self):
        self.send(GREETING, DENIAL)
        self.send("Another topic", "Answer")
        self.assertFalse(voice.reconcile())
        voice.practice.forget()
        self.assertNotIn("11/12", voice.answer(GREETING))
        self.assertEqual(voice.grounding("your practice", None), "")

    def test_no_stale_claim_when_record_predates_last_night(self):
        voice.practice._save(dict(self.record, day=(date.today() - timedelta(days=6)).isoformat()))
        self.assertIn("older", self.send("Did you practice last night?"))
        n.configure(False)
        self.assertNotIn("11/12", self.send(GREETING))

    def test_better_method_requires_held_out_proof(self):
        self.record["scores"]["qwen"].update(scope=FULL, transfer=FULL)
        voice.practice._save(self.record)
        self.assertIn("With Qwen in Auto", self.send("How did practice go?"))
        self.assertFalse(voice.direct("They asked if you learned anything"))
        self.assertIsNone(voice.answer("I learned a new song last night"))
        self.assertIsNone(voice.answer("Did you practice last night? Open the browser."))


if __name__ == "__main__":
    unittest.main()
