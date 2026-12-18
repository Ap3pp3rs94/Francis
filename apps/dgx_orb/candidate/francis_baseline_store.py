"""One voluntary, private comparison per workspace. No automatic replacement."""

from contextlib import contextmanager
from datetime import date
import time
import hashlib
import json
import os
import re
import secrets
import stat

from francis_workspace import BASE, CHANGED, MAX_CASES, _load, _locked, _unique, digest, require

_LIMIT = 128 * 1024
_INVALID = "This comparison cannot be saved. Refresh the plan and try again."
_UNSAFE = "Comparison storage needs review. No record was replaced."
_EXISTS = "There is already a comparison here. Forget it before saving another."
_PENDING = "An incomplete comparison needs review. No record was replaced."
_CHANGED = "The comparison changed. Refresh and review before forgetting it."
_FIELDS = {"item", "revision", "status", "forecast", "period", "owner"}


def _paths(scope):
    path = "baseline-" + digest(scope) + ".json"
    return path, "." + path + ".new"


def _handoff_paths(scope):
    path = "handoffs-" + digest(scope) + ".json"
    return path, "." + path + ".new"


def _guard_handoffs(fd, scope):
    """Caller holds the workspace lock. Even an orphan blocks reuse."""
    path, pending = _handoff_paths(scope)
    if fd is not None:
        require(_stat(fd, pending) is None, "An incomplete handoff save needs review.")
        require(_stat(fd, path) is None, "Forget saved handoff reports in this workspace first.")


def _hash(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None


SUPPORTS_CAPTURE = True
SUPPORTS_LINKS = True
SUPPORTS_HANDOFFS = True


def _validate(data, scope):
    require(type(data) is dict and type(data.get("version")) is int and data["version"] in (1, 2, 3), _INVALID)
    fields = {"version", "scope", "start", "salt", "rows"}
    if data["version"] >= 2:
        fields.add("captured_at")
    require(
        set(data) == fields
        and type(data["scope"]) is str
        and data["scope"] == scope
        and type(data["start"]) is str
        and re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", data["start"])
        and type(data["salt"]) is str
        and re.fullmatch("[0-9a-f]{32}", data["salt"])
        and type(data["rows"]) is list
        and 1 <= len(data["rows"]) <= MAX_CASES,
        _INVALID,
    )
    try:
        start = date.fromisoformat(data["start"])
        if data["version"] >= 2:
            # Keep a record readable even after a time-zone change. Operational
            # comparisons independently require the exact DGX calendar date.
            stamp = data["captured_at"]
            delta = (start - date(1970, 1, 1)).days * 86400
            require(type(stamp) is int and 0 < stamp < 253402300800 and -86400 < stamp - delta < 172800, _INVALID)
    except ValueError:
        raise ValueError(_INVALID) from None
    seen = set()
    columns = _FIELDS | {"links"} if data["version"] == 3 else _FIELDS
    for row in data["rows"]:
        require(
            type(row) is dict
            and set(row) == columns
            and all(type(row[k]) is str for k in _FIELDS)
            and _hash(row["item"])
            and row["item"] not in seen
            and _hash(row["revision"])
            and row["status"] in ("blocked", "queued", "running", "unknown")
            and row["forecast"] in ("blocked", "away", "waiting", "unknown", "later", "covered")
            and row["period"] in ("within", "overdue", "later", "unknown")
            and row["owner"] in ("", "self", "delegate"),
            _INVALID,
        )
        seen.add(row["item"])
    if data["version"] == 3:
        import francis_return_links as direct

        direct.validate(data["rows"])
    return data


def _decode(raw, scope):
    try:
        return _validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique), scope)
    except (TypeError, ValueError, RecursionError, OverflowError):
        return None


