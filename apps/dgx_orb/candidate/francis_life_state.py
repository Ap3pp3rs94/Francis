"""Private journal index. Revalidate source records and saved files before reporting them."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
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
WORK_PHASES = ("rehearsing", "checking", "verifying", "writing", "archiving")
PHASES = ("preparing", "choosing", "reflecting", *WORK_PHASES)
_REPORT = re.compile(r"(?:atom-access|review|goal)-[0-9a-f]{16}\.md")
_WORK_FIELDS = ("plan", "expected", "observed", "verdict", "next", "when", "artifact", "digest")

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


def _valid_work(work):
    if (
        type(work) is not dict
        or set(work) != {"status", *_WORK_FIELDS}
        or work["status"] not in ("planned", "checking", "verified", "saved", "incomplete")
        or any(work[key] != "" and not valid_text(work[key]) for key in _WORK_FIELDS)
        or not all(work[key] for key in ("plan", "expected", "when"))
    ):
        return False
    if work["status"] == "saved":
        return bool(
            _REPORT.fullmatch(work["artifact"])
            and re.fullmatch("[a-f0-9]{64}", work["digest"])
            and work["observed"]
            and work["verdict"]
        )
    return not (work["artifact"] or work["digest"])


def work_file(work):
    """Only expose the original private report if its bytes still match."""
    if not work or not _valid_work(work) or work["status"] != "saved":
        return None
    try:
        _root()
        folder = ROOT / "work"
        _check(folder.lstat(), True)
        path = folder / work["artifact"]
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            _check(os.fstat(stream.fileno()))
            raw = stream.read(32769)
        if 0 < len(raw) <= 32768 and hashlib.sha256(raw).hexdigest() == work["digest"]:
            return path
    except _ERRORS:
        pass
    return None


def _display(work, active):
    if not work:
        return None
    record = {k: v for k, v in work.items() if k != "digest"}
    if work["status"] == "saved":
        path = work_file(work)
        if path:
            record["saved_at"] = path.stat(follow_symlinks=False).st_mtime
        else:
            record.update(
                status="incomplete", artifact="", next="The original private file is unavailable or has changed."
            )
    elif work["status"] in ("planned", "checking", "verified") and not active:
        record.update(status="incomplete", next="Work stopped without a verified file.")
    return record


def _validate(data):
    if (
        type(data) is not dict
        or set(data) - {"announced"} != {"start", "history", "paused_at", "slot", "turn", "work_enabled", "last_public"}
        or ("announced" in data and not re.fullmatch("[0-9a-f]{64}", data["announced"]))
        or type(data["work_enabled"]) is not bool
        or not _number(data["last_public"])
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
            or set(entry) - {"work"} != {"source", "at", "engine", "possibility", "check"}
            or ("work" in entry and not _valid_work(entry["work"]))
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
        or set(turn) - {"source"} != {"pid", "start", "at", "phase", "engine"}
        or ("source" in turn and not re.fullmatch("[a-f0-9]{64}", turn["source"]))
        or turn["phase"] not in PHASES
        or (turn["engine"] != "" if turn["phase"] in WORK_PHASES else turn["engine"] not in ENGINES)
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
    if isinstance(data, dict) and "work_enabled" not in data and "last_public" not in data:
        data.update(work_enabled=False, last_public=0)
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
            data = dict(start=now, history=[], paused_at=now, slot=-1, turn=None, work_enabled=False, last_public=0)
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
        # The redacted descriptions hide which venture or goal was reviewed.
        if row["kind"] == "goal" or "a venture test" in row["fact"]:
            display += (row["key"],)
        if display not in seen:
            yield row
            seen.add(display)


def candidates(data):
    from francis_goal_work import worksheet

    handled = {note["source"] for note in data["history"]}
    # Never infer the meaning of a conversation from its mere existence.
    return [
        r
        for r in _distinct(sources.read())
        if r["kind"] != "reply" and version(r) not in handled and (r["kind"] != "goal" or worksheet(r))
    ]


def entries(data, retained):
    index = {n["source"]: n for n in data["history"]}
    active = (current(data) or {}).get("source")
    result = []
    for row in _distinct(retained):
        key = version(row)
        note = index.get(key)
        result.append(
            dict(
                date=row["day"] or "Time unavailable",
                source=key,
                active=key == active,
                intent=sources.intent(row) if row["kind"] != "reply" else "",
                fact=row["fact"],
                outcome=row["outcome"],
                possibility=note["possibility"] if note else "",
                check=note["check"] if note else "",
                reviewed=clock.stamp(note["at"]) if note else "",
                work=_display(note.get("work"), active == key) if note else None,
            )
        )
    return sorted(result, key=lambda r: not bool(r["work"]))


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
            work_enabled=data["work_enabled"],
            engine=turn["engine"] if turn else "",
            entries=entries(data, _cache[2]),
            **clock.describe(data["start"], time.time(), data["paused_at"]),
        )
    except _ERRORS:
        return None
