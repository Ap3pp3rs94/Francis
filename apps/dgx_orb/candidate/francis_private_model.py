"""Private local llama.cpp transport for both single-turn and warm Reply engines, independent of the shared Hermes router."""

from contextlib import ExitStack, nullcontext
import fcntl
import http.client
import json
import math
import os
from pathlib import Path
import pwd
import socket
import stat
import struct
import subprocess
import tempfile
import time


# Bind host tools to the login account even when tests isolate preferences via HOME.
ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

MODEL_IDS = {
    "bolt": "NVIDIA-Nemotron-3.5-Bolt-74B-A9B-24GB",
    "qwen": "Qwen3.8-27B-UD-Q4_K_M",
    "flash": "Qwen3.8-Flash-Next-UD-IQ4_XS",
}
MIN_MIB = {"bolt": 49152, "qwen": 40960, "flash": 88064}
_HERMES = ACCOUNT_HOME / ".hermes"
_ENGINE = _HERMES / "tools/llamacpp-cuda-12144-linux-arm64/llama-server"
_RUN = Path("/run/user") / str(os.getuid())
_LIMIT = 524288
# Only the installed builds. Check all the parts before attempting a split load.
_SIZES = {"bolt": (22018326528,), "qwen": (16564259744,), "flash": (10946624, 49835229856, 43836407744)}


class PrivateUnavailable(RuntimeError):
    pass


def _available():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    raise PrivateUnavailable("Could not verify available memory.")


def _model_path(key):
    sizes = _SIZES[key]
    for i, size in enumerate(sizes, 1):
        suffix = f"-{i:05d}-of-{len(sizes):05d}" if len(sizes) > 1 else ""
        path = _HERMES / "models" / (MODEL_IDS[key] + suffix + ".gguf")
        st = path.lstat()
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_size != size
            or st.st_uid != os.getuid()
            or st.st_mode & 0o022
            or path.resolve() != path
        ):
            raise PrivateUnavailable("The local model files changed or are incomplete.")
        if i == 1:
            first = path
    return first


def _reserve(stack):
    info = _RUN.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PrivateUnavailable("The local runtime directory is unavailable.")
    fd = os.open(
        _RUN / "francis-private-model.lock",
        os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK,
        0o600,
    )
    stack.callback(os.close, fd)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        raise PrivateUnavailable("Could not verify the local model lock.")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise PrivateUnavailable("Another local Reply model is in use.") from None


# Arm the Linux parent-death signal before exec, including the race before prctl.
# The outer UI can kill a timed-out Reply helper without running its finally blocks.
_LAUNCH = """
import ctypes, os, resource, signal, sys
if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != int(sys.argv[1]):
    sys.exit(1)
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
os.nice(12)
os.execv(sys.argv[2], sys.argv[2:])
"""


def _spawn(key, path, address, *, embeddings=False, adapter=None, skills=()):
    info = _ENGINE.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o022
        or _ENGINE.resolve() != _ENGINE
    ):
        raise PrivateUnavailable("Could not verify the local inference engine.")
    args = [
        "/usr/bin/python3",
        "-IB",
        "-c",
        _LAUNCH,
        str(os.getpid()),
        str(_ENGINE),
        "--host",
        str(address),
        "--offline",
        "--no-webui",
        "--no-mmproj",
        "--jinja",
        "-c",
        "16384",
        "-np",
        "1",
        "-ngl",
        "99",
        "-fa",
        "on",
        "-t",
        "4",
        "--no-warmup",
        "--load-mode",
        "dio",
        "--no-slots",
        "--cache-ram",
        "0",
        "--no-cache-prompt",
        "--no-cache-idle-slots",
        "--reasoning-format",
        "deepseek",
        "-m",
        str(path),
        "--alias",
        MODEL_IDS[key],
    ]
    if embeddings:
        args += ["--embedding", "--pooling", "last", "--embd-normalize", "-1"]
    if adapter is not None:
        if key != "bolt" or embeddings or type(adapter) is not bytes or not 0 < len(adapter) <= 1048576:
            raise PrivateUnavailable("Invalid local adapter.")
        layer = address.parent / "timing.gguf"
        with layer.open("xb") as stream:
            stream.write(adapter)
        args += ["--lora", str(layer), "--lora-init-without-apply"]
    if skills:
        if key != "bolt" or embeddings or adapter is not None or len(skills) > 6:
            raise PrivateUnavailable("Invalid local skill set.")
        layers = []
        for index, raw in enumerate(skills):
            if type(raw) is not bytes or not 0 < len(raw) <= 1048576:
                raise PrivateUnavailable("Invalid local skill layer.")
            layer = address.parent / f"skill-{index}.gguf"
            with layer.open("xb") as stream:
                stream.write(raw)
            layers.append(f"{layer}:0")
        # Only a constrained one-token request can opt in to a nonzero scale.
        args += ["--lora-scaled", ",".join(layers), "--lora-init-without-apply"]
    if key == "flash":
        args += ["--lazy-mode", "on", "-ctk", "q8_0", "-ctv", "q8_0"]
    env = {
        "HOME": str(address.parent),
        "TMPDIR": str(address.parent),
        "LANG": "C.UTF-8",
        "PATH": "/usr/bin:/bin",
        "CUDA_CACHE_DISABLE": "1",
        "LD_LIBRARY_PATH": str(_ENGINE.parent),
    }
    return subprocess.Popen(
        args,
        cwd=address.parent,
        env=env,
        umask=0o077,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _reply_spawn(key, path, address):
    if key == "bolt":
        import francis_weights

        if layers := francis_weights.layers():
            return _spawn(key, path, address, skills=layers)
    return _spawn(key, path, address)


def _stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


class _Connection(http.client.HTTPConnection):
    def __init__(self, address, pid, timeout):
        super().__init__("localhost", timeout=timeout)
        self.address = str(address)
        self.pid = pid

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.address)
        peer = self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        pid, uid, _ = struct.unpack("iII", peer)
        if pid != self.pid or uid != os.getuid():
            raise PrivateUnavailable("The private model connection changed.")


