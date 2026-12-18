"""Local, process-bound progress for a Spark rollout. No command text or output crosses to GTK."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

from francis_activity import _boot, _started

ROOT = Path.home() / ".local/share/francis/delivery"
_LABELS = {
    "test": ("Testing", "Tests passed", "Tests failed"),
    "install": ("Installing", "Files installed", "Install failed"),
    "verify": ("Verifying", "Install verified", "Verification failed"),
    "push": ("Pushing", "Awaiting GitHub check", "Push failed"),
    "remote": ("Checking GitHub", "GitHub confirmed", "GitHub unverified"),
}
_ERRORS = (ValueError, TypeError, KeyError, OSError, OverflowError, RecursionError)
_KEYS = ("installed", "pushed", "renderer")


def _private(path, *, create=False):
    if path.resolve() != path:
        raise ValueError
    if create:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError


def _file(fd):
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_nlink != 1:
        raise ValueError


def _load():
    _private(ROOT)
    with os.fdopen(os.open(ROOT / "status.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        _file(f.fileno())
        raw = f.read(2049)
    if len(raw) > 2048:
        raise ValueError
    row = json.loads(raw)
    if (
        row["step"] not in _LABELS
        or type(row["result"]) is not int
        or row["result"] not in (0, 1, 2)
        or any(type(row[k]) is not int or row[k] <= 0 for k in ("at", "pid", "start", "tick"))
        or any(not re.fullmatch(r"(?:[a-f0-9]{12})?", row[k]) for k in _KEYS)
    ):
        raise ValueError
    return row


def read():
    try:
        row = _load()
        labels = _LABELS[row["step"]]
        running = not row["result"]
        live = (
            running
            and _boot() == row["boot"]
            and _started(row["pid"]) == row["start"]
            and 0 <= time.monotonic_ns() - row["tick"] <= 10_000_000_000
        )
        return dict(
            active=labels[0] if live else "",
            status=("" if live else "Progress unavailable") if running else labels[row["result"]],
            when=time.strftime("%b %d · %H:%M %Z", time.localtime(row["at"])),
            **{key: row[key] for key in _KEYS},
        )
    except _ERRORS:
        return None


def _save(row):
    row.update(tick=time.monotonic_ns(), at=int(time.time()))
    with tempfile.NamedTemporaryFile("w", dir=ROOT, delete=False) as out:
        tmp = Path(out.name)
        try:
            json.dump(row, out)
            out.flush()
            os.replace(tmp, ROOT / "status.json")
        finally:
            tmp.unlink(missing_ok=True)


@contextmanager
def stage(step, *, revision="", renderer=""):
    """Wrap a real operation. Pulse only while its subprocess is running. Raise on failed checks."""
    if step not in _LABELS or (step in ("verify", "remote") and not re.fullmatch("[0-9a-f]{40}", revision)):
        raise ValueError
    if step == "verify" and not re.fullmatch("[a-f0-9]{12}", renderer):
        raise ValueError
    _private(ROOT, create=True)
    fd = os.open(ROOT / "writer.lock", os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR | os.O_NONBLOCK, 0o600)
    try:
        _file(fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        old = read() or {}
        pid = os.getpid()
        row = dict(
            step=step, result=0, boot=_boot(), pid=pid, start=_started(pid), **{k: old.get(k, "") for k in _KEYS}
        )
        if step == "install":
            row.update(installed="", renderer="")
        _save(row)
        try:
            yield lambda: _save(row)
        except BaseException:
            row["result"] = 2
            raise
        else:
            if step == "verify":
                row.update(installed=revision[:12], renderer=renderer)
            elif step == "remote":
                row.update(pushed=revision[:12])
            row["result"] = 1
        finally:
            _save(row)
    finally:
        os.close(fd)
