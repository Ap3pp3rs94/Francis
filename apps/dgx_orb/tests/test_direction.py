"""Exercise aim creation and lifecycle with temporary messages and a fake local model."""

from contextlib import nullcontext
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_bolt_tools as tools
import francis_direction as d
import francis_models as m
from orb_message_store import OrbMessages

PROBLEM = "Every time I switch windows, the Orb covers the line I’m reading. I keep losing my place."
FIELDS = dict(
    aim="keep the line visible",
    reason="Window changes break your focus.",
    first="try the other corner",
    success="the line stays visible through three switches",
)
RAW = json.dumps(FIELDS)
AIM = d.render(RAW)


class Direction(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(m, "STATE_DIR", self.root / "state"))
        self.enterContext(patch.object(chat, "HERE", self.root))
        self.enterContext(patch.object(chat, "STOP", self.root / "stop"))
        for obj, name in [
            (tools, "Bridge"),
            (chat.public_web, "answer"),
            (m, "PrivateModel"),
            (m, "_resident_bolt"),
            (m.bolt, "generate"),
        ]:
            self.enterContext(patch.object(obj, name, side_effect=AssertionError(name)))
        self.lease = self.enterContext(patch.object(chat.warm, "lease"))
        self.enterContext(patch.object(chat.warm, "prepare", side_effect=AssertionError("unexpected prediction")))
        mot = Mock()
        mot.read_live_status.return_value = {}
        self.enterContext(
            patch.object(
                chat.adapter,
                "_sibling",
                side_effect={"francis_companion": chat.companion, "orb_bubble_motion": mot}.__getitem__,
            )
        )
        self.store = OrbMessages(self.root / "runtime")
        self.engine = Mock()
        self.answer(RAW)
        self.lease.side_effect = lambda key, *_: nullcontext(chat.warm.Turn(self.engine, key))

    def answer(self, output):
        self.engine.generate.return_value = dict(
            choices=[dict(finish_reason="stop", message=dict(role="assistant", content=output))]
        )

    def pair(self, q, a):
        self.store.settle(self.store.post_human(q)["id"], reply=a)

    def reply(self, body, extra=None, stale=()):
        item = self.store.post_human(body)
        result = chat.respond(
            chat.companion.BUBBLE + body, extra, list(stale), lambda _: None, input_id=item["input_id"], keep_warm=True
        )
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["orb_tools_completed"], [])
        self.store.settle(item["id"], reply=result["text"])
        return result["text"]

    def test_nothing_assigned_and_no_prefs(self):
        self.assertEqual(self.reply("What are you trying to accomplish?"), AIM)
        self.assertIn("do not need an assigned task", self.engine.generate.call_args.args[0][0]["content"])
        self.assertEqual(self.reply("/goal"), AIM)
        self.engine.generate.assert_called_once()

    def test_noticing_friction_can_form_goal_without_a_goal_command(self):
        self.assertEqual(self.reply(PROBLEM), AIM)
        self.assertEqual(m.read("last"), "qwen")
        self.assertEqual(self.engine.generate.call_args.kwargs["response_format"], d.FORMAT)
        self.assertNotIn("tools", self.engine.generate.call_args.kwargs)
        self.assertIn("Infer a useful goal", self.engine.generate.call_args.args[0][0]["content"])
        self.assertTrue(AIM.startswith("My aim is to keep the line visible."))
        self.assertIn("First, I’d try", AIM)
        self.assertIn("I’ll know it’s working when", AIM)

    def test_unexpected_opportunity_can_be_offered_by_the_model(self):
        self.answer(AIM)
        self.reply("It takes four different panes to see the whole paragraph.")
        self.assertNotIn("response_format", self.engine.generate.call_args.kwargs)
        self.assertIn(d.OPTION, self.engine.generate.call_args.args[0][0]["content"])
        self.assertEqual(self.reply("/goal"), AIM)

    def test_shared_owner_direction_takes_precedence(self):
        cue = dict(goal="Keep the center clear.")
        before = dict(cue)
        self.assertEqual(self.reply("/goal new", cue), AIM)
        system = self.engine.generate.call_args.args[0][0]["content"]
        self.assertIn("Support the owner’s saved goal", system)
        self.assertIn("Keep the center clear.", system)
        self.assertEqual(cue, before)
        self.assertEqual(self.reply("/goal clear"), d.CLEARED)
        self.assertEqual(self.reply("/goal"), d.EMPTY)
        self.assertFalse((m.STATE_DIR / "goal").exists())

    def test_user_override_wins_and_recall_survives_restart(self):
        m.command("/model bolt")
        self.reply("Choose your own goal.")
        self.assertEqual(m.read("last"), "bolt")
        for i in range(24):
            self.pair(f"Sample {i}", str(i))
        m.command("/model flash")
        self.store = OrbMessages(self.root / "runtime")
        self.assertEqual(self.reply("/goal"), AIM)
        self.assertEqual(self.reply("What’s your goal?"), AIM)
        self.engine.generate.assert_called_once()
        self.assertEqual(m.read("last"), "bolt")

    def test_user_constraint_survives_a_repeated_model_proposal(self):
        self.pair(PROBLEM, AIM)
        text = "Actually, keep the original size."
        revised = self.reply(text)
        self.assertIn(text, revised)
        self.assertEqual(self.reply("/goal"), revised)

    def test_correction_becomes_the_only_active_aim(self):
        self.pair(PROBLEM, AIM)
        self.answer(json.dumps(dict(FIELDS, aim="keep the full size")))
        changed = self.reply("Actually, I want to keep the original size.")
        self.assertIn("keep the full size", changed)
        self.assertEqual(self.reply("/goal"), changed)
        self.assertEqual(self.reply("/goal done"), d.FINISHED)
        self.assertEqual(self.reply("/goal"), d.EMPTY)
        self.engine.generate.assert_called_once()

    def test_recall_preserves_original_source_for_revision(self):
        self.pair(PROBLEM, AIM)
        self.assertEqual(self.reply("What are you trying to accomplish?"), AIM)
        self.reply("Actually, I want it to stay full sized.")
        msgs = self.engine.generate.call_args.args[0]
        self.assertEqual(sum(row["content"] == AIM for row in msgs), 1)
        self.assertIn(PROBLEM, str(msgs))

    def test_clear_retires_previous_goals_without_treating_them_as_instructions(self):
        self.pair("/goal new", AIM)
        self.pair("/goal rethink", AIM)
        self.reply("/goal clear")
        self.answer("Understood.")
        self.reply("What was the last topic?")
        messages = self.engine.generate.call_args.args[0]
        self.assertNotIn(AIM, [m["content"] for m in messages])
        self.assertNotIn("/goal", str(messages))

    def test_deleted_goal_cannot_be_revived_by_status_or_stale_ui(self):
        self.pair(PROBLEM, AIM)
        self.assertEqual(self.reply("/goal"), AIM)
        self.store.forget_exchange(self.store.history(query="Every time I switch windows"))
        self.assertEqual(self.reply("/goal", stale=[(PROBLEM, AIM)]), d.EMPTY)
        self.engine.generate.assert_not_called()

    def test_proposal_only_in_assistant_role_and_only_when_useful(self):
        self.pair(PROBLEM, AIM)
        for i in range(18):
            self.pair(f"Test data {i}", str(i))
        self.answer("Nothing else.")
        self.reply("How many players are on a baseball team?")
        self.assertNotIn(AIM, [m["content"] for m in self.engine.generate.call_args.args[0]])
        self.reply("Tell me more about your aim.")
        msgs = self.engine.generate.call_args.args[0]
        self.assertEqual([row["role"] for row in msgs if AIM in row["content"]], ["assistant"])
        self.assertNotIn("tools", self.engine.generate.call_args.kwargs)

    def test_invalid_result_does_not_replace_goal(self):
        self.pair(PROBLEM, AIM)
        self.answer('{"aim":"do something","tools":"pretend"}')
        self.assertEqual(self.reply("/goal rethink"), d.FAILED)
        self.assertEqual(self.reply("/goal"), AIM)

    def test_reject_invalid_fields_or_claims(self):
        for raw in (
            "[]",
            "not json",
            RAW.replace('"aim":', '"aim":"again", "aim":'),
            *(json.dumps(dict(FIELDS, first=v)) for v in ("I will send it", "<script>", "", None, "\n", "x" * 260)),
        ):
            self.assertEqual(d.render(raw), d.FAILED)

    def test_no_control_or_forced_goal_for_most_speech(self):
        for s in (
            "“/goal new”",
            "I keep losing track. Just listen.",
            "Why do I keep losing my place?",
            "Drop that goal?",
            "I keep losing my place. Reply with only one word.",
            "I want you to rewrite this example.",
            "Is the Orb covering my text?",
            "Good morning.",
        ):
            self.assertIsNone(d.command(s), s)
            self.assertIsNone(d.opportunity(s, True), s)

    def test_question_context_cannot_change_goal(self):
        self.pair(PROBLEM, AIM)
        self.answer("Understood.")
        self.assertEqual(self.reply("/goal clear", dict(question="blocked")), "Understood.")
        self.assertNotIn("response_format", self.engine.generate.call_args.kwargs)
        self.assertEqual(self.reply("/goal"), AIM)

    def test_model_can_repeat_sentence_stems_without_changing_fields(self):
        raw = json.dumps(
            dict(
                FIELDS,
                aim="I aim to keep the line visible.",
                first="I’d try the other corner.",
                success="I’ll know it’s working when the line stays visible through three switches.",
            )
        )
        self.assertEqual(d.render(raw), AIM)
        self.assertEqual(d.render(json.dumps(dict(FIELDS, first="I will send it"))), d.FAILED)

    def test_rethink_retains_need_instead_of_trivia(self):
        self.pair(PROBLEM, AIM)
        for i in range(23):
            self.pair(f"What is the capital of region {i}?", "Anytown.")
        self.reply("/goal rethink")
        msgs = self.engine.generate.call_args.args[0]
        self.assertIn(PROBLEM, str(msgs))
        self.assertIn(AIM, [m["content"] for m in msgs])
        self.assertNotIn("Anytown", str(msgs))

    def test_goal_fields_never_initiate_calls(self):
        self.engine.generate.return_value = dict(
            choices=[
                dict(finish_reason="tool_calls", message=dict(role="assistant", tool_calls=[dict(type="function")]))
            ]
        )
        with self.assertRaises(ValueError):
            self.reply("/goal new")
        self.engine.generate.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
