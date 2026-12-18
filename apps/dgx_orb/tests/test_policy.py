"""Run without network, current settings, models or real actions."""

import sys
import tempfile
import unittest
import json
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_models as m
import francis_bolt_chat as chat
import francis_bolt_tools as tools


class Policy(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(m, "STATE_DIR", root / "model"))
        self.enterContext(patch.object(chat, "STOP", root / "stop"))
        self.mem = self.enterContext(patch.object(m.bolt, "available", return_value=96000))
        self.resident = self.enterContext(patch.object(m, "_resident_bolt", return_value=False))
        self.shared = self.enterContext(
            patch.object(m.bolt, "generate", side_effect=AssertionError("unexpected shared load"))
        )
        self.worker = self.enterContext(patch.object(m, "PrivateModel"))
        self.engine = self.worker.return_value.__enter__.return_value
        self.bridge = self.enterContext(patch.object(tools, "Bridge"))
        self.enterContext(
            patch.object(
                chat.adapter,
                "prepare_turn",
                side_effect=lambda text, info, *_: dict(
                    api_text=json.dumps(info) + chat.companion._SPLIT + chat.companion.bubble_body(text)
                ),
            )
        )

    def turn(self, body, history=None):
        return chat.respond(chat.companion.BUBBLE + body, None, history or [], lambda x: None)

    def reply(self, key):
        return {
            "model": m.MODEL_IDS[key],
            "choices": [dict(message=dict(role="assistant", content="Verified text."), finish_reason="stop")],
        }

    def test_routing(self):
        for body, key in [
            ("hello", "bolt"),
            ("Move to the top", "bolt"),
            ("Analyze my plan", "qwen"),
            ("debug this error", "qwen"),
            ("Look at Calculator then explain the layout", "qwen"),
            ("Reason through my options", "flash"),
            ("a" * 2200, "flash"),
            ("a" * 500, "qwen"),
        ]:
            c = m.choose(body, chat.permitted(body))
            self.assertEqual(c.key, key, body)
            self.assertTrue(c.automatic)

    def test_auto_memory(self):
        for remaining, key in [(88064, "flash"), (88063, "qwen"), (40960, "qwen"), (40959, "bolt")]:
            self.mem.return_value = remaining
            self.assertEqual(m.choose("Think deeply about this", set()).key, key)

    def test_manual_low_memory_never_substitutes(self):
        m.command("/model flash")
        self.mem.return_value = 65000
        self.assertIn("memory", self.turn("Move to the top")["text"])
        self.worker.assert_not_called()
        self.bridge.assert_not_called()
        self.assertEqual(m.read("mode"), "flash")

    def test_status_tracks_real_choices_and_ignores_command_history(self):
        for body, key in [("Hi", "bolt"), ("Analyze the design", "qwen"), ("Deep research on clouds", "flash")]:
            self.engine.generate.return_value = self.reply(key)
            out = self.turn(body, [("Use Flash Next", "old selection"), ("Hi", "Old answer")])
            self.assertEqual(out["text"], "Verified text.")
            self.assertEqual(m.read("last"), key)
            self.assertEqual(m.read("mode"), "auto")
            messages = self.engine.generate.call_args.args[0]
            self.assertIn(m.MODEL_IDS[key], messages[0]["content"])
            self.assertNotIn("old selection", str(messages))
            self.assertIn("Old answer", str(messages))
            self.assertEqual(self.worker.call_args.args[0], key)

    def test_override_before_auto(self):
        for name in ("qwen", "bolt", "flash"):
            self.turn("/model " + name)
            self.assertEqual(m.choose("think deeply", set()).key, name)
            self.assertEqual(m.choose("hello", set()).key, name)
        self.turn("/model auto")
        self.assertEqual(m.choose("hello", set()).key, "bolt")

    def test_reuse_ready_bolt_only(self):
        self.resident.return_value = True
        self.shared.side_effect = None
        self.shared.return_value = self.reply("bolt")
        self.assertEqual(self.turn("hello")["text"], "Verified text.")
        self.assertTrue(self.shared.call_args.kwargs["resident"])
        self.worker.assert_not_called()

    def test_switch_does_not_start_inference(self):
        self.turn("Francis, switch to Flash Next")
        self.worker.assert_not_called()
        self.resident.assert_not_called()
        self.assertEqual(m.read("mode"), "flash")

    def test_preflight_failure(self):
        self.worker.return_value.__enter__.side_effect = m.PrivateUnavailable("Fixture.")
        self.assertIn("Fixture", self.turn("Move to the bottom")["text"])
        self.bridge.assert_not_called()
        self.shared.assert_not_called()
        self.assertIsNone(m.read("last"))

    def test_after_dispatch_never_repeat(self):
        self.turn("/model qwen")
        bridge = self.bridge.return_value.__enter__.return_value
        bridge.specs = {"orb_explore_dgx": {"description": "fixture", "inputSchema": {}}}
        bridge.call.return_value = {"status": "ok"}
        call = dict(type="function", function=dict(name="orb_explore_dgx", arguments="{}"))
        chunk = dict(choices=[dict(finish_reason="tool_calls", message=dict(role="assistant", tool_calls=[call]))])
        self.engine.generate.side_effect = [chunk, m.PrivateUnavailable("Offline.")]
        response = self.turn("List installed applications")
        self.assertIn("I stopped", response["text"])
        self.worker.assert_called_once()
        bridge.call.assert_called_once()
        self.assertEqual(self.engine.generate.call_count, 2)
        self.assertIsNone(m.read("last"))

    def test_cannot_replay_or_infer_from_corrupt_preferences(self):
        m.command("/model qwen")
        (m.STATE_DIR / "mode").write_text("unknown")
        self.assertIn("reset", self.turn("Hi")["text"])
        self.worker.assert_not_called()
        self.turn("/model auto")
        self.assertEqual(m.read("mode"), "auto")

    def test_stop(self):
        chat.STOP.touch()
        with self.assertRaises(ValueError):
            self.turn("/model qwen")
        self.assertEqual(m.read("mode"), "auto")


if __name__ == "__main__":
    unittest.main(verbosity=2)
