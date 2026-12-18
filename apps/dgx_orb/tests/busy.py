"""Offline local busy-status checks. python3 -IB tests/busy.py

Use synthetic workspace state, substituted model transport, and inert process
objects. No service, actual child, socket, owner database or desktop access.
"""

from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

assert __debug__ and sys.flags.isolated and sys.dont_write_bytecode
assert not sys.argv[1:]
BASE = Path(__file__).resolve().parents[1]
PROFILE = Path.home().resolve()
TEMP = TemporaryDirectory()
PRIVATE = Path(TEMP.name).resolve()
SOURCE = BASE / "candidate"
assert PRIVATE.resolve() == PRIVATE and SOURCE.resolve() == SOURCE
os.umask(0o077)
os.environ.clear()
os.environ.update(HOME="/nonexistent", LANG="C.UTF-8", PATH="/usr/bin:/bin")
os.chdir(PRIVATE)
sys.path.insert(0, str(SOURCE))


def isolate(event, args):
    if event.startswith(("subprocess.", "socket.")) or event in (
        "os.system",
        "os.exec",
        "os.spawn",
        "os.fork",
        "os.posix_spawn",
        "os.kill",
        "sqlite3.connect",
    ):
        raise AssertionError("Offline test fixtures only")
    if event == "open" and not isinstance(args[0], int):
        path = Path(os.fsdecode(args[0]))
        if path.is_absolute() and (path.is_relative_to(PROFILE) or path.is_relative_to(BASE)):
            if path.is_relative_to(PRIVATE):
                return
            assert path == Path(__file__) or (path.is_relative_to(SOURCE) and path.suffix in (".py", ".pyc"))
            assert not args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC)


sys.addaudithook(isolate)
import francis_bolt as bolt  # noqa: E402
import francis_counsel as core  # noqa: E402
import francis_room as room  # noqa: E402
import francis_workspace as workspace  # noqa: E402

assert all(
    Path(m.__file__).resolve().parent == SOURCE
    for m in (bolt, core, room, workspace, core.hive, core.follow, core.advice)
)
assert room.counsel is core and core.bolt is bolt

QUESTION = "What should I check first?"
MESSAGES = [dict(role="user", content=QUESTION)]
SECRET = "PRIVATE PROVIDER DIAGNOSTIC"
VALID = dict(
    model=bolt.MODEL,
    choices=[dict(finish_reason="stop", message=dict(role="assistant", content='{"answer":"Fixture only."}'))],
)
ENCODED = json.dumps(VALID).encode()


class Offline(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(dir=PRIVATE)))
        self.enterContext(patch.dict(os.environ, HOME=str(self.root)))
        self.enterContext(patch.object(core.hive, "HERE", self.root))
        self.enterContext(patch.object(core.hive, "STOP", self.root / "STOP"))
        self.enterContext(patch.object(core.hive, "capacity", return_value=True))
        self.stop = Event()