class PrivateModel:
    """Keep the same model for every step, including follow-ups after tool calls."""

    def __init__(self, key, deadline, *, loading=nullcontext):
        if key not in MODEL_IDS or not math.isfinite(deadline):
            raise PrivateUnavailable("Invalid local model request.")
        self.key = key
        self.model = MODEL_IDS[key]
        self.deadline = deadline
        self.reuse_prefix = False
        self._loading = loading
        self._stack = None

    def __enter__(self):
        if self._stack is not None:
            raise PrivateUnavailable("The private model is already in use.")
        try:
            with ExitStack() as stack:
                _reserve(stack)
                path = _model_path(self.key)
                if _available() < MIN_MIB[self.key]:
                    raise PrivateUnavailable("Not enough free memory for this local model.")
                if self.deadline <= time.monotonic():
                    raise PrivateUnavailable("The local turn expired.")
                root = stack.enter_context(tempfile.TemporaryDirectory(prefix="francis-", dir=_RUN))
                self._address = Path(root) / "model.sock"
                self._proc = self._launch(path)
                stack.callback(_stop, self._proc)
                # A denied lease or failed launch must never appear as a live load.
                with self._loading():
                    self._ready()
                self._stack = stack.pop_all()
                return self
        except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError):
            raise PrivateUnavailable("Could not start the private local model.") from None

    def _launch(self, path):
        return _reply_spawn(self.key, path, self._address)

    def __exit__(self, *exc):
        stack, self._stack = self._stack, None
        if stack:
            stack.close()

    def _ready(self):
        while True:
            left = self._remaining()
            try:
                health = self._request(min(1.0, left))
                if health.get("status") == "ok":
                    break
            except (FileNotFoundError, ConnectionRefusedError, TimeoutError):
                pass  # Only the readiness probe may be repeated.
            time.sleep(min(0.1, left))

    def _remaining(self):
        left = self.deadline - time.monotonic()
        if left <= 0 or self._proc.poll() is not None or _available() < 8192:
            raise PrivateUnavailable("The local model stopped, timed out or ran low on memory.")
        return left

    def _request(self, timeout, body=None):
        client = _Connection(self._address, self._proc.pid, timeout)
        try:
            if body is None:
                client.request("GET", "/health")
            else:
                client.request("POST", "/v1/chat/completions", body, {"Content-Type": "application/json"})
            response = client.getresponse()
            if body is None and response.status == 503:
                return {}
            if response.status != 200:
                raise PrivateUnavailable("The private model could not complete this request.")
            data = response.read(_LIMIT + 1)
            if len(data) <= _LIMIT:
                obj = json.loads(data)
                if type(obj) is dict:
                    return obj
            raise PrivateUnavailable("Invalid private model response.")
        finally:
            client.close()

    def generate(self, messages, *, max_tokens, temperature, timeout, **settings):
        if (
            not self._stack
            or not 1 <= max_tokens <= 4096
            or not 0 < timeout <= 130
            or not set(settings) <= {"tools", "tool_choice", "response_format", "seed"}
        ):
            raise PrivateUnavailable("Invalid private generation settings.")
        try:
            payload = dict(
                model=self.model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                stream=False,
                cache_prompt=self.reuse_prefix and not settings.get("tools"),
                chat_template_kwargs={"enable_thinking": False},
                **settings,
            )
            if self.key == "bolt":
                payload["lora"] = []
            body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
            if len(body) > _LIMIT:
                raise PrivateUnavailable("The private model request is too long.")
            reply = self._request(min(timeout, self._remaining()), body)
            self._remaining()
            rows = reply.get("choices")
            if (
                reply.get("model") != self.model
                or type(rows) is not list
                or len(rows) != 1
                or type(rows[0]) is not dict
                or type(rows[0].get("message")) is not dict
                or rows[0]["message"].get("role") != "assistant"
            ):
                raise PrivateUnavailable("Could not verify the local model answer.")
            rows[0]["message"].pop("reasoning_content", None)
            return {"model": self.model, "choices": rows}
        except (OSError, TypeError, ValueError, http.client.HTTPException):
            raise PrivateUnavailable("Local model generation failed.") from None
