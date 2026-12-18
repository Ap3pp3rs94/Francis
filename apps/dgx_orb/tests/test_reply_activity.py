"""Reply activity uses fixed local phases independently of the user-visible stream."""

from contextlib import nullcontext
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_bolt_tools as tools


class ReplyActivity(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        for obj, name, local in (
            (chat, "STOP", "stop"),
            (chat, "HERE", "app"),
            (chat.activity, "ROOT", "activity"),
            (chat.business, "ROOT", "operations"),
            (chat.judgment, "STOP", "stop"),
            (chat.models, "STATE_DIR", "settings"),
        ):
            self.enterContext(patch.object(obj, name, root / local))
        self.enterContext(patch.object(chat, "_prompt", return_value=[{"content": "PRIVATE history"}]))
        self.emit = self.enterContext(patch.object(chat.activity, "emit", wraps=chat.activity.emit))
        self.prepare = self.enterContext(patch.object(chat.warm, "prepare"))
        self.engine = Mock()
        self.engine.generate.return_value = {
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "PRIVATE answer"}}]
        }
        self.lease = self.enterContext(
            patch.object(chat.warm, "lease", side_effect=lambda *_: nullcontext(chat.warm.Turn(self.engine, "bolt")))
        )
        self.bridge = MagicMock()
        self.enterContext(patch.object(tools, "Bridge", return_value=nullcontext(self.bridge)))
        self.web = self.enterContext(patch.object(chat.public_web, "answer", return_value="PRIVATE site"))
        self.enterContext(patch.object(chat.business.atom, "check", side_effect=OSError("PRIVATE failure")))

    def turn(self, text="Compare the PRIVATE options.", extra=None):
        return chat.respond(
            chat.companion.BUBBLE + text, extra, [("PRIVATE history", "old reply")], lambda _: None, keep_warm=True
        )

    def phases(self):
        events = [c for c in self.emit.call_args_list if c.args[0] == "reply"]
        self.assertNotIn("PRIVATE", str(events))
        self.assertTrue(all(set(c.kwargs) == {"engine"} for c in events))
        return [c.args[1] for c in events]

    def test_actual_engine_after_automatic_fallback_and_private_reply(self):
        def generate(*args, **kwargs):
            now = chat.activity.read()[0]
            self.assertEqual((now["phase"], now["engine"], now["live"]), ("thinking", "bolt", True))
            return self.engine.generate.return_value

        self.engine.generate.side_effect = generate
        answer = self.turn(extra={"question": "PRIVATE"})
        self.assertEqual(answer["text"], "PRIVATE answer")
        self.assertEqual(self.phases(), ["reading", "choosing", "preparing", "thinking", "answering", "complete"])
        self.assertEqual(self.emit.call_args_list[2].kwargs["engine"], "qwen")
        self.assertEqual(self.emit.call_args.kwargs["engine"], "bolt")
        self.assertNotIn("PRIVATE", (chat.activity.ROOT / "reply.json").read_text())

    def test_goal_and_reconsideration_are_visible_even_if_output_fails(self):
        for command, phase in (("/goal new", "planning"), ("/goal rethink", "rethinking")):
            self.emit.reset_mock()
            self.turn(command)
            self.assertIn(phase, self.phases())
            self.assertEqual(self.phases()[-1], "discarded")

    def test_local_commands_use_no_generation(self):
        for text, expected in (
            ("/model", ["reading", "complete"]),
            ("/model qwen", ["reading", "preparing", "complete"]),
            ("/judgment help", ["reading", "complete"]),
            ("/paper new PRIVATE 10", ["reading", "simulating", "complete"]),
            ("/business", ["reading", "complete"]),
        ):
            self.emit.reset_mock()
            self.turn(text)
            self.assertEqual(self.phases(), expected)
        self.prepare.assert_called_once_with("qwen")
        self.lease.assert_not_called()
        self.web.assert_not_called()

    def test_challenge_draft_and_public_reference_have_separate_phases(self):
        for text, phase in (
            ("/challenge PRIVATE example", "challenging"),
            ("/venture new PRIVATE example", "drafting"),
        ):
            self.emit.reset_mock()
            self.turn(text)
            self.assertIn(phase, self.phases())
            self.assertNotIn("using_tool", self.phases())
        with patch.object(chat.public_web, "intent", return_value=("wiki", "PRIVATE query")):
            self.emit.reset_mock()
            self.turn()
            self.assertEqual(self.phases(), ["reading", "using_tool", "complete"])
        with patch.object(chat.public_web, "intent", return_value=("private", "PRIVATE query")):
            self.emit.reset_mock()
            self.turn()
            self.assertEqual(self.phases(), ["reading", "complete"])

    def test_unverified_tool_is_not_retried_or_marked_complete(self):
        name = "orb_explore_dgx"
        self.bridge.specs = {name: dict(description="PRIVATE", inputSchema={})}
        self.bridge.call.side_effect = OSError("PRIVATE")
        call = dict(type="function", function=dict(name=name, arguments=json.dumps({"text": "PRIVATE"})))
        self.engine.generate.return_value = dict(
            choices=[dict(finish_reason="tool_calls", message=dict(role="assistant", tool_calls=[call]))]
        )
        self.turn("List installed applications")
        self.assertEqual(self.phases()[-2:], ["using_tool", "unavailable"])
        self.bridge.call.assert_called_once()
        self.assertNotIn(name, str(self.emit.call_args_list))

    def test_busy_stop_setup_and_unhandled_failures_end_the_turn(self):
        self.engine.generate.side_effect = chat.bolt.RateLimited("PRIVATE")
        self.assertEqual(self.turn()["status"], "rate_limited")
        self.assertEqual(self.phases()[-1], "unavailable")
        self.engine.generate.side_effect = ValueError("PRIVATE")
        with self.assertRaises(ValueError):
            self.turn()
        self.assertEqual(self.phases()[-1], "unavailable")
        self.lease.side_effect = chat.models.PrivateUnavailable("PRIVATE")
        self.turn()
        self.assertEqual(self.phases()[-1], "unavailable")
        chat.STOP.touch()
        with self.assertRaises(ValueError):
            self.turn()
        self.assertEqual(self.phases()[-1], "cancelled")

    def test_map_error_does_not_change_the_reply(self):
        self.emit.side_effect = OSError("missing map")
        self.assertEqual(self.turn()["text"], "PRIVATE answer")
        self.engine.generate.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
