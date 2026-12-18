"""Local-only tests with synthetic model replies. No inference or Orb controls."""

import http.server
import json
import os
from pathlib import Path
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_private_model as pm


class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.routes.append((self.command, self.path))
        if self.server.starting:
            self.server.starting = False
            self.send_json({}, 503)
        else:
            self.send_json({"status": "ok"})

    def do_POST(self):
        self.server.routes.append((self.command, self.path))
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(body)
        self.send_json(self.server.answer, self.server.code)


class TestPrivate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.patch("_RUN", self.root)
        self.patch("_HERMES", self.root)
        # The engine path is resolved at import, before _HERMES is patched.
        engine = self.root / "llama-server"
        engine.touch(mode=0o600)
        self.patch("_ENGINE", engine)
        self.patch("_SIZES", {k: (1,) * len(v) for k, v in pm._SIZES.items()})
        folder = self.root / "models"
        folder.mkdir()
        for key, model in pm.MODEL_IDS.items():
            for i in range(1, len(pm._SIZES[key]) + 1):
                suffix = f"-{i:05d}-of-00003" if key == "flash" else ""
                (folder / (model + suffix + ".gguf")).write_bytes(b"x")
                (folder / (model + suffix + ".gguf")).chmod(0o600)
        self.memory = self.patch("_available", Mock(return_value=95000))
        self.launch = self.patch("_spawn", Mock(side_effect=self.stub))
        self.started = False

    def patch(self, name, value):
        p = patch.object(pm, name, value)
        self.addCleanup(p.stop)
        return p.start()

    def stub(self, key, path, address):
        self.server = socketserver.UnixStreamServer(str(address), Stub)
        self.server.starting = self.started
        self.server.routes = []
        self.server.requests = []
        self.server.code = 200
        self.server.answer = dict(
            model=pm.MODEL_IDS[key],
            choices=[
                dict(finish_reason="stop", message=dict(role="assistant", content="hello", reasoning_content="omit"))
            ],
        )
        t = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        t.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.process = Mock(pid=os.getpid())
        self.process.poll.return_value = None
        self.process.terminate.side_effect = self.server.shutdown
        self.address = address
        return self.process

    def model(self, key="qwen", duration=3):
        return pm.PrivateModel(key, time.monotonic() + duration)

    def generate(self, worker, **kwargs):
        return worker.generate(
            [{"role": "user", "content": "hello"}], max_tokens=80, temperature=0.15, timeout=2, **kwargs
        )

    def test_one_process_per_turn_and_verified_model(self):
        self.started = True
        with self.model() as worker:
            self.assertEqual(self.address.parent.stat().st_mode & 0o777, 0o700)
            tools = [{"type": "function", "function": {"name": "mock_move"}}]
            for _ in range(2):
                result = self.generate(worker, tools=tools)
                self.assertEqual(result["model"], pm.MODEL_IDS["qwen"])
                self.assertEqual(result["choices"][0]["message"], dict(role="assistant", content="hello"))
            self.assertEqual(self.server.routes, [("GET", "/health")] * 2 + [("POST", "/v1/chat/completions")] * 2)
            for item in self.server.requests:
                self.assertFalse(item["stream"])
                self.assertEqual(item["tools"], tools)
                self.assertEqual(item["chat_template_kwargs"], {"enable_thinking": False})
                self.assertEqual(item["model"], pm.MODEL_IDS["qwen"])
            with self.assertRaises(pm.PrivateUnavailable), self.model("bolt"):
                self.fail("concurrent use")
        self.launch.assert_called_once()
        self.process.terminate.assert_called_once()
        self.assertFalse(self.address.parent.exists())
        with self.assertRaises(pm.PrivateUnavailable):
            self.generate(worker)
        with self.model("bolt"):
            pass  # the lock has been released

    def test_invalid_choice_low_ram_timeout_and_incomplete_shard(self):
        for key in pm.MODEL_IDS:
            self.memory.return_value = pm.MIN_MIB[key] - 1
            with self.assertRaises(pm.PrivateUnavailable), self.model(key):
                self.fail("low memory")
        self.memory.return_value = 95000
        with self.assertRaises(pm.PrivateUnavailable), self.model("qwen", -1):
            self.fail("expired deadline")
        with self.assertRaises(pm.PrivateUnavailable):
            self.model("../../unknown")
        next((self.root / "models").glob("*-00002-of-00003.gguf")).unlink()
        with self.assertRaises(pm.PrivateUnavailable), self.model("flash"):
            self.fail("missing shard")
        self.launch.assert_not_called()

    def test_no_inference_retry_or_invalid_override(self):
        with self.model("flash") as worker:
            for invalid in [
                {"model": "bolt"},
                {"stream": True},
                {"host": "localhost"},
                {"seed": "x" * 524288},
                {"chat_template_kwargs": {}},
            ]:
                with self.assertRaises(pm.PrivateUnavailable):
                    self.generate(worker, **invalid)
            self.assertEqual(len(self.server.requests), 0)
            self.server.code = 503
            with self.assertRaises(pm.PrivateUnavailable):
                self.generate(worker)
            self.assertEqual(len(self.server.requests), 1)
            self.server.code = 200
            self.server.answer["model"] = pm.MODEL_IDS["bolt"]
            with self.assertRaises(pm.PrivateUnavailable):
                self.generate(worker)
            self.assertEqual(len(self.server.requests), 2)

    def test_child_identity_and_startup_cleanup(self):
        def mismatch(*args):
            child = self.stub(*args)
            child.pid += 1
            return child

        self.launch.side_effect = mismatch
        with self.assertRaises(pm.PrivateUnavailable), self.model():
            self.fail("wrong socket owner")
        self.process.terminate.assert_called_once()
        self.assertFalse(self.address.parent.exists())

    def test_stop_on_pressure_and_reap_when_termination_times_out(self):
        with self.assertRaises(pm.PrivateUnavailable), self.model() as worker:
            self.memory.return_value = 8100
            self.process.wait.side_effect = [subprocess.TimeoutExpired("test", 3), 0]
            self.generate(worker)
        self.process.kill.assert_called_once()
        self.assertEqual(len(self.server.requests), 0)
        self.assertFalse(self.address.parent.exists())

    def test_offline_launch_and_parent_guard(self):
        # Inspect the real launch arguments but never invoke the engine.
        with patch.object(pm, "_spawn", REAL_SPAWN), patch.object(pm.subprocess, "Popen") as launch:
            for key in pm.MODEL_IDS:
                sock = self.root / "model.sock"
                pm._spawn(key, pm._model_path(key), sock)
                args = launch.call_args.args[0]
                env = launch.call_args.kwargs["env"]
                self.assertEqual(args[5], str(self.root / "llama-server"))
                self.assertEqual(env["LD_LIBRARY_PATH"], str(self.root))
                self.assertIn("--offline", args)
                self.assertIn("--no-mmproj", args)
                self.assertIn("--no-webui", args)
                self.assertEqual(args[args.index("--host") + 1], str(sock))
                self.assertEqual(args[args.index("--alias") + 1], pm.MODEL_IDS[key])
                self.assertEqual("--lazy-mode" in args, key == "flash")
                self.assertNotIn("--port", args)
                self.assertEqual(set(env), {"HOME", "TMPDIR", "PATH", "LANG", "CUDA_CACHE_DISABLE", "LD_LIBRARY_PATH"})
        # Unrelated parent prevents exec, even if the requested file would exit 0.
        run = subprocess.run(["/usr/bin/python3", "-IB", "-c", pm._LAUNCH, "0", "/usr/bin/true"])
        self.assertNotEqual(run.returncode, 0)

    def test_launch_rejects_group_writable_engine_before_starting(self):
        (self.root / "llama-server").chmod(0o620)
        with patch.object(pm.subprocess, "Popen") as launch:
            with self.assertRaises(pm.PrivateUnavailable):
                REAL_SPAWN("qwen", pm._model_path("qwen"), self.root / "model.sock")
            launch.assert_not_called()


REAL_SPAWN = pm._spawn
if __name__ == "__main__":
    unittest.main()
