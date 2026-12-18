"""Short-lived local model supervisor for a single Reply window on the Spark.

The control channel only carries engine IDs and leases. Inference travels directly
from the single-turn helper to llama.cpp on a separate private Unix socket.
"""

from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
import hashlib
import http.client
import os
from pathlib import Path
import pwd
import re
import resource
import select
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time


# Bind host tools to the login account even when tests isolate preferences via HOME.
ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
import francis_private_model as pm  # noqa: E402

STOP = ACCOUNT_HOME / ".hermes/profiles/francis/artifacts/orb-artcraft/runtime/commands/STOP"
TTL = {"bolt": 120, "qwen": 120, "flash": 45}
ERRORS = (OSError, ValueError, subprocess.SubprocessError, pm.PrivateUnavailable, http.client.HTTPException)


def _endpoint(parent):
    app = hashlib.sha256(os.fsencode(HERE)).hexdigest()[:12]
    return pm._RUN / f"francis-reply-{app}-{parent}.sock"


def _owner(s):
    pid, uid, _ = struct.unpack("iII", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != os.getuid() or pid <= 1:
        raise pm.PrivateUnavailable("Could not verify the local model supervisor.")
    return pid


def _line(sock):
    data = sock.recv(256)
    if not data or len(data) >= 256:
        raise pm.PrivateUnavailable("Local model supervisor stopped.")
    return data.decode("ascii").split()


def _channel(*, hint=False):
    # One supervisor per UI process. pidfd also handles abrupt window exits.
    parent = os.getppid()
    if parent <= 1:
        raise OSError("No Reply parent")
    address = _endpoint(parent)
    with ExitStack() as stack:
        client = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
        client.settimeout(1)
        try:
            client.connect(str(address))
            _owner(client)
        except (FileNotFoundError, ConnectionRefusedError):
            client.close()
            parentfd = os.pidfd_open(parent)
            with ExitStack() as fds:
                fds.callback(os.close, parentfd)
                if os.getppid() != parent:
                    raise OSError("Reply closed")
                client, other = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                stack.enter_context(client)
                with other:
                    subprocess.Popen(
                        [
                            "/usr/bin/python3",
                            "-IB",
                            str(HERE / "francis_warm.py"),
                            str(parent),
                            str(parentfd),
                            str(other.fileno()),
                        ],
                        cwd="/",
                        start_new_session=True,
                        close_fds=True,
                        pass_fds=(parentfd, other.fileno()),
                        umask=0o077,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        env={"HOME": str(Path.home()), "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
                    )

            # No task is sent until the listener and global lease are established.
            client.settimeout(0.6 if hint else 9.0)
            status = _line(client)
            if status == ["join"]:
                client.close()
                client = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
                client.settimeout(1)
                client.connect(str(address))
                _owner(client)
            elif status != ["ready"]:
                raise pm.PrivateUnavailable("Another local Reply model is in use.")
        stack.pop_all()
        return client


def prepare(key, *, opening=False, background=False):
    """Start loading a manual selection immediately, with no inference or chat data."""
    if key not in pm.MODEL_IDS:
        return
    try:
        # A manual command returns promptly. The separate right-click worker
        # can wait for the previous process to release its model lock.
        with _channel(hint=not background) as s:
            s.settimeout(0.6)
            s.sendall((("open " if opening else "prepare ") + key).encode())
            _line(s)  # Confirm the listener exists, without waiting for model startup.
    except ERRORS:
        pass  # Selection is durable even when speculative work is unavailable.


class _Peer:
    def __init__(self, pid, control):
        self.pid = pid
        self.control = control

    def poll(self):
        return 1 if select.select([self.control], [], [], 0)[0] else None


@dataclass
class Turn:
    engine: object
    key: str
    verified: bool = False


@contextmanager
def lease(key, automatic, deadline, following):
    """Hold a verified worker for the whole turn. Never retry a submitted generation."""
    with ExitStack() as stack:
        try:
            s = stack.enter_context(_channel())
            s.settimeout(max(0.1, min(25.0, deadline - time.monotonic())))
            s.sendall((("auto " if automatic else "fixed ") + key).encode())
            data = _line(s)
            if data == ["memory"]:
                raise pm.PrivateUnavailable("There isn’t enough free memory on the Spark for that model.")
            if data == ["busy"]:
                raise pm.PrivateUnavailable("Another local Reply model is in use.")
            if len(data) != 3 or data[0] not in pm.MODEL_IDS or (not automatic and data[0] != key):
                raise pm.PrivateUnavailable("Could not verify the selected model.")
            actual, pid, directory = data
            if directory == "managed" and actual == "bolt" and pid == "0":
                import francis_bolt as engine
            else:
                if not re.fullmatch(r"francis-[a-z0-9_]{8}", directory) or int(pid) <= 1:
                    raise pm.PrivateUnavailable("Could not verify the model process.")
                engine = pm.PrivateModel(actual, deadline)
                engine._proc = _Peer(int(pid), s)
                engine._address = pm._RUN / directory / "model.sock"
                engine._ready()
                engine._stack = stack
                # Only matching prompt tokens in this single active slot can be reused.
                # Full role history is always resubmitted. No prompt archive or slot API.
                engine.reuse_prefix = True
        except pm.PrivateUnavailable:
            raise
        except ERRORS:
            raise pm.PrivateUnavailable("Could not prepare the local Reply model.") from None
        try:
            turn = Turn(engine, actual)
            yield turn
        finally:
            if isinstance(engine, pm.PrivateModel):
                engine._stack = None
        # Failures, including errors handled within respond, discard the worker.
        if not turn.verified:
            return
        try:
            prediction = following if automatic and actual == key and following in pm.MODEL_IDS else "-"
            s.sendall(f"done {prediction}".encode())
        except OSError:
            pass


@dataclass
class _Worker:
    proc: subprocess.Popen
    directory: str
    resources: ExitStack
    expires: float


def _warm_event(phase, key):
    # Losing a map update must never change a lease or launch decision.
    with suppress(Exception):
        import francis_activity

        francis_activity.emit("warmup", phase, engine=key)


class Pool:
    def __init__(self):
        self.workers = {}

    def drop(self, key):
        worker = self.workers.pop(key, None)
        if worker:
            worker.resources.close()

    def close(self):
        for k in list(self.workers):
            self.drop(k)

    def trim(self):
        for k, w in list(self.workers.items()):
            if w.proc.poll() is not None or w.expires <= time.monotonic():
                self.drop(k)
        for k in sorted(self.workers, key=lambda key: self.workers[key].expires):
            if pm._available() < (12288 if k == "flash" else 20480):
                self.drop(k)

    def _start(self, key):
        path = pm._model_path(key)
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="francis-", dir=pm._RUN)))
            proc = pm._reply_spawn(key, path, root / "model.sock")
            stack.callback(pm._stop, proc)
            self.workers[key] = _Worker(proc, root.name, stack.pop_all(), time.monotonic() + TTL[key])

    def acquire(self, key, *, automatic=False, speculate=False):
        """Only evict our own idle weights. Recheck real free memory after releasing them."""
        self.trim()
        if key in self.workers:
            self.workers[key].expires = time.monotonic() + TTL[key]
            return key
        if key == "bolt":
            import francis_models

            if francis_models._resident_bolt():
                return "managed"
        if speculate:
            # A prediction must never displace an engine or start a 125B load.
            if "flash" in self.workers or key == "flash" or pm._available() < pm.MIN_MIB[key] + 16384:
                return None
        elif key == "flash" or "flash" in self.workers or pm._available() < pm.MIN_MIB[key]:
            self.close()
        if pm._available() < pm.MIN_MIB[key]:
            if automatic and key == "flash":
                return self.acquire("qwen", automatic=True)
            if automatic and key == "qwen":
                return self.acquire("bolt")
            return None
        if not speculate:
            self._start(key)
            return key
        _warm_event("preparing", key)
        try:
            self._start(key)
        except Exception:
            _warm_event("unavailable", key)
            raise
        # The process was launched. Only a later lease verifies model readiness.
        _warm_event("complete", key)
        return key


