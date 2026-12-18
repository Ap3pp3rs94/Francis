"""Offline Reply contract. Run with /usr/bin/python3 -IB tests/turns.py."""

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, MagicMock, patch

assert __debug__ and sys.flags.isolated and sys.dont_write_bytecode
assert not sys.argv[1:]
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "candidate"
sys.path.insert(0, str(SRC))
os.environ.clear()
os.environ.update(HOME="/nonexistent", PATH="/usr/bin:/bin", LANG="C.UTF-8")

# Only this fixed, isolated stdlib child can run. Fixture rows are data, never code.
CHILD = [
    "/usr/bin/python3",
    "-IBS",
    "-c",
    """
import json, sys
request = json.load(sys.stdin)
if request != json.loads(sys.argv[1]):
    raise SystemExit(17)
sys.stdout.write(sys.argv[2])
""",
]


def offline(event, args):
    if event == "subprocess.Popen":
        if args[0] != CHILD[0] or args[1][: len(CHILD)] != CHILD:
            raise AssertionError("Unexpected child")
    if event in (
        "socket.connect",
        "socket.getaddrinfo",
        "socket.sendto",
        "os.system",
        "os.posix_spawn",
        "sqlite3.connect",
    ):
        raise AssertionError("Unexpected I/O")
    if event == "open" and isinstance(args[0], (str, bytes)):
        if any(s in os.fsdecode(args[0]) for s in ("/.hermes/", "/runtime/")):
            raise AssertionError("Unexpected profile access")


sys.addaudithook(offline)
import francis_bolt_chat as chat  # noqa: E402
import francis_reply_stream as stream  # noqa: E402
import orb_message_surface as surface  # noqa: E402

assert all(Path(m.__file__).parent == SRC for m in (chat, chat.bolt, chat.adapter, chat.companion, stream, surface))
assert surface.receive is stream.receive

TURN = "a" * 32
OTHER = "b" * 32
QUESTION = "How do rainbows form?"
INVENTORY = "List installed applications"
TOOL = "orb_explore_dgx"
FULL = "mcp__orb_desktop__" + TOOL
LIMIT = dict(status="rate_limited", orb_tools_completed=[])
ACK = dict(type="accepted", session_id="francis-local", admission_id=TURN)
BUSY = dict(ACK, type="result", **LIMIT)
UNCERTAIN = "I stopped because I couldn’t verify the next step. Check the app before trying again."


def request_inventory():
    call = dict(type="function", function=dict(name=TOOL, arguments="{}"))
    message = dict(role="assistant", content="", tool_calls=[call])
    return dict(choices=[dict(finish_reason="tool_calls", message=message)])


class LocalTurn(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(chat, "STOP", Path("/nonexistent/commands/STOP")))
        self.enterContext(
            patch.object(
                chat.adapter,
                "prepare_turn",
                side_effect=lambda text, *_: dict(
                    api_text="Fixture" + chat.companion._SPLIT + chat.companion.bubble_body(text)
                ),
            )
        )
        # This historical suite exercises the managed Bolt and busy-status path.
        self.enterContext(patch.object(chat.models, "_resident_bolt", return_value=True))
        self.generate = self.enterContext(patch.object(chat.bolt, "generate"))
        self.bridge = MagicMock()
        self.bridge.__enter__.return_value = self.bridge
        self.bridge.specs = {TOOL: dict(description="Fixture", inputSchema=dict(type="object", properties={}))}
        self.open_bridge = MagicMock(return_value=self.bridge)
        self.enterContext(patch.dict(sys.modules, {"francis_bolt_tools": SimpleNamespace(Bridge=self.open_bridge)}))
        self.limit = chat.bolt.RateLimited("PRIVATE fixture detail")
        self.phases = []

    def ask(self, body):
        return chat.respond(chat.companion.BUBBLE + body, None, [], self.phases.append)

    def test_busy_before_inference_result(self):
        self.generate.side_effect = self.limit
        self.assertEqual(self.ask(QUESTION), LIMIT)
        self.generate.assert_called_once()
        self.open_bridge.assert_not_called()
        self.assertEqual(self.phases, ["response"])

    def test_available_tools_do_not_mean_dispatched(self):
        self.generate.side_effect = self.limit
        self.assertEqual(self.ask(INVENTORY), LIMIT)
        self.generate.assert_called_once()
        self.open_bridge.assert_called_once()
        self.bridge.call.assert_not_called()
        self.assertEqual(self.phases, ["response"])

    def test_other_failure_is_not_capacity(self):
        self.generate.side_effect = chat.bolt.Unavailable("Fixture unavailable")
        with self.assertRaises(chat.bolt.Unavailable):
            self.ask(QUESTION)
        self.generate.assert_called_once()
        self.open_bridge.assert_not_called()

    def check_uncertainty(self, result, completed, generations):
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["text"], UNCERTAIN)
        self.assertEqual(result["orb_tools_completed"], completed)
        self.assertFalse(result.get("orb_visit_status"))
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(self.generate.call_count, generations)
        self.open_bridge.assert_called_once()
        self.bridge.call.assert_called_once_with(TOOL, {}, timeout=ANY)

    def test_dispatched_but_unconfirmed(self):
        self.generate.side_effect = [request_inventory()]
        self.bridge.call.side_effect = self.limit
        self.check_uncertainty(self.ask(INVENTORY), [], 1)

    def test_busy_after_confirmed_tool_does_not_replay_it(self):
        self.generate.side_effect = [request_inventory(), self.limit]
        self.bridge.call.return_value = dict(status="ok", details="PRIVATE receipt")
        self.check_uncertainty(self.ask(INVENTORY), [FULL], 2)


