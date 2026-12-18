"""Local Home visit. One private, cancellable stdio session on a worker thread.

The caller owns selection, sequence and validation of the observations. Never
pass a result to chat, store it, or log it. There are no action tools here.
"""

from contextlib import contextmanager
import json
import os
import select
import signal
import stat
import subprocess
import threading
import time

import francis_launcher as launcher
from francis_resident import _stop
from orb_bubble_motion import read_live_status
from orb_francis_chat import ORB_TOOLS, OPTIONAL_ORB_TOOLS

_FIELDS = {
    "orb_list_desktop_apps": set(),
    "orb_select_desktop_app": {"target", "pid", "title"},
    "orb_approach_app": {"target"},
    "orb_arrival": {"target"},
}
_PREFIX = "mcp__orb_desktop__"
_VERSION = "2025-03-26"
_ERROR = "The local visit stopped or could not be verified."
_TIMEOUT = 22.0
_CHECK_TIMEOUT = 6.0
_LIFETIME = 90.0
_CHECKING = threading.Lock()


def _require(ok):
    if not ok:
        raise RuntimeError(_ERROR)


def _valid(name, args):
    if type(name) is not str or _FIELDS.get(name) != set(args):
        return False
    if "target" in args:
        key = args["target"]
        if type(key) is not str or not 1 <= len(key) <= 64 or any(not (c.isalnum() or c in "._-") for c in key):
            return False
    if "pid" in args:
        pid, title = args["pid"], args["title"]
        return (
            type(pid) is int
            and 0 < pid <= 2147483647
            and type(title) is str
            and 1 <= len(title) <= 160
            and all(ord(c) >= 32 and ord(c) != 127 for c in title)
        )
    return True


def _verify(expected_pid, previous, cancelled):
    """Bound even a stalled registry query. Only this read can outlive a visit."""
    _require(_CHECKING.acquire(blocking=False))
    done = threading.Event()
    result = []

    def inspect():
        try:
            if previous is None:
                binding = launcher._bind(False)
                if cancelled():
                    return
                launcher.launch(binding, check=True)  # No launch or activation.
            else:
                binding = previous[0]
            if cancelled():
                return
            env = launcher._environment(binding)
            if cancelled():
                return
            pair = launcher._pair(env)
            if pair[0][0] == expected_pid and (previous is None or previous[1:] == (pair, env)):
                result.append((binding, pair, env))
        except Exception:
            pass
        finally:
            _CHECKING.release()
            done.set()

    try:
        threading.Thread(target=inspect, name="francis-visit-check", daemon=True).start()
    except BaseException:
        _CHECKING.release()
        raise
    deadline = time.monotonic() + _CHECK_TIMEOUT
    while not done.wait(0.05):
        _require(not cancelled() and time.monotonic() < deadline)
    _require(result and not cancelled() and time.monotonic() < deadline)
    return result[0]


def _trusted(path):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022)


def _shutdown(proc):
    # EOF is the worker's cancellation protocol, even between preview and
    # arrival. Its temporary readers inherit this private process group.
    try:
        proc.stdin.close()
        # Keep the leader unreaped until after signalling its group: do not
        # risk sending a signal after the PID has become available for reuse.
        for grace, sig in ((0.45, signal.SIGTERM), (0.35, signal.SIGKILL)):
            until = time.monotonic() + grace
            while time.monotonic() < until:
                if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    break
                time.sleep(0.02)
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                break
    finally:
        proc.stdout.close()
        proc.wait(timeout=1.0)