def _alive(parentfd):
    return not STOP.exists() and not select.select([parentfd], [], [], 0)[0]


def _serve_one(pool, s, parentfd):
    s.settimeout(1)
    op, key = _line(s)
    if key not in pm.MODEL_IDS or op not in ("prepare", "open", "auto", "fixed"):
        return
    if op in ("open", "prepare"):
        s.sendall(b"accepted")
        if op == "open":
            # Auto waits for an actual request before displacing any live engine.
            if not pool.workers:
                pool.acquire(key, speculate=True)
        else:
            pool.acquire(key)
        return
    actual = pool.acquire(key, automatic=op == "auto")
    if actual is None:
        s.sendall(b"memory")
        return
    try:
        if actual == "managed":
            worker = None
            s.sendall(b"bolt 0 managed")
        else:
            worker = pool.workers[actual]
            s.sendall(f"{actual} {worker.proc.pid} {worker.directory}".encode())
        end = time.monotonic() + 135
        while _alive(parentfd) and time.monotonic() < end and pm._available() >= 8192:
            if worker and worker.proc.poll() is not None:
                break
            if select.select([s], [], [], 0.25)[0]:
                op, predicted = _line(s)
                if op == "done" and (predicted in pm.MODEL_IDS or predicted == "-"):
                    if actual in pool.workers:
                        pool.workers[actual].expires = time.monotonic() + TTL[actual]
                    if predicted in pm.MODEL_IDS and predicted != actual and _alive(parentfd):
                        with suppress(*ERRORS):
                            pool.acquire(predicted, speculate=True)
                    return
                break
    except ERRORS:
        pool.drop(actual)
        raise
    pool.drop(actual)


