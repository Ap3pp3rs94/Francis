"""A private index of proposed checks. Facts are always re-read from retained source records."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import time

from francis_activity import _started
import francis_life_clock as clock
import francis_journal_sources as sources

ROOT = Path.home() / ".local/share/francis/life-journal"
HISTORY = 24
LIMIT = 196608
ENGINES = ("qwen", "bolt", "flash")
PHASES = ("preparing", "choosing", "reflecting")

_ERRORS = (OSError, ValueError, TypeError, OverflowError, KeyError, RecursionError)


def _check(info, directory=False):
    shape = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not shape or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Life storage must be private.")


def _root(create=False):
    if ROOT.resolve() != ROOT:
        raise ValueError("Invalid location.")
    if create:
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check(ROOT.lstat(), True)


def lock(name, *, create=True):
    _root(create)
    flags = os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(ROOT / name, flags | (os.O_CREAT if create else 0), 0o600)
    try:
        _check(os.fstat(fd))
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def watching():
    try:
        fd = lock("watch.lock", create=False)
    except BlockingIOError:
        return True
    except _ERRORS:
        return False
    os.close(fd)
    return False


def _number(n):
    return type(n) in (int, float) and math.isfinite(n) and n >= 0


def valid_text(value):
    return (
        type(value) is str
        and 1 <= len(value.strip()) <= len(value) <= 320
        and value.isprintable()
        and not any(mark in value for mark in ("<", ">", "://", "`"))
    )


def _validate(data):
    if (
        type(data) is not dict
        or set(data) != {"start", "history", "paused_at", "slot", "turn"}
        or not _number(data["start"])
        or not _number(data["paused_at"])
        or type(data["slot"]) is not int
        or data["slot"] < -1
        or type(data["history"]) is not list
        or len(data["history"]) > HISTORY
    ):
        raise ValueError("Unknown journal state.")
    for entry in data["history"]:
        if (
            type(entry) is not dict
            or set(entry) != {"source", "at", "engine", "possibility", "check"}
            or not _number(entry["at"])
            or entry["engine"] not in ENGINES
            or not valid_text(entry["source"])
            or len(entry["source"]) != 64
            or not all(valid_text(entry[k]) for k in ("possibility", "check"))
        ):
            raise ValueError("Invalid index entry.")
    turn = data["turn"]
    if turn is not None and (
        type(turn) is not dict
        or set(turn) != {"pid", "start", "at", "phase", "engine"}
        or turn["phase"] not in PHASES
        or turn["engine"] not in ENGINES
        or not _number(turn["at"])
        or type(turn["pid"]) is not int
        or not 0 < turn["pid"] < 2**31
        or type(turn["start"]) is not int
        or turn["start"] < 0
    ):
        raise ValueError("Invalid live step.")


def read():
    try:
        _root()
        fd = os.open(ROOT / "life.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        _check(info)
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Journal too large.")
    data = json.loads(raw)
    _validate(data)
    return data


@contextmanager
def edit():
    # Never hold this lock across inference. An explicit pause supersedes a pending choice.
    fd = lock("edit.lock")
    try:
        data = read()
        if data is None:
            now = time.time()
            data = dict(start=now, history=[], paused_at=now, slot=-1, turn=None)
        yield data
        _validate(data)
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) > LIMIT:
            raise ValueError("Journal too large.")
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as out:
            tmp = Path(out.name)
            try:
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
                os.replace(tmp, ROOT / "life.json")
            finally:
                tmp.unlink(missing_ok=True)
    finally:
        os.close(fd)


def current(data):
    turn = data["turn"]
    if turn and 0 <= time.time() - turn["at"] <= 125 and _started(turn["pid"]) == turn["start"]:
        return turn
    return None


def set_paused(data, paused):
    now = time.time()
    if paused and not data["paused_at"]:
        data.update(paused_at=now, turn=None)
    elif not paused and data["paused_at"]:
        data["start"] += max(0, now - data["paused_at"])
        data["paused_at"] = 0


def version(row):
    """A changed outcome becomes new evidence and invalidates the old proposal."""
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()


def _distinct(rows):
    # Timestamps aren't available for Reply. Keep each source's own order,
    # merging identical summaries, with dated evidence before undated replies.
    seen = set()
    for row in sorted(rows, key=lambda r: not bool(r["day"])):
        display = row["day"], row["fact"], row["outcome"]
        if display not in seen:
            yield row
            seen.add(display)


def candidates(data):
    handled = {note["source"] for note in data["history"]}
    # Never infer the meaning of a conversation from its mere existence.
    return [r for r in _distinct(sources.read()) if r["kind"] != "reply" and version(r) not in handled]


def entries(data, retained):
    index = {n["source"]: n for n in data["history"]}
    result = []
    for row in _distinct(retained):
        key = version(row)
        note = index.get(key)
        result.append(
            dict(
                date=row["day"] or "Time unavailable",
                fact=row["fact"],
                outcome=row["outcome"],
                possibility=note["possibility"] if note else "",
                check=note["check"] if note else "",
                reviewed=clock.stamp(note["at"]) if note else "",
            )
        )
    return result


_cache = None


def view(*, fresh=False):
    """Reading does not review anything or emit activity."""
    global _cache
    try:
        data = read()
        if data is None:
            return None
        turn = current(data)
        phase = "paused" if data["paused_at"] else turn["phase"] if turn else "waiting" if watching() else "offline"
        # Map paints may run dozens of times per second. Read the process
        # marker independently of the slower, read-only journal query.
        now = time.monotonic()
        if fresh or not _cache or not 0 <= now - _cache[0] < 1 or _cache[1] != ROOT:
            _cache = now, ROOT, sources.read()
        return dict(
            phase=phase,
            engine=turn["engine"] if turn else "",
            entries=entries(data, _cache[2]),
            **clock.describe(data["start"], time.time(), data["paused_at"]),
        )
    except _ERRORS:
        return None