def _stat(fd, path):
    try:
        return os.stat(path, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


@contextmanager
def _record(workspace, scope, name, *, edit=False, new=False, paths=_paths):
    require(
        type(scope) is str and (scope in BASE or re.fullmatch("org-[0-9a-f]{20}", scope)) and type(name) is str, CHANGED
    )
    with _locked(workspace.root, edit=edit, create=new) as fd:
        names = BASE if scope in BASE else _load(fd, None)
        require(names.get(scope) == name, CHANGED)
        path, pending = paths(scope)
        if fd is not None:
            require(_stat(fd, pending) is None, _PENDING)
        yield fd, path, pending


def _check(info):
    require(
        info is not None
        and stat.S_ISREG(info.st_mode)
        and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) == 0o600
        and info.st_nlink == 1
        and 0 <= info.st_size <= _LIMIT,
        _UNSAFE,
    )
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read(fd, path):
    info = _stat(fd, path) if fd is not None else None
    if info is None:
        return None
    ident = _check(info)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    with os.fdopen(os.open(path, flags, dir_fd=fd), "rb") as stream:
        require(_check(os.fstat(stream.fileno())) == ident, _UNSAFE)
        raw = stream.read(_LIMIT + 1)
        require(
            len(raw) == info.st_size
            and _check(os.fstat(stream.fileno())) == ident
            and _check(_stat(fd, path)) == ident,
            _UNSAFE,
        )
    return raw, hashlib.sha256(raw).hexdigest(), ident


def read(workspace, scope, name):
    """Return None if absent or (validated payload / None if damaged, exact-byte digest)."""
    with _record(workspace, scope, name) as (fd, path, _):
        result = _read(fd, path)
        if result is not None:
            raw, token, _ = result
            return _decode(raw, scope), token
    return None


def create(workspace, scope, name, payload, *, expected=None):
    """Publish only a fully written snapshot. Even a last-moment collision must fail."""
    _validate(payload, scope)
    if payload["version"] >= 2:
        from francis_baseline import capture_day

        stamp = payload["captured_at"]
        require(capture_day(stamp).isoformat() == payload["start"] and stamp <= time.time(), CHANGED)
    if payload["version"] == 3:
        from francis_baseline import checked_comparison

        require(expected is not None and expected.get("scope") == scope, CHANGED)
        checked_comparison(expected, payload, date.today(), saving=True)
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    require(len(raw) <= _LIMIT and _decode(raw, scope) is not None, _INVALID)
    with _record(workspace, scope, name, edit=True, new=True) as (fd, path, pending):
        _guard_handoffs(fd, scope)
        if expected is not None:
            require(
                expected["scope"] == scope
                and expected["name"] == name
                and expected["state"] == "current"
                and payload["start"] == date.today().isoformat(),
                CHANGED,
            )
            if payload["version"] >= 2:
                require(
                    type(expected.get("read_at")) in (int, float)
                    and stamp <= expected["read_at"] < stamp + 1
                    and expected["read_at"] <= time.time(),
                    CHANGED,
                )
            workspace._check_local(expected, _load(fd, scope))
        require(_stat(fd, path) is None, _EXISTS)
        _publish(fd, path, pending, raw)


def _publish(fd, path, pending, raw):
    """Caller holds the workspace lock and validates this payload and destination."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    with os.fdopen(os.open(pending, flags, 0o600, dir_fd=fd), "wb") as stream:
        original = os.fstat(stream.fileno())
        try:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            ready = os.fstat(stream.fileno())
            require(ready.st_size == len(raw) and _check(ready) == _check(_stat(fd, pending)), _UNSAFE)
            # link(2) never replaces an existing destination. The workspace
            # lock spans publication and cleanup. An interrupted pair of
            # names is deliberately refused by readers and by retirement.
            os.link(pending, path, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        finally:
            current = _stat(fd, pending)
            if current is not None and os.path.samestat(current, original):
                os.unlink(pending, dir_fd=fd)
        final = _stat(fd, path)
        _check(final)
        require(os.path.samestat(final, original), _UNSAFE)
        os.fsync(fd)


def forget(workspace, scope, name, digest_string):
    """Remove only the exact reviewed bytes, including a damaged private record."""
    require(_hash(digest_string), _CHANGED)
    with _record(workspace, scope, name, edit=True) as (fd, path, _):
        _guard_handoffs(fd, scope)
        _remove(fd, path, digest_string)


def _remove(fd, path, digest_string):
    """Compare and delete under the same exclusive lock, for both record kinds."""
    result = _read(fd, path)
    require(result is not None and secrets.compare_digest(result[1], digest_string), _CHANGED)
    require(_check(_stat(fd, path)) == result[2], _CHANGED)
    os.unlink(path, dir_fd=fd)
    os.fsync(fd)
