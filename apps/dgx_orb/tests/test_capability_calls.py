"""Observe genuine call boundaries with a temporary feed, fake engine and stubbed desktop."""

from contextlib import nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_bolt_tools as tools
import francis_capabilities as caps
import francis_practice_worker as practice


_TOOL = "orb_explore_dgx"
_DONE = dict(choices=[dict(finish_reason="stop", message=dict(role="assistant", content="Finished."))])


class CallBoundaries(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for obj, key, name in (
            (chat, "STOP", "stop"),
            (chat, "HERE", "app"),
            (chat.activity, "ROOT", "activity"),
            (chat.business, "ROOT", "operations"),
            (chat.judgment, "STOP", "stop"),
            (chat.models, "STATE_DIR", "models"),
            (practice.state, "ROOT", "journal"),
            (chat.routes, "CHAT", "messages.sqlite3"),
        ):
            self.enterContext(patch.object(obj, key, self.root / name))
        self.enterContext(patch.object(chat, "_prompt", side_effect=lambda *a, **kw: [dict(content="sample")]))
        self.seen = []
        self.engine = Mock()
        self.bridge = Mock(spec=["specs", "call"])
        self.bridge.specs = {_TOOL: dict(description="Inspect", inputSchema={})}
        self.enterContext(patch.object(tools, "Bridge", return_value=nullcontext(self.bridge)))
        self.enterContext(
            patch.object(
                chat.warm,
                "lease",
                side_effect=lambda *_: nullcontext(chat.warm.Turn(self.engine, "qwen")),
            )
        )
        self.enterContext(patch.object(chat.models, "choose", return_value=chat.models.Choice("qwen", True)))
        self.enterContext(patch.object(chat.continuity, "recall", side_effect=self.observe([])))
        self.enterContext(patch.object(chat.public_web, "answer", side_effect=self.observe("Example.")))

    def observe(self, *results):
        outputs = iter(results)

        def call(*args, **kwargs):
            self.seen.append(caps.read())
            result = results[0] if len(results) == 1 else next(outputs)
            if isinstance(result, Exception):
                raise result
            return result

        return call

    def turn(self, body="Compare two examples."):
        return chat.respond(chat.companion.BUBBLE + body, None, [], lambda _: None, keep_warm=True)

    def tearDown(self):
        self.assertEqual(caps.read(), ())
        self.assertFalse(list(chat.activity.ROOT.glob("cap-*")))

    def test_only_during_generation_and_clears_on_exception(self):
        self.engine.generate.side_effect = self.observe(_DONE)
        self.assertEqual(self.turn()["text"], "Finished.")
        self.assertEqual(self.seen, [("local.recall",), ("local.inference",)])
        self.assertFalse(caps.read())
        self.seen.clear()
        self.engine.generate.side_effect = self.observe(ValueError("Interrupted"))
        with self.assertRaisesRegex(ValueError, "Interrupted"):
            self.turn()
        self.assertEqual(self.seen, [("local.recall",), ("local.inference",)])

    def test_exact_tool_only_inside_bridge_and_cleanup_on_failure(self):
        request = dict(type="function", function=dict(name=_TOOL, arguments="{}"))
        start = dict(
            choices=[
                dict(
                    finish_reason="tool_calls",
                    message=dict(role="assistant", tool_calls=[request]),
                )
            ]
        )
        for failure in (False, True):
            with self.subTest(failure=failure):
                self.seen.clear()
                self.bridge.call.reset_mock()
                self.bridge.call.side_effect = self.observe(OSError("Stopped") if failure else {"status": "ok"})
                self.engine.generate.side_effect = self.observe(start, _DONE)
                result = self.turn("List installed applications")
                expected = [
                    ("local.recall",),
                    ("local.inference",),
                    ("local." + _TOOL,),
                ]
                if not failure:
                    expected.append(("local.inference",))
                self.assertEqual(self.seen, expected)
                self.bridge.call.assert_called_once()
                self.assertEqual(self.bridge.call.call_args.args[0], _TOOL)
                self.assertEqual(
                    result["orb_tools_completed"],
                    [] if failure else [chat.PREFIX + _TOOL],
                )
                self.assertFalse(caps.read())

    def test_browser_lookup_and_private_decline_have_distinct_signals(self):
        for kind, active in (
            ("wiki", ("local.public_lookup",)),
            ("open", ("local.browser_open",)),
            ("private", ()),
        ):
            self.seen.clear()
            with patch.object(chat.public_web, "intent", return_value=(kind, "example")):
                self.turn()
            self.assertEqual(self.seen, [("local.recall",), active])
            self.assertFalse(caps.read())
        self.engine.generate.assert_not_called()
        self.bridge.call.assert_not_called()

    def test_nightly_batch_interrupt_removes_capability_and_lane(self):
        with (
            patch.object(practice.nightly, "current", return_value={"topic": "evidence", "scores": {"qwen": {}}}),
            patch.object(practice, "_current", return_value=True),
            patch.object(practice.signal, "signal"),
            patch.object(practice.pm, "PrivateModel", return_value=nullcontext(Mock())),
            patch.object(practice, "_test", side_effect=self.observe(InterruptedError())),
            self.assertRaises(InterruptedError),
        ):
            practice._batch("qwen", "base", recurring=True)
        self.assertEqual(self.seen, [("lesson.study.evidence", "local.nightly")])
        self.assertFalse(any(r["live"] for r in chat.activity.read()))

    def test_report_marker_only_for_the_actual_insert(self):
        inbox = practice.OrbMessages(self.root / "runtime")
        append = inbox._append

        def capture(*args):
            self.seen.append(caps.read())
            return append(*args)

        with (
            patch.object(practice.state.sources, "CHAT", inbox.file),
            patch.object(practice, "OrbMessages", return_value=inbox),
            patch.object(inbox, "_append", side_effect=capture),
            patch.object(practice.nightly, "report", return_value="Sample report."),
            patch.object(practice, "_enabled", return_value=True),
            patch.object(practice, "_allowed", return_value=True),
            patch.object(practice.watcher, "_available", return_value=True),
            patch.object(practice, "due", return_value="report"),
        ):
            self.assertTrue(practice._post({"topic": "numbers"}))
            self.assertFalse(caps.read())
            self.assertTrue(practice._post({"topic": "numbers"}))
        self.assertEqual(self.seen, [("local.post_report",)])


if __name__ == "__main__":
    unittest.main()
