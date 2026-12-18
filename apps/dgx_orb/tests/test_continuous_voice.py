"""Reply must describe the worker's verified status, including between rounds."""

from datetime import date
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_learning_reply as voice
from orb_message_store import OrbMessages


class ContinuousVoice(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.inbox = OrbMessages(root / "runtime")
        self.enterContext(patch.object(voice.nightly.state.sources, "CHAT", self.inbox.file))
        self.enterContext(patch.object(chat, "STOP", root / "stop"))
        self.enterContext(patch.object(chat.activity, "ROOT", root / "activity"))
        self.enterContext(patch.object(chat.models, "choose", side_effect=AssertionError("unexpected inference")))
        self.enterContext(patch.object(voice, "_day_run", return_value=None))
        self.enterContext(patch.object(voice, "_latest", return_value=None))
        self.enterContext(patch.object(voice.nightly, "progress", return_value=None))
        self.book = self.enterContext(patch.object(voice.nightly, "read", return_value=None))
        self.permitted = self.enterContext(patch.object(voice.nightly, "_permitted", return_value=True))
        self.summary = voice.nightly.continuous_summary
        self.status = self.enterContext(patch.object(voice.nightly, "continuous_summary"))
        self.status.return_value = (
            f"Practice cycle 4 · {date.today().isoformat()}\n"
            "I chose to check units. I finished 3 rounds and am waiting for an idle moment."
        )

    def send(self, text, reply=None):
        item = self.inbox.post_human(text)
        if reply is None:
            response = chat.respond(chat.companion.BUBBLE + text, None, [], lambda _: None, input_id=item["input_id"])
            self.assertEqual(response["orb_tools_completed"], [])
            reply = response["text"]
        self.inbox.settle(item["id"], reply=reply)
        return reply

    def test_status_does_not_turn_a_pause_into_active_work(self):
        for text in (
            "What are you learning?",
            "Francis, what are you learning now?",
            "Are you still learning?",
            "What did you learn on your own?",
            "What have you taught yourself?",
            "What have you been practicing between chats?",
            "How’s your ongoing practice going?",
        ):
            with self.subTest(text=text):
                self.assertTrue(voice.direct(text))
                self.assertEqual(self.send(text), self.status.return_value)
        self.assertFalse(chat.context(self.inbox.rows()))

    def test_same_cycle_follows_progress_across_a_model_override(self):
        self.send("Are you still practicing?")
        self.send("/model qwen", "Qwen selected.")
        self.status.return_value = self.status.return_value.replace("3 rounds", "4 rounds")
        for text in ("Why that one?", "How’s it going?", "What did you learn?", "Did you change anything?"):
            self.assertEqual(self.send(text), self.status.return_value)
        self.assertFalse(chat.context(self.inbox.rows()))
        question = self.inbox.post_human("How will that help me?")
        note = voice.grounding(question["text"], question["input_id"])
        self.assertIn("4 rounds", note)
        self.assertNotIn("3 rounds", note)
        self.status.return_value = self.status.return_value.replace("cycle 4", "cycle 5")
        self.assertEqual(voice.grounding(question["text"], question["input_id"]), "")
        self.assertIsNone(voice.answer("Why?", question["input_id"]))

    def test_no_replay_after_permission_loss_or_an_unrelated_turn(self):
        self.send("What are you learning right now?")
        self.send("A different subject", "Other reply")
        item = self.inbox.post_human("Tell me more")
        self.assertIsNone(voice.answer(item["text"], item["input_id"]))
        self.assertEqual(voice.grounding(item["text"], item["input_id"]), "")
        self.inbox.settle(item["id"], reply="Okay")
        self.send("Are you still learning?")
        self.status.return_value = ""
        item = self.inbox.post_human("Why?")
        self.assertIsNone(voice.answer(item["text"], item["input_id"]))
        self.assertEqual(voice.grounding(item["text"], item["input_id"]), "")
        self.assertIn("can’t verify", voice.answer("Are you still learning?"))
        self.status.side_effect = OSError
        self.assertIn("can’t verify", voice.answer("What did you learn on your own?"))

    def test_a_notice_or_deleted_exchange_cannot_supply_the_subject(self):
        self.send("What are you studying now?")
        self.inbox.forget_exchange(self.inbox.history())
        self.inbox.speak(self.status.return_value + "\nInvented detail")
        item = self.inbox.post_human("How’s that going?")
        self.assertIsNone(voice.answer(item["text"], item["input_id"]))
        self.assertEqual(voice.grounding(item["text"], item["input_id"]), "")
        self.assertNotIn("Invented", voice.grounding("What are you learning?", item["input_id"]))

    def test_no_assumption_that_enabled_means_running(self):
        self.status.return_value = "Ongoing practice is enabled. I haven’t recorded a round yet."
        self.assertEqual(self.send("Are you still learning?"), self.status.return_value)
        self.status.return_value = "x" * 4000
        self.assertIn("can’t verify", voice.answer("What are you learning now?"))
        self.assertFalse(voice.grounding("What are you learning now?", None))

    def gain(self):
        full, part = "1" * 12, "10" * 6
        win = dict(base=part, scope=full, source=part, check=part, transfer=full)
        result = dict(
            day=date.today().isoformat(),
            topic="evidence",
            reason="rotation",
            count=0,
            limited=False,
            cycle=3,
            posted=True,
            prior={"qwen": "", "bolt": ""},
            scores={"qwen": win, "bolt": dict.fromkeys(win, full)},
        )
        next_run = dict(result, cycle=4, posted=False, topic="numbers", scores={"qwen": {}, "bolt": {}})
        self.book.return_value = dict(enabled=True, always=True, cycles=[result, next_run])
        self.status.side_effect = self.summary
        return result

    def test_verified_notice_keeps_its_subject_after_rollover_and_model_switch(self):
        report = voice.nightly.continuous_result(self.gain())
        self.inbox.speak(report)
        self.send("/model qwen", "Qwen selected.")
        self.assertEqual(self.send("Did it work?"), report)
        self.assertEqual(self.send("Did you change anything?"), report)
        self.assertFalse(chat.context(self.inbox.rows()))
        item = self.inbox.post_human("How will that help me?")
        note = voice.grounding(item["text"], item["input_id"])
        self.assertIn(report, note)
        self.assertNotIn("cycle 4", note)
        self.assertIn("cycle 4", voice.answer("What are you learning now?", item["input_id"]))
        self.permitted.return_value = False
        self.assertEqual(voice.grounding(item["text"], item["input_id"]), "")
        self.permitted.return_value = True
        self.book.return_value["cycles"].clear()
        self.assertEqual(voice.grounding(item["text"], item["input_id"]), "")

    def test_notice_requires_exact_posted_and_completed_gain(self):
        for case in ("unposted", "altered", "incomplete", "no gain", "paused"):
            with self.subTest(case=case):
                run = self.gain()
                if case == "no gain":
                    run["scores"]["qwen"] = run["scores"]["bolt"]
                report = voice.nightly.continuous_result(run)
                self.inbox.speak(report + (" extra text" if case == "altered" else ""))
                if case == "unposted":
                    run["posted"] = False
                if case == "incomplete":
                    run["scores"]["bolt"].pop("transfer")
                if case == "paused":
                    self.book.return_value["always"] = False
                item = self.inbox.post_human("Did it work?")
                self.assertIsNone(voice.answer(item["text"], item["input_id"]))
                self.assertFalse(voice.grounding(item["text"], item["input_id"]))
                self.inbox.settle(item["id"], reply="No verified result.")

    def test_scoped_questions_stay_separate(self):
        for text in (
            "What are you learning today?",
            "What did you learn last night?",
            "What are you learning tonight?",
        ):
            self.assertNotIn("cycle 4", self.send(text))
            self.assertNotIn("cycle 4", voice.grounding(text, None))
        for text in ("I am learning", "Help me learn French", "What are you learning now? Open the browser."):
            self.assertIsNone(voice.answer(text))
        self.assertFalse(voice.grounding("Help me learn French", None))
        self.status.assert_not_called()
        self.assertIn("cycle 4", voice.grounding("How will your ongoing practice help me?", None))


if __name__ == "__main__":
    unittest.main()