class PrivateQuestions(Offline):
    def setUp(self):
        super().setUp()
        self.model = workspace.Workspace(home=self.root)
        self.name = "PRIVATE WORKSPACE"
        self.scope = self.model.create(self.name)
        self.room = self.model, self.scope, self.name
        self.key = self.model.save(self.model.snapshot(self.scope), "PRIVATE TITLE", owner="self")
        self.view = self.model.snapshot(self.scope)
        self.reading = core.Reading.work(self.model, self.view, self.key)
        self.receipt = dict(
            state="agree",
            authority_claim=False,
            selection=self.key,
            scope=self.scope,
            view_key=self.view["key"],
            day=date.today().isoformat(),
            seen=time.time(),
            baseline="away",
            period="unknown",
            released=[],
            waiting={},
            coverage=dict(self=[], delegate=[], unknown=[], undated=[]),
        )
        self.check = self.enterContext(patch.object(core.hive, "review", return_value=self.receipt))
        self.send = self.enterContext(patch.object(core, "request", side_effect=bolt.RateLimited(SECRET)))
        self.follow = self.enterContext(
            patch.object(core.follow, "_run", side_effect=AssertionError("No action or follow-through"))
        )
        self.permission = self.enterContext(
            patch.object(self.model, "decide", side_effect=AssertionError("No permission granted"))
        )
        self.token = None
        self.turns = ()

    def counsel(self):
        return core.ask(self.model, self.reading, QUESTION, self.stop)

    def chat(self):
        return room.ask(*self.room, self.token, self.turns, QUESTION, self.stop)

    def files(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.root.rglob("*") if p.is_file()}

    def no_effect(self, before, result, expected):
        self.assertIs(type(result), str)
        self.assertEqual(result, expected)
        self.assertTrue(result.strip())
        self.assertNotIn(SECRET, result)
        self.assertNotIn("PRIVATE", result)
        self.assertEqual(room.read(*self.room), (self.turns, self.token))
        self.assertEqual(self.model.memory.history(self.scope), [])
        self.assertEqual(before, self.files())
        self.send.assert_called_once()
        self.follow.assert_not_called()
        self.permission.assert_not_called()

    def test_private_advice_busy_is_a_message_only(self):
        before = self.files()
        result = self.counsel()
        self.no_effect(before, result, core.BUSY)
        self.assertNotIn(result, (core.OFFLINE, core.STALE, core.INVALID, core.hive.PROBLEM["busy"]))
        self.check.assert_called_once()
        self.assertFalse(self.send.call_args.kwargs.get("conversation"))
        self.assertNotIn(self.scope, json.dumps(self.send.call_args.args[0]))

    def test_workspace_busy_creates_no_turn(self):
        before = self.files()
        result = self.chat()
        self.no_effect(before, result, room.BUSY)
        self.assertNotIn(result, (room.OFFLINE, room.STALE, room.NO_ANSWER, core.hive.PROBLEM["busy"]))
        self.check.assert_not_called()
        self.assertIs(self.send.call_args.kwargs["conversation"], True)
        self.assertEqual(self.send.call_args.args[0][-1], dict(role="user", content=QUESTION))

    def test_workspace_busy_preserves_existing_history(self):
        old = room.Turn.make(self.scope, "Private question", "Private answer")
        self.token = room.commit(*self.room, None, old)
        self.turns = (old,)
        before = self.files()
        self.no_effect(before, self.chat(), room.BUSY)

    def test_ordinary_transport_failure_stays_offline(self):
        self.send.side_effect = OSError(SECRET)
        for ask, expected in ((self.counsel, core.OFFLINE), (self.chat, room.OFFLINE)):
            with self.subTest(ask=ask.__name__):
                self.send.reset_mock()
                before = self.files()
                self.no_effect(before, ask(), expected)

    def test_late_busy_does_not_override_operator_cancellation(self):
        def cancel(messages, stop, validate, end, **options):
            validate()
            stop.set()
            raise bolt.RateLimited(SECRET)

        self.send.side_effect = cancel
        for ask in (self.counsel, self.chat):
            with self.subTest(ask=ask.__name__):
                self.stop.clear()
                self.send.reset_mock()
                before = self.files()
                self.no_effect(before, ask(), core.hive.PROBLEM["stopped"])

    def test_removed_guidance_takes_precedence_over_late_busy(self):
        # Seed one synthetic prior decision. The instance method stays guarded
        # against any new decision generated during the question.
        row = workspace.Workspace.decide(
            self.model,
            self.view,
            self.model.begin(self.view, self.key),
            "Private decision",
            "Private reason",
            "Check the sample.",
        )
        (ref,) = self.model.guidance(self.view, self.key).linked
        self.reading = core.Reading.open(self.model, self.view, self.key, ref)

        def remove(messages, stop, validate, end):
            validate()
            self.model.memory.forget(self.scope, row["id"], expected_version=row["version"])
            raise bolt.RateLimited(SECRET)

        self.send.side_effect = remove
        self.assertEqual(self.counsel(), core.STALE)
        self.send.assert_called_once()
        self.follow.assert_not_called()
        self.permission.assert_not_called()
        self.assertEqual(self.model.memory.history(self.scope), [])
        self.assertEqual(room.read(*self.room), ((), None))

    def test_replaced_source_during_advice_discards_late_busy(self):
        def change(messages, stop, validate, end):
            validate()
            self.model.save(self.view, "PRIVATE CHANGED", key=self.key, status="blocked")
            raise bolt.RateLimited(SECRET)

        self.send.side_effect = change
        self.assertEqual(self.counsel(), core.STALE)
        self.send.assert_called_once()
        self.follow.assert_not_called()
        self.permission.assert_not_called()
        self.assertEqual(room.read(*self.room), ((), None))

    def test_deleted_workspace_turn_during_question_discards_late_busy(self):
        old = room.Turn.make(self.scope, "Private question", "Private answer")
        self.token = room.commit(*self.room, None, old)
        self.turns = (old,)

        def forget(messages, stop, validate, end, *, conversation):
            self.assertTrue(conversation)
            validate()
            room.forget(*self.room, self.token)
            raise bolt.RateLimited(SECRET)

        self.send.side_effect = forget
        self.assertEqual(self.chat(), room.STALE)
        self.send.assert_called_once()
        self.follow.assert_not_called()
        self.permission.assert_not_called()
        self.assertEqual(room.read(*self.room), ((), None))


class PipeReply:
    """No real subprocess. Exercise the actual polling code on two local pipes."""

    def __init__(self, result, output):
        self.returncode = result
        read, write = os.pipe()
        self.capture = os.fdopen(read, "rb", buffering=0)
        self.stdin = os.fdopen(write, "wb", buffering=0)
        read, write = os.pipe()
        self.stdout = os.fdopen(read, "rb", buffering=0)
        with os.fdopen(write, "wb") as producer:
            producer.write(output)
        self.input = b""

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stdin.close()
        self.stdout.close()
        self.input = self.capture.read()
        self.capture.close()


