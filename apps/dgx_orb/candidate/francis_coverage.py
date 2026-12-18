"""Local coverage confirmed by the owner, scoped to one exact Hermes revision.

The source board is never queried or changed here. Keep old entries visible to
the operator for cleanup, even when a task was archived or its source changed.
Only the caller holding a fresh board reading can apply a matching revision.
"""

from contextlib import contextmanager
from datetime import date
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time

from francis_horizon import _ID
from francis_shadow import _open_root


_SCOPES = ("default", "artcraft-repairs")
_FORMAT = "francis.coverage.1"
_MAX = 512
_LIMIT = 256 * 1024
_INVALID = "Private coverage records are unavailable. Check the folder and try again."
_CHANGED = "Coverage changed. Refresh before editing this record."


def _require(ok, message=_INVALID):
    if not ok:
        raise ValueError(message)


def _scope(scope):
    _require(type(scope) is str and scope in _SCOPES, "Choose a supported Hermes board.")


def _key(key):
    _require(type(key) is str and _ID.fullmatch(key), "Choose a valid board record.")


def _row(row):
    _require(type(row) is dict and set(row) == {"source", "owner", "due", "recorded", "change"})
    for key, size in (("source", 64), ("change", 24)):
        value = row[key]
        _require(type(value) is str and len(value) == size and re.fullmatch("[0-9a-f]+", value))
    _require(type(row["recorded"]) is int and 0 < row["recorded"] < 253402300800)
    owner, due = row["owner"], row["due"]
    _require(type(owner) is str and owner in ("", "self", "delegate"), "Choose a coverage option.")
    _require(type(due) is str and (owner or due), "Confirm coverage or a due date before saving.")
    if due:
        try:
            valid = len(due) == 10 and date.fromisoformat(due).isoformat() == due
        except ValueError:
            valid = False
        _require(valid, "Use a date in YYYY-MM-DD format.")


def _unique(items):
    data = dict(items)
    _require(len(data) == len(items))
    return data


def _private(info):
    _require(
        stat.S_ISREG(info.st_mode)
        and stat.S_IMODE(info.st_mode) == 0o600
        and info.st_uid == os.geteuid()
        and info.st_nlink == 1
    )


def _load(fd, name, scope):
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
    except FileNotFoundError:
        return {}
    with os.fdopen(handle, "rb") as stream:
        info = os.fstat(handle)
        _private(info)
        _require(0 < info.st_size <= _LIMIT)
        raw = stream.read(_LIMIT + 1)
        _require(len(raw) == info.st_size)
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        _require(
            type(data) is dict
            and set(data) == {"format", "scope", "rows"}
            and data["format"] == _FORMAT
            and data["scope"] == scope
        )
        rows = data["rows"]
        _require(type(rows) is dict and 0 < len(rows) <= _MAX)
        for key, row in rows.items():
            _key(key)
            _row(row)
        return rows
    except (TypeError, ValueError, RecursionError):
        raise ValueError(_INVALID) from None


@contextmanager
def _locked(root, scope, *, edit=False, create=False):
    _scope(scope)
    name = "coverage-" + scope + ".json"
    fd = None
    try:
        path = Path(root).absolute()
        _require(".." not in path.parts)
        fd = _open_root(path, create)
        if fd is None:
            yield None, name, {}
            return
        fcntl.flock(fd, (fcntl.LOCK_EX if edit else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield fd, name, _load(fd, name, scope)
    except BlockingIOError:
        raise ValueError("Coverage is busy. Try again.") from None
    except OSError:
        raise ValueError(_INVALID) from None
    finally:
        if fd is not None:
            os.close(fd)


def _commit(fd, name, scope, rows):
    # A crashed writer may have left an incomplete file. Clean it only under
    # the directory lock and never follow or replace an unexpected link.
    temp = "." + name + ".new"
    try:
        _private(os.stat(temp, dir_fd=fd, follow_symlinks=False))
        os.unlink(temp, dir_fd=fd)
    except FileNotFoundError:
        pass
    if rows:
        raw = json.dumps(dict(format=_FORMAT, scope=scope, rows=rows), sort_keys=True, separators=(",", ":")).encode()
        _require(len(raw) <= _LIMIT)
        handle = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(handle)
            os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            try:
                os.unlink(temp, dir_fd=fd)
            except FileNotFoundError:
                pass
    else:
        os.unlink(name, dir_fd=fd)
    os.fsync(fd)


def read(root: Path, scope: str) -> dict:
    """Return all saved rows for this scope. A read never creates storage."""
    with _locked(root, scope) as (_, _, rows):
        return rows


def save(root, scope, key, source, owner, due, *, expected):
    """Insert with expected=None or replace an exact prior row. Return the new row."""
    _key(key)
    if expected is not None:
        _row(expected)
    row = dict(source=source, owner=owner, due=due, recorded=int(time.time()), change=secrets.token_hex(12))
    _row(row)
    with _locked(root, scope, edit=True, create=expected is None) as (fd, name, rows):
        _require(rows.get(key) == expected, _CHANGED)
        _require(key in rows or len(rows) < _MAX, "Coverage is full. Remove old records first.")
        rows[key] = row
        _commit(fd, name, scope, rows)
    return row


def remove(root, scope, key, *, expected):
    """Remove the exact saved row, including a record no longer on the board."""
    _key(key)
    if expected is not None:
        _row(expected)
    with _locked(root, scope, edit=True) as (fd, name, rows):
        _require(key in rows and rows[key] == expected, _CHANGED)
        del rows[key]
        _commit(fd, name, scope, rows)