@contextmanager
def client(cancel: threading.Event, expected_pid: int):
    """Yield call(name, **arguments) on this thread, returning structuredContent."""
    if not isinstance(cancel, threading.Event) or type(expected_pid) is not int or expected_pid <= 0:
        raise ValueError("A visit needs a stop signal and renderer identity.")
    deadline = time.monotonic() + _LIFETIME
    owner = threading.current_thread()
    closed = threading.Event()
    lock = threading.Lock()
    proc = None
    number = 0

    def cancelled():
        return closed.is_set() or cancel.is_set() or time.monotonic() >= deadline

    def check():
        _require(not cancelled() and _stop() is False)
        status = read_live_status(launcher.ORB.parent / "runtime/overlay-galaxy-status.json")
        _require(
            status
            and type(status.get("pid")) is int
            and status["pid"] == expected_pid
            and status.get("galaxy_open") is False
        )

    def close():
        with lock:
            if not closed.is_set():
                closed.set()
                if proc is not None:
                    try:
                        _shutdown(proc)
                    except Exception:
                        raise RuntimeError(_ERROR) from None

    def watch():
        # Also cancel a pending flight while the caller handles its preview.
        while not closed.wait(0.08):
            try:
                check()
            except Exception:
                close()
                return

    def request(method, **params):
        nonlocal number
        number += 1
        data = (
            json.dumps(dict(jsonrpc="2.0", id=number, method=method, params=params), ensure_ascii=True).encode() + b"\n"
        )
        until = time.monotonic() + _TIMEOUT
        with lock:
            check()
            # Strict argument bounds fit a single nonblocking atomic pipe write.
            _require(len(data) <= select.PIPE_BUF and os.write(proc.stdin.fileno(), data) == len(data))
        raw = bytearray()
        while True:
            _require(not cancelled() and time.monotonic() < until)
            if not poller.poll(50):
                continue
            with lock:
                _require(not cancelled())
                chunk = os.read(proc.stdout.fileno(), 65536)
            _require(chunk and len(raw) + len(chunk) <= 1_000_001)
            raw.extend(chunk)
            if b"\n" in chunk:
                _require(chunk.endswith(b"\n") and chunk.count(b"\n") == 1)
                break
        answer = json.loads(raw.decode("utf-8"))
        _require(
            time.monotonic() < until
            and type(answer) is dict
            and answer.get("jsonrpc") == "2.0"
            and type(answer.get("id")) is int
            and answer["id"] == number
            and "error" not in answer
            and type(answer.get("result")) is dict
        )
        check()
        return answer["result"]

    def call(tool_name, **kwargs):
        _require(threading.current_thread() is owner and not closed.is_set())
        if not _valid(tool_name, kwargs):
            close()
            raise ValueError("Invalid local observation request.")
        try:
            check()
            _verify(expected_pid, verified, cancelled)
            answer = request("tools/call", name=tool_name, arguments=kwargs)
            _require(answer.get("isError") is False)
            value = answer["structuredContent"]
            if tool_name == "orb_list_desktop_apps":
                _require(type(value) is list and len(value) <= 128 and all(type(row) is dict for row in value))
            else:
                _require(
                    type(value) is dict
                    and value.get("target") == kwargs["target"]
                    and value.get("target_effect_performed", False) is False
                    and value.get("execution_authorized", False) is False
                )
            return value
        except Exception:
            close()
            raise RuntimeError(_ERROR) from None

    try:
        try:
            check()
            verified = _verify(expected_pid, None, cancelled)
            worker = launcher.BRIDGE / "run-orb-mcp-flow-v1"
            source = launcher.BRIDGE / "candidate"
            for path in (worker, launcher.BRIDGE / "run-orb-mcp-chrome-dock", source / "orb_agent_mcp.py"):
                _trusted(path)
            check()
            proc = subprocess.Popen(
                [str(worker)],
                cwd=source,
                env=verified[2],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
                bufsize=0,
            )
            os.set_blocking(proc.stdin.fileno(), False)
            os.set_blocking(proc.stdout.fileno(), False)
            poller = select.poll()
            poller.register(proc.stdout, select.POLLIN)
            threading.Thread(target=watch, name="francis-visit-stop", daemon=True).start()
            hello = request("initialize", protocolVersion=_VERSION)
            _require(
                hello.get("protocolVersion") == _VERSION and hello["serverInfo"]["name"] == "orb-staged-exploration"
            )
            tools = request("tools/list")["tools"]
            names = {_PREFIX + spec["name"] for spec in tools}
            _require(
                len(names) == len(tools)
                and ORB_TOOLS <= names <= ORB_TOOLS | OPTIONAL_ORB_TOOLS
                and all(_PREFIX + key in names for key in _FIELDS)
            )
        except Exception:
            raise RuntimeError(_ERROR) from None
        yield call
    finally:
        close()