class AdapterExit(Offline):
    def generate(self, code, output):
        result = subprocess.CompletedProcess(["fixture"], code, stdout=output, stderr=b"")
        with patch.object(subprocess, "run", return_value=result) as run:
            try:
                return bolt.generate(MESSAGES, max_tokens=10, timeout=5)
            finally:
                run.assert_called_once()
                (cmd,) = run.call_args.args
                self.assertEqual(cmd[1:], ["-IB", str(SOURCE / "francis_bolt.py"), "--generate"])
                self.assertEqual(json.loads(run.call_args.kwargs["input"])["messages"], MESSAGES)

    def request(self, code, output, *, conversation=False):
        validate = Mock()
        proc = PipeReply(code, output)
        with patch.object(subprocess, "Popen", return_value=proc) as run:
            try:
                return core.request(MESSAGES, self.stop, validate, time.monotonic() + 3, conversation=conversation)
            finally:
                run.assert_called_once()
                (cmd,) = run.call_args.args
                self.assertEqual(cmd, [str(core.advice.PYTHON), "-IB", str(SOURCE / "francis_bolt.py"), "--generate"])
                validate.assert_called()
                data = json.loads(proc.input)
                self.assertEqual(data["messages"], MESSAGES)
                self.assertEqual(data["max_tokens"], 420 if conversation else 260)

    def test_exit_75_and_empty_output_only(self):
        self.assertTrue(issubclass(bolt.RateLimited, bolt.Unavailable))
        with self.assertRaises(bolt.RateLimited):
            self.generate(75, b"")
        for chat in (False, True):
            with self.subTest(conversation=chat), self.assertRaises(bolt.RateLimited):
                self.request(75, b"", conversation=chat)

    def test_other_status_or_any_output_does_not_count_as_busy(self):
        for code, output in ((1, b""), (0, b""), (1, ENCODED), (75, ENCODED), (75, b"\n"), (75, b"{}")):
            with self.subTest(code=code, size=len(output)):
                with self.assertRaises(bolt.Unavailable) as caught:
                    self.generate(code, output)
                self.assertNotIsInstance(caught.exception, bolt.RateLimited)
                with self.assertRaises(OSError):
                    self.request(code, output)

    def test_success_path_still_delivers_the_same_reply(self):
        self.assertEqual(self.generate(0, ENCODED), VALID)
        self.assertEqual(self.request(0, ENCODED), VALID)
        self.assertEqual(self.request(0, ENCODED, conversation=True), VALID)

    def test_adapter_cli_maps_only_http_429_to_exit_75_without_output(self):
        # Execute the actual entry point in this test process, substituting
        # bootstrap, resource limits and all transport before the import.
        script = SOURCE / "francis_bolt.py"
        for status, code in ((429, 75), (503, 1)):
            with self.subTest(status=status):
                chat = SimpleNamespace(__file__=str(SOURCE / "orb_francis_chat.py"), bootstrap=Mock())
                endpoint = SimpleNamespace(managed_root=Mock(return_value=(bolt.ROOT, "fixture-only")))
                inp = SimpleNamespace(
                    buffer=io.BytesIO(json.dumps(dict(messages=MESSAGES, max_tokens=10, timeout=5)).encode())
                )
                out, err = io.StringIO(), io.StringIO()
                with (
                    patch.dict(sys.modules, {"orb_francis_chat": chat, "hermes_cli.local_runtime.endpoint": endpoint}),
                    patch.object(sys, "path", sys.path.copy()),
                    patch.object(sys, "argv", [str(script), "--generate"]),
                    patch.object(sys, "stdin", inp),
                    patch("resource.setrlimit"),
                    patch.object(bolt.http.client, "HTTPConnection") as http,
                    redirect_stdout(out),
                    redirect_stderr(err),
                ):
                    conn = http.return_value
                    conn.sock.getpeername.return_value = (bolt.HOST, bolt.PORT)
                    conn.getresponse.return_value.status = status
                    with self.assertRaises(SystemExit) as exit_status:
                        runpy.run_path(str(script), run_name="__main__")
                self.assertEqual(exit_status.exception.code, code)
                self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
                chat.bootstrap.assert_called_once()
                http.assert_called_once_with(bolt.HOST, bolt.PORT, timeout=4)
                conn.request.assert_called_once()
                self.assertEqual(conn.request.call_args.args, ("GET", "/models"))
                conn.close.assert_called_once()


if __name__ == "__main__":
    try:
        unittest.main(argv=["busy"], verbosity=2)
    finally:
        os.chdir(BASE)
        TEMP.cleanup()