class ReplyPipe(unittest.TestCase):
    def deliver(self, *rows):
        actual_popen = subprocess.Popen
        request = dict(text=chat.companion.BUBBLE + QUESTION, input_id=TURN, history=[])
        lines = "".join((row if isinstance(row, str) else json.dumps(row)) + "\n" for row in rows)

        def fixture(command, **kwargs):
            self.assertEqual(
                command, ["/usr/bin/python3", "-I", "-B", str(SRC / "francis_bolt_chat.py"), "--local-reply"]
            )
            return actual_popen(CHILD + [json.dumps(request), lines], **kwargs)

        self.progress = []
        with patch.object(stream.subprocess, "Popen", side_effect=fixture) as popen:
            try:
                return surface.send_francis(
                    dict(text=QUESTION, input_id=TURN), Path("/nonexistent"), self.progress.append
                )
            finally:
                popen.assert_called_once()

    def test_matching_admission(self):
        self.assertEqual(self.deliver(ACK, dict(type="progress", phase="response"), BUSY), BUSY)
        self.assertEqual(self.progress, [stream.PHASE["accepted"], stream.PHASE["response"]])

    def test_chat_and_activity_share_one_source(self):
        steps = []
        active = chat._ReplyActivity(
            lambda step, engine: steps.append(dict(type="progress", phase="response", step=step, engine=engine))
        )
        with patch.object(chat.activity, "emit") as emit:
            active.show("reading")
            active.show("thinking", "qwen")
            emit.assert_called_with("reply", "thinking", engine="qwen")
            active.show("answering")
            active.show("complete")
        answer = dict(BUSY, status="complete", text="Fixture answer")
        self.assertEqual(self.deliver(ACK, *steps, answer), answer)
        self.assertEqual(self.progress[1:], ["Reading your message", "Thinking · Qwen", "Writing a reply · Qwen"])

    def test_chat_steps_cannot_smuggle_content_or_reset_dispatch(self):
        row = dict(type="progress", phase="response", step="thinking", engine="qwen")
        for edit in (dict(engine="PRIVATE"), dict(step=[]), dict(step="PRIVATE"), dict(text="PRIVATE")):
            self.assertIsNone(stream._step(dict(row, **edit), ACK))
        self.assertIsNone(stream._step(row, dict(ACK, session_id="different")))
        with self.assertRaises(ValueError):
            self.deliver(ACK, dict(type="progress", phase="move"), row, BUSY)

    def test_normal_reply_still_works(self):
        answer = dict(BUSY, status="complete", text="Fixture answer")
        self.assertEqual(self.deliver(ACK, answer), answer)

    def test_unaccepted_or_unmatched(self):
        for label, rows in {
            "unexpected acceptance field": [dict(ACK, retry=True), BUSY],
            "progress after dispatch": [
                ACK,
                dict(type="progress", phase="move"),
                dict(type="progress", phase="response"),
                BUSY,
            ],
            "unclear progress": [ACK, dict(type="progress", phase="unrecognized"), BUSY],
            "no admission": [BUSY],
            "late admission": [BUSY, ACK],
            "duplicate admission": [ACK, ACK, BUSY],
            "duplicate result": [ACK, BUSY, BUSY],
            "foreign result": [ACK, dict(BUSY, session_id="elsewhere")],
            "foreign admission": [dict(ACK, session_id="elsewhere"), BUSY],
            "mismatched turn": [ACK, dict(BUSY, admission_id=OTHER)],
            "replayed turn": [dict(ACK, admission_id=OTHER), dict(BUSY, admission_id=OTHER)],
            "wrong local session": [dict(ACK, session_id="elsewhere"), dict(BUSY, session_id="elsewhere")],
        }.items():
            with self.subTest(case=label), self.assertRaises(ValueError):
                self.deliver(*rows)

    def test_spoofed_result(self):
        for key in ("type", "session_id", "admission_id", "orb_tools_completed"):
            with self.subTest(missing=key), self.assertRaises(ValueError):
                self.deliver(ACK, {k: v for k, v in BUSY.items() if k != key})
        for override in (
            dict(text="PRIVATE"),
            dict(text=""),
            dict(retry=True),
            dict(orb_visit_status="Visit checked"),
            dict(orb_tools_completed=[FULL]),
            dict(orb_tools_completed=None),
            dict(orb_tools_completed=False),
            dict(orb_tools_completed={}),
            dict(type="spoof"),
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.deliver(ACK, dict(BUSY, **override))

    def test_duplicate_json_fields_are_not_last_value_wins(self):
        other = '{"admission_id":"' + OTHER + '",'
        success = '{"status":"complete",'
        completed = '{"orb_tools_completed":["forged"],'
        for rows in (
            (other + json.dumps(ACK)[1:], BUSY),
            (ACK, success + json.dumps(BUSY)[1:]),
            (ACK, completed + json.dumps(BUSY)[1:]),
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.deliver(*rows)


if __name__ == "__main__":
    unittest.main(argv=[__file__], verbosity=2)
