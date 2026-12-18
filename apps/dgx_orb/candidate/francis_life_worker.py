"""Run a single low-priority journal review when the local Orb has been quiet."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import time

_HERE = Path(__file__).resolve()
if __name__ == "__main__":
    sys.path.insert(0, str(_HERE.parent))

import francis_activity as activity  # noqa: E402
from francis_private_model import _LAUNCH  # noqa: E402
from francis_warm import STOP  # noqa: E402
from orb_bubble_motion import read_live_status  # noqa: E402

QUIET = 8
BUDGET = 120
_PYTHON = "/usr/bin/python3"


def _available(now, *, checking_model=False):
    try:
        STOP.lstat()  # Even a dangling pause marker means stop.
    except FileNotFoundError:
        pass
    else:
        return False
    status = read_live_status(STOP.parents[1] / "overlay-galaxy-status.json")
    if not status or status.get("snapshot_error") is not False or status.get("renderer_reload_error"):
        return False
    stamp = status.get("activity_last_refresh_mono")
    if type(stamp) not in (int, float) or not 0 <= now - stamp <= 6:
        return False
    return not any(row["live"] and not (checking_model and row["lane"] == "model") for row in activity.read())


def _environment():
    return dict(HOME=str(Path.home()), LANG="C.UTF-8", PATH="/usr/bin:/bin")


def _launch():
    # The same parent-death guard as idle reflection also lowers the step's priority.
    return subprocess.Popen(
        [_PYTHON, "-IB", "-c", _LAUNCH, str(os.getpid()), _PYTHON, "-IB", str(_HERE), "--step"],
        cwd="/",
        env=_environment(),
        umask=0o077,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class Watch:
    def __init__(self, life):
        self.life = life
        self.child = self.since = None
        self.retry = 0
        self.sending = False

    def chat_state(self, state):
        self.sending = state == "sending"
        if self.sending:
            self.cancel()

    def cancel(self):
        child = self.child
        if child is not None:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            self.child = None
        self.since = None

    def poll(self, now):
        """The persisted deadline controls the pace. Polling never advances simulated time."""
        if self.child is not None:
            result = self.child.poll()
            if result is not None:
                self.child = None
                self.retry = now + (60 if result else 0)
                return 5
            if now >= self.deadline or self.life.paused() or not _available(now):
                if now >= self.deadline:
                    self.retry = now + 60
                self.cancel()
                return 2
            return 0.1
        if self.sending or now < self.retry or not self.life.due():
            self.since = None
            return 5
        if not _available(now):
            self.since = None
            return 2
        if self.since is None:
            self.since = now
        if now < self.since + QUIET:
            return 1
        self.since = None
        self.deadline = now + BUDGET
        self.child = _launch()
        return 0.1


def _run(life):
    from gi.repository import GLib, Gio  # noqa: F401
    import francis_chat_state
    import francis_growth as growth
    import francis_learning_reply as learning

    watch = Watch(life)
    publisher = growth.Publisher(life)
    publisher.attach(GLib)
    loop = GLib.MainLoop()
    notify_after = 0.0

    def tick():
        nonlocal notify_after
        try:
            prior = watch.child
            delay = watch.poll(time.monotonic())
            if publisher.listener:
                publisher.refresh()
            now = time.monotonic()
            if not watch.child and not watch.sending and (prior or now >= notify_after) and _available(now):
                notify_after = now + 60
                if not learning.reconcile():
                    life.announce()
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            watch.cancel()
            delay = 30
        GLib.timeout_add(round(delay * 1000), tick)
        return False

    francis_chat_state.observe(watch)
    for sig in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, loop.quit)
    try:
        tick()
        loop.run()
    finally:
        watch.cancel()


def _watch(life):
    try:
        fd = life.watch_lock()
    except (OSError, ValueError):
        return 1
    try:
        _run(life)
        return 0
    finally:
        os.close(fd)


if __name__ == "__main__":
    if not sys.flags.isolated or not sys.dont_write_bytecode or sys.argv[1:] not in (["--watch"], ["--step"]):
        raise SystemExit(2)
    os.chdir("/")
    os.umask(0o077)
    env = _environment()
    if sys.argv[1] == "--watch":
        for key in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"):
            if key in os.environ:
                env[key] = os.environ[key]
    os.environ.clear()
    os.environ.update(env)
    import francis_life

    if sys.argv[1] == "--step":
        raise SystemExit(0 if francis_life.step() else 1)
    raise SystemExit(_watch(francis_life))
