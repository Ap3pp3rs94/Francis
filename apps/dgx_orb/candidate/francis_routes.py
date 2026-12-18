"""Best-effort preload hints from recent, verified, automatic Reply turns only."""

from collections import Counter, namedtuple
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time

import francis_activity as activity
import francis_journal_sources as sources
import francis_models as models

CHAT = Path(__file__).resolve().parent / "runtime/conversation/messages.sqlite3"
_NAME = "routes.json"
_LIMIT = 64
_PAIR = ("bolt", "qwen")
_BUCKETS = ("tool", "continuation", "reasoning", "conversation")
_ERRORS = (OSError, ValueError, TypeError, OverflowError, RecursionError, RuntimeError, sqlite3.Error)
_Sample = namedtuple("_Sample", "token engine bucket hint ms window tick")


def _bucket(body, tools):
    if tools:
        return "tool"
    if models._FOLLOW.match(body.strip().replace("’", "'")):
        return "continuation"
    return "conversation" if models._level(body, tools) == "bolt" else "reasoning"


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _eligible(body, input_id):
    return (
        isinstance(body, str)
        and 0 < len(body) <= 2000
        and isinstance(input_id, str)
        and re.fullmatch("[a-f0-9]{32}", input_id)
    )


def _window():
    # Each single-turn helper has the Reply window as its parent.
    pid = os.getppid()
    started = activity._started(pid)
    if pid <= 1 or started is None:
        raise ValueError
    return _hash(f"{activity._boot()}:{pid}:{started}")


def _read():
    try:
        models._directory()
        path = models.STATE_DIR / _NAME
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return []
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if sources._verify(path, 16384)[2:4] != (info.st_dev, info.st_ino):
            raise ValueError
        data = json.loads(stream.read(16385))
    if type(data) is not list or len(data) > _LIMIT:
        raise ValueError
    rows = []
    for fields in data:
        if type(fields) is not list:
            raise ValueError
        r = _Sample(*fields)
        if (
            not all(re.fullmatch("[a-f0-9]{64}", value) for value in (r.token, r.window))
            or r.engine not in (*_PAIR, "flash")
            or r.bucket not in _BUCKETS
            or r.hint not in (None, *_PAIR)
            or type(r.ms) is not int
            or not 0 <= r.ms <= 180000
            or type(r.tick) is not int
            or not 0 <= r.tick < 2**48
        ):
            raise ValueError
        rows.append(r)
    return rows


@contextmanager
def _lock(create):
    models._directory(create=create)
    fd = os.open(models.STATE_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def _verified(rows, body=None, input_id=None, *, limit=_LIMIT):
    """Match only retained, unambiguous adjacent exchanges. No replay of old text."""
    before = sources._snapshot(CHAT)
    with closing(sqlite3.connect(CHAT.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        if sources._snapshot(CHAT) != before or db.execute(
            "SELECT type FROM sqlite_schema WHERE name='message'"
        ).fetchone() != ("table",):
            raise ValueError
        pending = """SELECT 1 FROM message WHERE input_id=? AND body=? AND author='You'
                     AND status='sending' AND reply_to IS NULL AND expires IS NULL"""
        if body is not None and not db.execute(pending, (input_id, body)).fetchone():
            raise ValueError
        recent = db.execute(
            "SELECT id,author,status,reply_to,expires,input_id FROM message ORDER BY id DESC LIMIT ?",
            (2 * limit + 2,),
        ).fetchall()
    if before != sources._snapshot(CHAT):
        raise ValueError
    replies = Counter(row[3] for row in recent)
    samples = {r.token: r for r in rows}
    found = []
    for answer, (num, author, status, parent, expiry, token) in zip(recent, recent[1:]):
        if (
            (author, status, parent, expiry) == ("You", "complete", None, None)
            and type(num) is int
            and num > 0
            and replies[num] == 1
            and answer == (num + 1, "Francis", "ready", num, None, None)
            and isinstance(token, str)
            and re.fullmatch("[a-f0-9]{32}", token)
            and (sample := samples.get(_hash(token)))
        ):
            found.append((num, sample))
    return found[::-1]


def _pairs(verified):
    # An intervening command, deleted turn, new window or long pause breaks the link.
    for (i, a), (j, b) in zip(verified, verified[1:]):
        if j == i + 2 and a.window == b.window and 0 <= b.tick - a.tick <= 120:
            yield a, b.engine


def plan(choice, body, tools, input_id, default):
    """Only suggest a compatible alternate. The supervisor still admits each load."""
    if not choice.automatic or choice.key not in _PAIR:
        return None
    fallback = default if default in _PAIR and default != choice.key else None
    if not _eligible(body, input_id):
        return fallback
    try:
        rows = _read()
        if len(rows) >= 4:
            bucket = _bucket(body, tools)
            observed = [
                key
                for r, key in _pairs(_verified(rows, body, input_id))
                if r.engine == choice.key and r.bucket == bucket
            ][-8:]
            for key in _PAIR:
                votes = observed.count(key)
                if votes >= 3 and 4 * votes >= 3 * len(observed):
                    return None if key == choice.key else key
    except _ERRORS:
        pass
    return fallback


def record(choice, body, tools, input_id, following, prepare_seconds):
    """Provisional until the parent successfully saves the matching exchange."""
    if not choice.automatic or choice.key not in (*_PAIR, "flash"):
        return
    if not _eligible(body, input_id):
        return
    if type(prepare_seconds) not in (int, float) or not 0 <= prepare_seconds <= 180:
        return
    try:
        hint = following if choice.key in _PAIR and following in _PAIR and following != choice.key else None
        sample = _Sample(
            _hash(input_id),
            choice.key,
            _bucket(body, tools),
            hint,
            round(prepare_seconds * 1000),
            _window(),
            int(time.clock_gettime(time.CLOCK_BOOTTIME)),
        )
        with _lock(create=True):
            rows = [r for _, r in _verified(_read(), body, input_id)]
            with tempfile.NamedTemporaryFile(dir=models.STATE_DIR, delete=False) as out:
                tmp = Path(out.name)
                try:
                    out.write(json.dumps((rows + [sample])[-_LIMIT:], separators=(",", ":")).encode())
                    out.flush()
                    os.replace(tmp, models.STATE_DIR / _NAME)
                finally:
                    tmp.unlink(missing_ok=True)
    except _ERRORS:
        pass  # Learning must never fail or retry a completed reply.


def summary():
    try:
        rows = _read()
        saved = _verified(rows) if rows else []
        if not saved:
            return "No verified automatic replies to learn from yet."
        hints = [r.hint == key for r, key in _pairs(saved) if r.hint]
        seconds = sum(r.ms for _, r in saved) / len(saved) / 1000
        matches = (
            f"{sum(hints)} of {len(hints)} preload hints matched the next model."
            if hints
            else "No preload hints with a verified next turn yet."
        )
        return f"Automatic replies sampled · {len(saved)}. Average model preparation · {seconds:.2f} s. {matches}"
    except _ERRORS:
        return "I can’t verify the local preload samples right now."


def forget():
    try:
        with _lock(create=False):
            (models.STATE_DIR / _NAME).unlink(missing_ok=True)
    except FileNotFoundError:
        pass
    except _ERRORS:
        return "I couldn’t clear the local preload samples."
    return "I cleared my preload samples. Your conversations and model setting are unchanged."
