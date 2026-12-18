"""Ordinary Reply prompts use fresh, optional Orb facts across local engines."""

from contextlib import nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_bolt_tools as tools
import francis_focus as focus
import francis_initiative as initiative
import francis_notice as notice
from orb_message_store import OrbMessages

MARKER = "Current Orb selection"


class NoticePrompt(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = OrbMessages(self.root / "runtime")
        self.prefs = initiative.Initiative(self.store.file.parent)
        for owner, name, relative in (
            (chat, "HERE", "."),
            (chat, "STOP", "commands/STOP"),
            (chat.activity, "ROOT", "activity"),
            (chat.models, "STATE_DIR", "models"),
            (chat.business, "ROOT", "operations"),
            (chat.judgment, "STOP", "commands/STOP"),
        ):
            self.enterContext(patch.object(owner, name, self.root / relative))
        self.status = self.enterContext(
            patch.object(notice.motion, "read_live_status", return_value={"galaxy_open": True, "title": "PRIVATE"})
        )
        self.selection = self.enterContext(patch.object(focus, "read", return_value="review"))
        siblings = {"francis_companion": chat.companion, "orb_bubble_motion": notice.motion}
        self.enterContext(patch.object(chat.adapter, "_sibling", side_effect=siblings.__getitem__))
        self.enterContext(patch.object(tools, "Bridge", side_effect=AssertionError("unexpected tool")))
        self.enterContext(patch.object(chat.public_web, "answer", side_effect=AssertionError("web")))
        self.engine = Mock()
        self.engine.generate.return_value = dict(
            choices=[dict(finish_reason="stop", message=dict(role="assistant", content="A synthetic answer."))]
        )
        self.lease = self.enterContext(patch.object(chat.warm, "lease"))
        self.lease.side_effect = lambda key, *_: nullcontext(chat.warm.Turn(self.engine, key))

    def turn(self, body, extra=None):
        item = self.store.post_human(body)
        result = chat.respond(
            chat.companion.BUBBLE + body, extra, [], lambda _: None, input_id=item["input_id"], keep_warm=True
        )
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["orb_tools_completed"], [])
        self.store.settle(item["id"], reply=result["text"])
        messages = self.engine.generate.call_args.args[0]
        self.assertEqual(messages[-1], {"role": "user", "content": body})
        self.assertNotIn("tools", self.engine.generate.call_args.kwargs)
        self.assertNotIn(MARKER, str(messages[1:]))
        return messages[0]["content"]

    def test_regular_followups_sample_again_in_every_engine_without_a_special_phrase(self):
        self.assertTrue(self.prefs.configure(chat_context=True, goal="PRIVATE"))
        for engine, selected, label, question in (
            ("bolt", "skills", "skill", "How should I use this one?"),
            ("qwen", "model", "Reflection", "And what about that one?"),
            ("flash", "prediction", "Prediction", "Could you explain why it matters?"),
        ):
            chat.models.save("mode", engine)
            self.selection.return_value = selected
            system = self.turn(question)
            self.assertIn(chat.models.MODEL_IDS[engine], system)
            self.assertIn("Reply chat", system)
            self.assertIn("compact Orb", system)
            self.assertIn(f"{MARKER} — {label}", system)
            self.assertNotIn("PRIVATE", system)
        self.assertEqual(self.selection.call_count, 3)
        self.assertNotIn(MARKER, str(self.store.rows()))

    def test_compact_chat_does_not_inherit_the_last_selected_point(self):
        self.assertTrue(self.prefs.configure(chat_context=True))
        self.status.return_value = {"galaxy_open": False}
        self.assertIn("The Orb is in compact view", self.turn("What do you see here?"))
        self.selection.assert_not_called()

    def test_managed_bolt_uses_the_same_live_selection(self):
        self.assertTrue(self.prefs.configure(chat_context=True))
        self.lease.side_effect = lambda *_: nullcontext(chat.warm.Turn(chat.bolt, "bolt"))
        with patch.object(chat.bolt, "generate", self.engine.generate):
            system = self.turn("How does that part work?")
        self.assertTrue(self.engine.generate.call_args.kwargs["resident"])
        self.assertIn(f"{MARKER} — Review", system)
        self.assertIn("weigh a proposal", system)

    def test_sample_after_automatic_fallback_excludes_own_reply_and_past_work(self):
        chat.activity.emit("prediction", "missed", ref=8675309)
        self.assertTrue(self.prefs.configure(chat_context=True))

        def fallback(*_):
            self.selection.assert_not_called()
            self.selection.return_value = "business"
            chat.activity.emit("business", "simulating", focus="simulation")
            return nullcontext(chat.warm.Turn(self.engine, "bolt"))

        self.lease.side_effect = fallback
        system = self.turn("Think deeply about this one.")
        self.assertEqual(self.lease.call_args.args[0], "flash")
        self.assertIn(chat.models.MODEL_IDS["bolt"], system)
        self.assertIn(f"{MARKER} — Business", system)
        self.assertIn("Business — Running a simulation (Paper portfolio)", system)
        self.assertNotIn("Reply —", system)
        self.assertNotIn("8675309", system)
        self.assertNotIn("Missed", system)

    def test_settings_are_checked_per_send_and_extra_is_not_consent(self):
        with patch.object(chat.activity, "read", side_effect=AssertionError("context disabled")):
            for settings in (
                {},
                {"context": True, "chat_context": False},
                {"chat_context": True, "muted": True},
                {"muted": False, "snoozed_until": time.time() + 120},
            ):
                self.assertTrue(self.prefs.configure(**settings))
                self.assertNotIn(MARKER, self.turn("What's different here?", {"goal": "Compare options"}))
            self.selection.assert_not_called()
        self.assertTrue(self.prefs.configure(snoozed_until=0))
        self.assertIn(MARKER, self.turn("What about this?"))
        self.assertTrue(self.prefs.configure(chat_context=False))
        self.assertNotIn(MARKER, self.turn("And here?"))
        self.selection.assert_called_once()

    def test_unavailable_preferences_or_renderer_never_replay_a_point(self):
        self.assertTrue(self.prefs.configure(chat_context=True))
        self.assertIn(f"{MARKER} — Review", self.turn("Why would that matter?"))
        self.selection.side_effect = OSError("PRIVATE")
        system = self.turn("And now?")
        self.assertIn(f"{MARKER} — none verified", system)
        self.assertNotIn("PRIVATE", system)
        (self.store.file.parent / initiative.DIRECTORY / initiative.FILENAME).write_text("corrupt")
        self.assertNotIn(MARKER, self.turn("What happens here?"))
        self.assertEqual(self.selection.call_count, 2)

    def test_tool_question_and_structured_turns_are_independent(self):
        self.assertTrue(self.prefs.configure(chat_context=True))
        with patch.object(notice, "grounding", side_effect=AssertionError("unrelated prompt")):
            chat._prompt(chat.companion.BUBBLE + "Inspect the app", None, {"orb_visit_app": {}}, [])
            self.turn("Which one?", {"question": "blocked"})
            self.turn("I keep losing my notes between calls.")
            self.assertEqual(self.engine.generate.call_args.kwargs["response_format"], chat.direction.FORMAT)
        self.selection.assert_not_called()

    def test_fixed_vocabulary_bounds_the_grounding_even_with_all_lanes_active(self):
        self.assertTrue(self.prefs.configure(chat_context=True))
        self.selection.return_value = "PRIVATE"
        for lane in chat.activity.LANES:
            chat.activity.emit(lane, "comparing", ref=897654, focus="atom_conflict")
        rows = [dict(row, label="PRIVATE", detail="PRIVATE", message="PRIVATE") for row in chat.activity.read()]
        with patch.object(chat.activity, "read", return_value=rows):
            note = notice.grounding(self.store.file.parent, self.root / "status")
        self.assertIn(f"{MARKER} — none verified", note)
        self.assertNotIn("PRIVATE", note)
        self.assertNotIn("897654", note)
        self.assertNotIn("Reply —", note)
        self.assertEqual(note.count("Comparing evidence"), 5)
        self.assertLess(len(note), 700)


if __name__ == "__main__":
    unittest.main(verbosity=2)
