"""Selection-aware Reply uses a disposable status file and a synthetic renderer."""

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_focus as focus
import francis_notice as notice
from orb_message_store import OrbMessages


class Notice(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(chat, "STOP", self.root / "commands/STOP"))
        self.enterContext(patch.object(chat, "HERE", self.root))
        self.enterContext(patch.object(chat.activity, "ROOT", self.root / "activity"))
        self.selection = self.enterContext(patch.object(focus, "read", return_value=None))
        self.choose = self.enterContext(patch.object(chat.models, "choose", side_effect=AssertionError("inference")))
        self.enterContext(patch.object(chat.public_web, "answer", side_effect=AssertionError("web")))
        self.enterContext(patch.object(chat.judgment, "handle", side_effect=AssertionError("review")))
        self.enterContext(patch.object(chat, "permitted", side_effect=AssertionError("tools")))
        self.status = self.root / "overlay-galaxy-status.json"
        self.write_status()

    def write_status(self, **changes):
        sample = dict(
            status="ready",
            kind="francis.linux_orb_adapter.status.v1",
            updated_at=datetime.now(UTC).isoformat(),
            screen=[1366, 768],
            orb_center=[300, 420],
            tool_tip_offset=[62, 62],
            galaxy_open=True,
            attention={"selected": "PRIVATE"},
            title="PRIVATE",
        )
        self.status.write_text(json.dumps({**sample, **changes}))

    def ask(self, body):
        with patch.object(chat.continuity, "recall", side_effect=AssertionError("history")):
            result = chat.respond(chat.companion.BUBBLE + body, None, [("PRIVATE", "PRIVATE")], keep_warm=True)
        self.assertEqual((result["status"], result["orb_tools_completed"]), ("complete", []))
        self.assertNotIn("PRIVATE", result["text"])
        return result["text"]

    def test_each_direct_question_reads_the_new_selection_without_generation(self):
        self.selection.side_effect = ["skills", "business", "review", "model"]
        self.assertIn("Related", self.ask("What am I looking at?"))
        self.assertIn("/business", self.ask("What do you notice?"))
        self.assertIn("unverified", self.ask("What are we focused on?"))
        self.assertIn("Reflection", self.ask("Why is this lit up?"))
        self.assertEqual(self.selection.call_count, 4)
        self.choose.assert_not_called()

    def test_every_renderer_category_has_bounded_copy(self):
        for key in focus.TOPICS:
            with self.subTest(key=key):
                self.selection.return_value = key
                answer = self.ask("Francis, can you tell me what I’m looking at on the Orb map?")
                self.assertNotIn("can’t verify", answer)
                self.assertTrue(0 < len(answer) <= 280)
                self.assertTrue(answer.isprintable())

    def test_own_reading_and_completed_work_never_establish_focus(self):
        chat.activity.emit("review", "revised", ref=47, focus="atom_access")
        self.assertIn("can’t verify", self.ask("What do you notice?"))
        self.selection.return_value = "activity"
        self.assertIn("don’t see other work", self.ask("What’s selected?"))
        self.selection.return_value = "review"
        answer = self.ask("Why is this node glowing?")
        self.assertIn("quiet", answer)
        self.assertNotIn("ATOM", answer)
        self.assertNotIn("47", answer)

    def test_live_work_is_specific_and_never_mistaken_for_a_different_selection(self):
        chat.activity.emit("business", "simulating", focus="simulation")
        self.assertIn("fictional", self.ask("What do you notice right now?"))
        self.assertIn("can’t verify", self.ask("Which point is selected?"))
        self.selection.return_value = "warmup"
        self.assertNotIn("Business", self.ask("Why is this lit up?"))
        self.selection.return_value = "business"
        self.assertIn("/paper compare", self.ask("What am I focused on?"))
        chat.activity.emit("business", "saved", focus="simulation")
        self.assertNotIn("/paper compare", self.ask("What am I focused on?"))

    def test_light_explains_the_visual_signal_without_claiming_a_selected_point(self):
        self.write_status(galaxy_open=False)
        self.assertIn("brief flash", self.ask("Why are you glowing?"))
        chat.activity.emit("business", "reading", focus="public_access")
        self.assertIn("public notice", self.ask("What does this light mean?"))
        self.selection.assert_not_called()

    def test_explain_signals_does_not_claim_model_telemetry_or_replay_a_result(self):
        self.assertIn("individual model neurons", self.ask("Which neurons are firing?"))
        chat.activity.emit("business", "reading", focus="public_access")
        self.assertIn("public notice", self.ask("What’s firing right now?"))
        chat.activity.finish("business")
        self.assertNotIn("public notice", self.ask("What do the flashes mean?"))
        self.selection.assert_not_called()

    def test_activity_text_and_renderer_strings_never_become_copy(self):
        self.selection.return_value = "PRIVATE"
        self.assertIn("can’t verify", self.ask("What did I just click?"))
        self.selection.return_value = "review"
        chat.activity.emit("review", "comparing", focus="atom_cohort")
        rows = [dict(row, label="PRIVATE", detail="PRIVATE", message="PRIVATE") for row in chat.activity.read()]
        with patch.object(chat.activity, "read", return_value=rows):
            self.assertIn("ATOM customer progress", self.ask("What do you notice?"))

    def test_compact_missing_stale_and_renderer_errors_do_not_use_old_selection(self):
        self.selection.return_value = "task"
        self.write_status(galaxy_open=False)
        self.assertIn("compact", self.ask("What’s selected on your map?"))
        self.write_status(updated_at=(datetime.now(UTC) - timedelta(minutes=2)).isoformat())
        self.assertIn("can’t verify", self.ask("What am I looking at?"))
        self.status.unlink()
        self.assertIn("can’t verify", self.ask("What am I looking at?"))
        self.selection.assert_not_called()
        self.write_status()
        self.selection.side_effect = OSError("PRIVATE")
        self.assertIn("can’t verify", self.ask("What am I looking at?"))

    def test_history_excludes_point_answers_across_database_and_legacy_ui_replay(self):
        store = OrbMessages(self.root / "reply")
        keep = ("Call this project Cedar.", "Cedar it is.")
        transient = ("What am I looking at?", "PRIVATE selection")
        for body, answer in (keep, transient):
            item = store.post_human(body)
            store.settle(item["id"], reply=answer)
        self.assertEqual(chat.context(store.rows()), [keep])
        question = store.post_human("Continue.")
        self.assertEqual(chat.continuity.recall(store.file, question["input_id"], question["text"], []), [keep])
        self.assertEqual(chat.continuity.recall(store.file, None, question["text"], [keep, transient]), [keep])
        # An in-band discussion bypasses the local shortcut and the ordinary recall path.
        self.choose.side_effect = chat.models.SelectionError("No model")
        chat.respond(chat.companion.BUBBLE + transient[0], {"question": "blocked"}, [keep, transient])
        self.assertEqual(self.choose.call_args.args[2], [keep])
        self.selection.assert_not_called()

    def test_unrelated_requests_are_left_to_their_own_routes(self):
        for body in (
            "What do you notice about this email?",
            "What needs my attention?",
            "What are you working on?",
            "What’s still unverified?",
            "Which model am I using?",
            "What chapter is this?",
            "What did I click in Chrome?",
            "What am I looking at on Google Maps?",
            "What am I looking at? Open a browser.",
            "What do you notice?\n/venture new",
            "Repeat ‘why is this lit up?’",
            "Explain this code.",
        ):
            self.assertIsNone(notice.intent(body), body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
