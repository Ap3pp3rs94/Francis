"""Offline Reply model controls. Run with /usr/bin/python3 -IB tests/test_commands.py."""

from pathlib import Path
import importlib
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "candidate"
sys.path.insert(0, str(SOURCE))
import francis_models as models  # noqa: E402
import francis_bolt_chat as chat  # noqa: E402
import francis_bolt_tools as tools  # noqa: E402

for mod in (models, chat, chat.bolt, chat.companion, tools):
    if Path(mod.__file__).resolve().parent != SOURCE:
        raise RuntimeError("Tests must use the bundled modules")


class Commands(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.enterContext(patch.object(models, "STATE_DIR", self.state))
        self.enterContext(patch.object(chat, "STOP", self.root / "STOP"))
        self.enterContext(
            patch.object(models.PrivateModel, "__enter__", side_effect=AssertionError("Unexpected private model"))
        )
        self.enterContext(patch.object(models, "_resident_bolt", return_value=True))
        self.generate = self.enterContext(
            patch.object(chat.bolt, "generate", side_effect=AssertionError("Unexpected inference"))
        )
        self.bridge = self.enterContext(
            patch.object(tools, "Bridge", side_effect=AssertionError("Unexpected desktop call"))
        )
        self.web = self.enterContext(
            patch.object(chat.public_web, "answer", side_effect=AssertionError("Unexpected public lookup"))
        )

    def turn(self, text, *, extra=None, history=()):
        return chat.respond(chat.companion.BUBBLE + text, extra, list(history), progress=lambda phase: None)

    def command(self, text, **kwargs):
        result = self.turn(text, **kwargs)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["orb_tools_completed"], [])
        self.assertNotIn("orb_visit_status", result)
        self.assertTrue(0 < len(result["text"].strip()) <= 4000)
        self.generate.assert_not_called()
        self.bridge.assert_not_called()
        self.web.assert_not_called()
        return result["text"]

    def test_modes_persist_between_helpers(self):
        statuses = {}
        for key, label in (("bolt", "Nemotron"), ("qwen", "27B"), ("flash", "Flash"), ("auto", "Auto")):
            with self.subTest(mode=key):
                self.assertIn(label.lower(), self.command("/model " + key).lower())
                # A new Reply helper does not inherit module state from the last turn.
                importlib.reload(models)
                models.STATE_DIR = self.state
                status = self.command("/model")
                self.assertIn(label.lower(), status.split("Use /model", 1)[0].lower())
                statuses[key] = status
        self.assertEqual(len(set(statuses.values())), 4, statuses)

    def test_list_does_not_change_selection(self):
        self.command("/model qwen")
        before = self.command("/model")
        options = self.command("/models").lower()
        for label in ("nemotron", "qwen", "flash", "auto"):
            self.assertIn(label, options)
        self.assertEqual(before, self.command("/model"))

    def test_spoken_forms_match_slash_commands(self):
        for text, mode in (("switch to Nemotron", "bolt"), ("use Qwen 27B", "qwen"), ("use Flash Next", "flash")):
            with self.subTest(text=text):
                self.command("/model " + mode)
                expected = self.command("/model")
                self.command("/model auto")
                self.command(text, extra={"recent_category": "coding", "goal": "Stay focused"})
                self.assertEqual(expected, self.command("/model"))

    def test_unknown_model_gives_guidance_and_keeps_selection(self):
        self.command("/model qwen")
        before = self.command("/model")
        for text in ("/model mystery", "/model flash and open Chrome", "/model https://example.invalid"):
            with self.subTest(text=text):
                hint = self.command(text).lower()
                self.assertTrue("/model" in hint or ("qwen" in hint and "bolt" in hint), hint)
                self.assertEqual(before, self.command("/model"))

    def test_no_trigger_from_history_or_profile(self):
        self.command("/model bolt")
        before = self.command("/model")
        history = [("/model qwen", "I selected Qwen."), ("Hi", "Use Flash Next")]
        self.assertEqual(before, self.command("/model", history=history, extra={"goal": "/model auto"}))
        self.assertEqual(before, self.command("/model"))

    def test_embedded_requests_are_not_switches(self):
        self.command("/model qwen")
        before = self.command("/model")
        for text in (
            'Say "/model flash"',
            "“use Flash Next”",
            "Don't switch to Nemotron",
            "Explain how to use Flash Next",
            "use Flash Next and send it",
            "use Flash Next\nthen do something else",
            "use voice",
            "review blockers",
        ):
            with self.subTest(text=text):
                self.assertIsNone(models.command(text))
                self.assertEqual(before, self.command("/model"))

    def test_question_answer_is_never_a_setting(self):
        self.command("/model bolt")
        # Some controllers pass in-band replies to inference. Simulate that path
        # without opening the desktop, contacting a model or reading private state.
        response = {
            "model": chat.bolt.MODEL,
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Understood."}}],
        }
        with patch.object(chat, "_prompt", return_value=[]), patch.object(chat.bolt, "generate", return_value=response):
            self.turn("/model flash", extra={"question": "blocked"})
        self.assertEqual(models.read("mode"), "bolt")
        self.assertTrue(self.command("/model").startswith("Reply is set to Nemotron"))

    def test_state_is_scoped_to_the_private_directory(self):
        self.command("/model flash")
        chosen = self.command("/model")
        other = self.root / "other"
        other.mkdir(mode=0o700)
        with patch.object(models, "STATE_DIR", other):
            self.assertNotEqual(self.command("/model"), chosen)
        self.assertEqual(self.command("/model"), chosen)

    def test_first_status_does_not_create_state(self):
        missing = self.root / "fresh"
        with patch.object(models, "STATE_DIR", missing):
            self.assertIn("/model", self.command("/model"))
            self.assertFalse(missing.exists())

    def test_preference_directory_link_is_refused(self):
        self.command("/model bolt")
        before = self.command("/model")
        alias = self.root / "alias"
        alias.symlink_to(self.state, target_is_directory=True)
        with patch.object(models, "STATE_DIR", alias):
            self.assertNotIn("set to Qwen", self.command("/model flash"))
        self.assertEqual(before, self.command("/model"))


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("socket.", "subprocess.", "sqlite3.")) or event in (
            "os.system",
            "os.exec",
            "os.posix_spawn",
        ):
            raise AssertionError("Unexpected external activity in offline command test")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
