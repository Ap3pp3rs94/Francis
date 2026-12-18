"""Synthetic routing and prompt tests. No model, supervisor, desktop or profile access."""

from contextlib import nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import ANY, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_bolt_tools as tools
import francis_models as models
from orb_message_store import OrbMessages


DEEP = "Think deeply about Project Windlass."
ANALYSIS = "Compare the prototypes."
MOVE = "Move to the top of the screen."


class Flow(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(models, "STATE_DIR", self.root / "choice"))
        self.enterContext(patch.object(chat, "HERE", self.root))
        self.enterContext(patch.object(chat, "STOP", self.root / "STOP"))
        for obj, name in (
            (models, "_resident_bolt"),
            (models, "PrivateModel"),
            (models.bolt, "generate"),
            (models.bolt, "available"),
            (chat.public_web, "answer"),
            (tools, "Bridge"),
        ):
            self.enterContext(patch.object(obj, name, side_effect=AssertionError("Unexpected " + name)))
        self.prepare = self.enterContext(patch.object(chat.warm, "prepare"))
        self.lease = self.enterContext(patch.object(chat.warm, "lease"))
        # Keep the real prompt composer, substituting only the Orb telemetry source.
        motion = Mock()
        motion.read_live_status.return_value = {}
        siblings = {"francis_companion": chat.companion, "orb_bubble_motion": motion}
        self.enterContext(patch.object(chat.adapter, "_sibling", side_effect=siblings.__getitem__))
        self.engine = Mock()
        self.engine.generate.return_value = dict(
            choices=[
                dict(finish_reason="stop", message=dict(role="assistant", content="I chose the violet prototype."))
            ]
        )

    def turn(self, body, history=(), ident=None):
        return chat.respond(
            chat.companion.BUBBLE + body, None, list(history), progress=lambda _: None, input_id=ident, keep_warm=True
        )

    def use_model(self, key):
        worker = chat.warm.Turn(self.engine, key)
        self.lease.return_value = nullcontext(worker)
        return worker

    def test_identity_preserves_the_task_without_an_unsolicited_runtime_announcement(self):
        self.use_model("bolt")
        self.engine.generate.return_value["choices"][0]["message"]["content"] = (
            "I’m Francis. The Orb is how I appear on your desktop. "
            "I’m running locally on Nemotron Bolt 74B on the DGX Spark.\n\n"
            "Our next step is testing the latch. What do you need me to do?"
        )
        result = self.turn("Who are you and what is the Orb to you?")
        self.assertEqual(result["orb_tools_completed"], [])
        self.assertEqual(
            result["text"],
            "I’m Francis. The Orb is how I appear on your desktop.\n\nOur next step is testing the latch.",
        )

    def test_local_runtime_is_bound_to_actual_engine_and_never_excuses_unsupported_actions(self):
        for key in ("bolt", "qwen", "flash"):
            choice = models.Choice(key, True)
            runtime = f"I am running locally on {choice.label}."
            self.assertIn(choice.label, chat._plain(runtime, [], "Which engine?", choice))
            for claim in (
                "I'm running a test.",
                "I'm running locally on a different engine.",
                runtime[:-1] + " and launched the job.",
                runtime + " I sent the file.",
                "I moved the Orb. " + runtime,
            ):
                self.assertIn("confirmed action", chat._plain(claim, [], "Who are you?", choice))

    def test_short_continuation_recovers_task_depth_across_commands_and_followups(self):
        for task, key in ((DEEP, "flash"), (ANALYSIS, "qwen")):
            history = [
                (task, "My answer."),
                ("/model bolt", "Selected."),
                ("Why?", "My reasons."),
                ("Francis, switch to auto", "Done."),
            ]
            for text in ("Go on.", "Francis, tell me more.", "What about the second one?"):
                with self.subTest(task=task, text=text):
                    self.assertEqual(models._intent(text, set(), history), key)

    def test_new_topic_action_or_explicit_depth_takes_precedence(self):
        prior = [(DEEP, "My analysis.")]
        self.assertEqual(models._intent("Hello!", set(), prior), "bolt")
        self.assertEqual(models._intent("Explain why it broke.", set(), prior), "qwen")
        self.assertEqual(models._intent("Continue with a deep dive.", set(), [(ANALYSIS, "A")]), "flash")
        self.assertEqual(models._intent("Continue", {"orb_move"}, prior), "bolt")
        self.assertEqual(models._intent("Why?", set(), prior + [("My lamp is blue.", DEEP)]), "bolt")
        self.assertEqual(models._intent("Go on", set(), prior + [("Why?", "A")] * 4), "bolt")

    def test_predict_only_compatible_automatic_alternatives(self):
        for key, body, expected in (
            ("bolt", "Hi", None),
            ("bolt", "Can we work on this?", "qwen"),
            ("bolt", "a" * 48, "qwen"),
            ("bolt", MOVE, None),
            ("qwen", ANALYSIS, "bolt"),
            ("flash", DEEP, None),
        ):
            with self.subTest(model=key, body=body):
                self.assertEqual(models.predict(models.Choice(key, True), body, chat.permitted(body)), expected)
                self.assertIsNone(models.predict(models.Choice(key, False), body, set()))
        self.assertIsNone(models.predict(models.Choice("bolt", True), "Help", {"orb_move"}))
        self.lease.assert_not_called()
        self.prepare.assert_not_called()

    def test_pool_defers_memory_check_and_manual_selection_always_wins(self):
        for key in ("bolt", "qwen", "flash"):
            models.command("/model " + key)
            for body in ("Hi", ANALYSIS, DEEP, "Continue"):
                self.assertEqual(models.choose(body, set(), [(DEEP, "A")], pool=True), models.Choice(key, False))
        models.command("/model auto")
        for body, key in (("Hi", "bolt"), (ANALYSIS, "qwen"), ("Continue", "flash")):
            self.assertEqual(models.choose(body, set(), [(DEEP, "A")], pool=True), models.Choice(key, True))
        models.bolt.available.assert_not_called()

    def test_commands_prepare_without_generating_or_changing_last_reply(self):
        models.remember("qwen")
        self.turn("/model flash")
        self.prepare.assert_called_once_with("flash")
        self.assertEqual(models.read("mode"), "flash")
        for body in ("/model", "/model unknown"):
            self.turn(body)
        self.assertEqual(self.prepare.call_count, 1)
        self.turn("/model auto")
        self.prepare.assert_called_with("bolt")
        self.assertEqual(models.read("last"), "qwen")
        self.lease.assert_not_called()
        self.engine.generate.assert_not_called()

    def test_all_models_get_one_identity_and_the_same_chronological_store_history(self):
        store = OrbMessages(self.root / "runtime")
        records = [
            ("Call the project Windlass.", "I’ll use Windlass."),
            ("Correction, call it Windlass Two.", "I’ll use Windlass Two."),
        ]
        records += [(f"Batch {i}", f"Checked {i}.") for i in range(6)]
        for q, a in [*records, ("/model flash", "Control response.")]:
            item = store.post_human(q)
            store.settle(item["id"], reply=a)
        body = "What name did we settle on?"
        current = store.post_human(body)
        expected = [
            dict(role=role, content=text) for pair in records for role, text in zip(("user", "assistant"), pair)
        ]
        expected.append(dict(role="user", content=body))
        identity = chat.continuity.IDENTITY
        self.assertIn("Address the person here directly", identity)
        for phrase in ("You are Francis", "Orb", "first person", "model change", "latest corrections"):
            self.assertIn(phrase, identity)
        for key in ("bolt", "qwen", "flash"):
            with self.subTest(model=key):
                models.command("/model " + key)
                worker = self.use_model(key)
                result = self.turn(body, [("Stale UI question", "Deleted reply")], current["input_id"])
                self.assertEqual(result["status"], "complete")
                self.assertTrue(worker.verified)
                self.lease.assert_called_with(key, False, ANY, None)
                messages = self.engine.generate.call_args.args[0]
                self.assertEqual(messages[0]["role"], "system")
                system = messages[0]["content"]
                self.assertTrue(system.startswith(identity))
                self.assertIn(models.LABEL[key], system)
                self.assertIn(models.MODEL_IDS[key], system)
                self.assertNotIn("Windlass", system)
                self.assertEqual(messages[1:], expected)
                self.assertEqual(models.read("last"), key)
        self.assertEqual(self.engine.generate.call_count, 3)

    def test_history_can_inform_routing_but_never_grant_old_tools(self):
        self.assertIn("orb_move", chat.permitted(MOVE))
        prior = [(MOVE + " Then think deeply about the layout.", "Previous reply."), ("/model qwen", "Old override.")]
        self.use_model("flash")
        result = self.turn("Do that.", prior)
        self.lease.assert_called_once_with("flash", True, ANY, None)
        tools.Bridge.assert_not_called()
        self.assertNotIn("tools", self.engine.generate.call_args.kwargs)
        self.assertEqual(result["orb_tools_completed"], [])
        messages = self.engine.generate.call_args.args[0]
        self.assertEqual([m["content"] for m in messages[1:]], [*prior[0], "Do that."])

    def test_auto_records_actual_leased_model_after_memory_fallback(self):
        self.use_model("bolt")
        self.turn(ANALYSIS)
        self.lease.assert_called_once_with("qwen", True, ANY, "bolt")
        system = self.engine.generate.call_args.args[0][0]["content"]
        self.assertIn(models.LABEL["bolt"], system)
        self.assertNotIn(models.LABEL["qwen"], system)
        self.assertEqual(models.read("last"), "bolt")
        self.assertEqual(models.read("mode"), "auto")

    def test_unverified_generation_is_not_recorded_or_retried(self):
        worker = self.use_model("qwen")
        self.engine.generate.side_effect = models.PrivateUnavailable("Generation unavailable.")
        result = self.turn(ANALYSIS)
        self.assertIn("Generation unavailable", result["text"])
        self.assertFalse(worker.verified)
        self.lease.assert_called_once()
        self.engine.generate.assert_called_once()
        self.assertIsNone(models.read("last"))

    def test_manual_failure_keeps_choice_and_does_not_try_another_model(self):
        models.command("/model flash")
        self.lease.side_effect = models.PrivateUnavailable("Insufficient memory.")
        response = self.turn(MOVE)
        self.lease.assert_called_once_with("flash", False, ANY, None)
        self.assertIn("Insufficient memory", response["text"])
        self.assertEqual(models.read("mode"), "flash")
        self.assertIsNone(models.read("last"))
        self.engine.generate.assert_not_called()
        tools.Bridge.assert_not_called()


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("subprocess.", "socket.")) or event in ("os.system", "os.exec", "os.posix_spawn"):
            raise AssertionError("Unexpected external activity in flow test")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