def _claim(stack, address, parentfd, client=None):
    """Wait for cleanup after a window exit. This only precedes model admission."""
    end = time.monotonic() + 8
    while _alive(parentfd):
        # No request can arrive before the startup acknowledgement. A closed
        # socket means that a speculative caller has already given up.
        if client is not None and select.select([client], [], [], 0)[0]:
            return "cancelled"
        with ExitStack() as attempt:
            try:
                pm._reserve(attempt)
            except pm.PrivateUnavailable:
                pass
            else:
                stack.enter_context(attempt.pop_all())
                return "ready"
        # A simultaneous right-click and Send can start two helpers for the
        # same UI. Join the winner before submitting any work.
        if address.exists():
            return "join"
        if time.monotonic() >= end:
            break
        time.sleep(0.08)
    return "busy"


def _serve(parent, parentfd, firstfd):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    address = _endpoint(parent)
    with ExitStack() as stack:
        first = stack.enter_context(socket.socket(fileno=firstfd))
        status = _claim(stack, address, parentfd, first)
        if status == "cancelled":
            return
        if status != "ready":
            first.sendall(status.encode())
            return
        if address.exists():
            st = address.lstat()
            if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
                return
            address.unlink()  # Dead supervisor. The global model lock is held.
        listener = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
        listener.bind(str(address))
        stack.callback(address.unlink, missing_ok=True)
        listener.listen(2)
        first.sendall(b"ready")
        pool = Pool()
        stack.callback(pool.close)
        client = first
        until = time.monotonic() + 5
        while _alive(parentfd):
            if client is not None:
                with client:
                    try:
                        _owner(client)
                        _serve_one(pool, client, parentfd)
                    except ERRORS:
                        pass
                client = None
                until = time.monotonic() + 3
            pool.trim()
            if not pool.workers and time.monotonic() >= until:
                break
            if select.select([listener], [], [], 0.4)[0]:
                client, _ = listener.accept()


if __name__ == "__main__" and sys.flags.isolated and sys.dont_write_bytecode:
    if sys.argv[1:] == ["--open"]:
        import francis_models as models

        if not STOP.exists():
            mode = models.read("mode")
            if mode == "auto":
                prepare("qwen" if models.read("last") == "qwen" else "bolt", opening=True, background=True)
            else:
                prepare(mode, background=True)
    else:
        _serve(*map(int, sys.argv[1:]))
