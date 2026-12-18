"""A private conversation chosen by the operator. No desktop history or actions."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date
import json
import os
import re
import secrets
import stat
import subprocess
import threading
import time
import unicodedata

import francis_counsel as counsel
from francis_workspace import BASE, _load, _locked, _unique, digest, require

MAX = 48
QUESTION = 800
ANSWER = 1400
CONTEXT = 4
LIMIT = 512 * 1024
INVALID = "I could not verify this saved chat. No entries were used."
STALE = "This chat or workspace changed. Reopen it before continuing."
FULL = "This workspace holds 48 saved exchanges. Forget one before saving another."
BUSY = "Local Nemotron is busy. Your draft is still here. I didn’t retry."
OFFLINE = "Local Nemotron is unavailable. Your draft is still here."
NO_ANSWER = "I couldn’t verify the reply. Please try a shorter question."
EMPTY = "Use a question of up to 800 characters on one line."


def _text(s, limit, multi=False):
    return (
        type(s) is str
        and 0 < len(s) <= limit
        and s == s.strip()
        and all((multi and c == "\n") or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in s)
    )


def _scope(s):
    return type(s) is str and (s in BASE or bool(re.fullmatch("org-[0-9a-f]{20}", s)))


@dataclass(frozen=True, slots=True, repr=False)
class Turn:
    id: str
    scope: str
    when: int
    question: str
    answer: str

    @classmethod
    def make(cls, scope, question, answer):
        return cls(secrets.token_hex(16), scope, int(time.time()), question, answer).check(scope)

    def check(self, scope):
        require(
            _scope(scope)
            and type(self.scope) is str
            and self.scope == scope
            and type(self.id) is str
            and bool(re.fullmatch("[a-f0-9]{32}", self.id))
            and type(self.when) is int
            and 0 < self.when < 253402214400
            and _text(self.question, QUESTION)
            and _text(self.answer, ANSWER, True),
            INVALID,
        )
        return self


def paths(scope):
    require(_scope(scope), STALE)
    path = "room-" + digest(scope) + ".json"
    return path, "." + path + ".new"


def _stat(fd, path):
    if fd is None:
        return None
    try:
        s = os.stat(path, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    require(
        stat.S_ISREG(s.st_mode)
        and s.st_uid == os.geteuid()
        and s.st_nlink == 1
        and stat.S_IMODE(s.st_mode) == 0o600
        and 0 < s.st_size <= LIMIT,
        INVALID,
    )
    return s.st_dev, s.st_ino, s.st_ctime_ns, s.st_mtime_ns, s.st_size


@contextmanager
def _open(model, scope, name, *, edit=False, create=False):
    path, pending = paths(scope)
    with _locked(model.root, edit=edit, create=create) as fd:
        require(type(name) is str and (BASE if scope in BASE else _load(fd, None)).get(scope) == name, STALE)
        require(_stat(fd, pending) is None, INVALID)
        yield fd, path, pending, _stat(fd, path)


def _rows(fd, path, token, scope):
    if not token:
        return ()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd), "rb") as src:
        s = os.fstat(src.fileno())
        require((s.st_dev, s.st_ino) == token[:2], INVALID)
        raw = src.read(LIMIT + 1)
    require(len(raw) == token[-1] and _stat(fd, path) == token, INVALID)
    try:
        payload = json.loads(raw.decode(), object_pairs_hook=_unique)
        require(
            type(payload) is dict
            and set(payload) == {"format", "scope", "rows", "checksum"}
            and payload["scope"] == scope
            and payload["format"] == "rooms.1",
            INVALID,
        )
        rows = payload["rows"]
        require(type(rows) is list and 0 < len(rows) <= MAX and payload["checksum"] == digest([scope, rows]), INVALID)
        pairs = tuple(Turn(**row).check(scope) for row in rows)
        require(len({t.id for t in pairs}) == len(pairs), INVALID)
        return pairs
    except (ValueError, TypeError, RecursionError, OverflowError, KeyError):
        raise ValueError(INVALID) from None


def token_now(model, scope, name):
    with _open(model, scope, name) as (_, __, ___, token):
        return token


def read(model, scope, name):
    with _open(model, scope, name) as (fd, path, _, token):
        return _rows(fd, path, token, scope), token


def _write(fd, path, pending, token, scope, turns):
    if not turns:
        require(token and token == _stat(fd, path), STALE)
        os.unlink(path, dir_fd=fd)
        os.fsync(fd)
        return None
    rows = [asdict(t) for t in turns]
    raw = json.dumps(
        dict(format="rooms.1", scope=scope, rows=rows, checksum=digest([scope, rows])),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    require(0 < len(raw) <= LIMIT, FULL)
    dest = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    with os.fdopen(dest, "wb") as f:
        initial = os.fstat(dest)
        try:
            f.write(raw)
            f.flush()
            os.fsync(dest)
            require(_stat(fd, pending)[:2] == (initial.st_dev, initial.st_ino) and _stat(fd, path) == token, STALE)
            os.replace(pending, path, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            try:
                current = os.stat(pending, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                current = None
            if current and os.path.samestat(initial, current):
                os.unlink(pending, dir_fd=fd)
    os.fsync(fd)
    new = _stat(fd, path)
    require(new and new[:2] == (initial.st_dev, initial.st_ino), STALE)
    return new


def commit(model, scope, name, token, turn):
    require(type(turn) is Turn, INVALID)
    turn.check(scope)
    with _open(model, scope, name, edit=True, create=True) as (fd, path, pending, current):
        require(current == token, STALE)
        rows = _rows(fd, path, current, scope)
        require(len(rows) < MAX, FULL)
        require(not any(t.id == turn.id for t in rows), STALE)
        return _write(fd, path, pending, current, scope, rows + (turn,))


def forget(model, scope, name, token, uid=None):
    with _open(model, scope, name, edit=True) as (fd, path, pending, current):
        require(current and current == token, STALE)
        rows = _rows(fd, path, current, scope)
        keep = tuple(t for t in rows if uid is not None and uid != t.id)
        require(len(keep) < len(rows), STALE)
        return _write(fd, path, pending, current, scope, keep)


SYSTEM = """You are Francis in a private conversation on the owner's DGX. Speak naturally, directly and briefly.
Respond to the new question. Earlier exchanges are dated background only. They may be out of date.
Distinguish the operator's words from your own suggestions. Ask only if an essential fact is missing.
Use the supplied chat context only. You cannot inspect the desktop, retrieve records, use tools, send messages,
change anything or authorize actions here. Never claim to have done so. Never invent past exchanges.
Return JSON with the single key "answer", a plain text reply under 1100 characters."""


def context(scope, turns, question):
    """The UI previews the same bounded suffix the local model will see."""
    require(_scope(scope) and type(turns) is tuple and len(turns) <= 24, INVALID)
    require(_text(question, QUESTION), EMPTY)
    for t in turns:
        require(type(t) is Turn, STALE)
        t.check(scope)
    selected = []
    budget = 18500 - len(json.dumps(question, ensure_ascii=False).encode())
    for t in reversed(turns[-CONTEXT:]):
        size = len(json.dumps([t.question, t.answer], ensure_ascii=False).encode()) + 180
        if size > budget:
            break
        budget -= size
        selected.insert(0, t)
    return tuple(selected)


def prompt(scope, turns, question):
    prior = context(scope, turns, question)
    messages = [dict(role="system", content=SYSTEM + " Today is " + date.today().isoformat() + ".")]
    for t in prior:
        day = date.fromtimestamp(t.when).isoformat()
        messages.append(dict(role="user", content="[" + day + "] " + t.question))
        messages.append(dict(role="assistant", content=t.answer))
    messages.append(dict(role="user", content=question))
    return messages


def parse(data):
    require(
        type(data) is dict
        and data["model"] == counsel.bolt.MODEL
        and type(data["choices"]) is list
        and len(data["choices"]) == 1,
        NO_ANSWER,
    )
    choice = data["choices"][0]
    message = choice["message"]
    require(
        choice["finish_reason"] == "stop"
        and type(message) is dict
        and message["role"] == "assistant"
        and not any(message.get(k) for k in ("tool_calls", "function_call", "refusal"))
        and type(message["content"]) is str
        and len(message["content"]) <= 4096,
        NO_ANSWER,
    )
    obj = json.loads(message["content"], object_pairs_hook=_unique)
    require(type(obj) is dict and set(obj) == {"answer"} and type(obj["answer"]) is str, NO_ANSWER)
    answer = obj["answer"].strip()
    require(_text(answer, ANSWER, True), NO_ANSWER)
    return answer


def ask(model, scope, name, token, turns, question, stop):
    """One turn, read-only. Nothing persists unless the operator saves a specific exchange."""
    end = time.monotonic() + 82
    hive = counsel.hive

    def verify():
        hive.check_stop(stop, end)
        require(token_now(model, scope, name) == token, STALE)

    try:
        verify()
        messages = prompt(scope, turns, question)
        with hive.exclusive():
            hive.guard(hive.capacity(), "capacity")
            verify()
            try:
                reply = counsel.request(messages, stop, verify, end, conversation=True)
            except getattr(counsel.bolt, "RateLimited", ()):
                verify()
                return BUSY
            verify()
            try:
                result = Turn.make(scope, question, parse(reply))
            except (ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError):
                return NO_ANSWER
            verify()
            return result
    except hive.ReviewError as e:
        return hive.PROBLEM.get(e.code, OFFLINE)
    except (subprocess.SubprocessError, OSError):
        return OFFLINE
    except (ValueError, TypeError, KeyError, RuntimeError):
        return STALE


class Job:
    def __init__(self, *args):
        self.cancel = threading.Event()
        self.done = threading.Event()
        self.answer = OFFLINE

        def run():
            try:
                self.answer = ask(*args, self.cancel)
            except Exception:
                self.answer = OFFLINE
            finally:
                self.done.set()

        self.worker = threading.Thread(target=run, name="francis-workspace-chat", daemon=True)

    def start(self):
        self.worker.start()
