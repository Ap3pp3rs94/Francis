"""One cancellable, low-priority local reflection after a quiet interval on the desktop."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import francis_activity as activity
import francis_private_model as pm
from francis_warm import STOP

QUIET = 90
COOLDOWN = 30 * 60
BUDGET = 65


class Idle:
    """Only timers and cancellation run on the GTK thread. Missed checks never queue."""

    def __init__(self):
        self.since = None
        self.next_check = 0
        self.cancel = threading.Event()
        self.worker = None
        self.closed = False

    def poll(self, *, now, enabled, busy):
        if self.closed or not enabled or busy:
            self.since = None
            self.cancel.set()
            return
        if self.since is None:
            self.since = now
        if now < max(self.since + QUIET, self.next_check) or self.worker and self.worker.is_alive():
            return
        self.next_check = now + COOLDOWN
        self.cancel = threading.Event()
        self.worker = threading.Thread(target=_watch, args=(self.cancel,), daemon=True, name="francis-idle")
        try:
            self.worker.start()
        except RuntimeError:
            self.worker = None

    def close(self):
        self.closed = True
        self.cancel.set()


def _watch(cancel):
    # The Python worker and its private model both use the Linux parent-death guard.
    python = "/usr/bin/python3"
    args = [python, "-IB", "-c", pm._LAUNCH, str(os.getpid()), python, "-IB", str(Path(__file__).resolve()), "--idle"]
    try:
        if cancel.is_set() or STOP.exists():
            return
        until = time.monotonic() + BUDGET
        with subprocess.Popen(
            args,
            cwd="/",
            env=dict(HOME=str(Path.home()), LANG="C.UTF-8", PATH="/usr/bin:/bin"),
            umask=0o077,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as child:
            while child.poll() is None:
                if cancel.wait(0.1) or STOP.exists() or time.monotonic() >= until:
                    child.terminate()
                    try:
                        child.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                    return
    except (OSError, subprocess.SubprocessError):
        return


def _reflect():
    import francis_judgment as judgment
    import francis_models as models
    import francis_reflection as reflection

    deadline = time.monotonic() + BUDGET
    if STOP.exists():
        return
    request = judgment.prepare_idle()
    if not request:
        return
    mode = models.read("mode")
    key = "qwen" if mode == "auto" else mode
    if key not in pm.MIN_MIB or STOP.exists():
        return
    if pm._available() < pm.MIN_MIB[key] + 16384:
        activity.emit("model", "waiting", engine=key)
        return
    terminal = "unavailable"
    activity.emit("model", "preparing", engine=key)
    try:
        # Do not displace warm weights or consult the host daemon.
        with pm.PrivateModel(key, deadline) as model:
            if STOP.exists() or models.read("mode") != mode:
                terminal = "cancelled"
                return
            activity.emit("model", "challenging", engine=key)
            reply = model.generate(
                request, max_tokens=512, temperature=0.25, timeout=BUDGET, response_format=reflection.FORMAT
            )
        row = reply["choices"][0]
        message = row["message"]
        terminal = "discarded"
        if row.get("finish_reason") != "stop" or any(
            message.get(k) for k in ("tool_calls", "function_call", "refusal")
        ):
            return
        raw = message.get("content")
        if isinstance(raw, str) and 0 < len(raw) <= 4000 and time.monotonic() < deadline:
            if models.read("mode") == mode and not STOP.exists():
                activity.emit("model", "comparing", engine=key)
                result = judgment.finish_idle(request, raw)
                if isinstance(result, str) and result.startswith("#"):
                    terminal = "complete"
            else:
                terminal = "cancelled"
    except SystemExit:
        terminal = "cancelled"
        raise
    finally:
        activity.emit("model", terminal, engine=key)


def _interrupt(*_):
    # Unwind the model context and release its socket and lock on foreground activity.
    raise SystemExit


if __name__ == "__main__" and sys.flags.isolated and sys.dont_write_bytecode and sys.argv[1:] == ["--idle"]:
    signal.signal(signal.SIGTERM, _interrupt)
    _reflect()
