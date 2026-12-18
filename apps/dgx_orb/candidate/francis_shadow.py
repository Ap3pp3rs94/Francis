"""Owner-initiated decision records on the DGX. No background collection.

Each scope has its own private snapshot. A recommendation is committed before a
decision can be recorded. The recommendation and decision date stay fixed.
The owner can explicitly correct the recorded choice and their reasoning.
Only an explicitly saved principle is eligible for reuse. It is context, never
permission to act. Corrections replace old text, and forgetting removes the
entire example from this store. Neither operation modifies the source task.
"""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import stat
import time


class ShadowError(ValueError):
    """A record cannot be read, created or changed safely."""


_FORMAT = "francis.shadow.v1"
_LIMIT = 4 * 1024 * 1024
_DIR = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
_BOUNDS = dict(
    scope=160,
    case_id=512,
    revision=256,
    id=32,
    title=512,
    recommendation=2048,
    reason=4096,
    choice=2048,
    choice_reason=4096,
    principle=2048,
    outcome=4096,
)
_IDS = {"scope", "case_id", "revision", "id"}
_TIMES = ("created_at", "decided_at", "updated_at")
_FIELDS = set(_BOUNDS).union(_TIMES, ("superseded", "version"))
_INVALID = "This decision history is damaged or unsupported. No changes were made."
_STALE = "This decision has changed. Refresh before continuing."


def _require(condition, message=_INVALID):
    if not condition:
        raise ShadowError(message)


def _text(field, value, *, optional=False):
    message = f"Invalid {field.replace('_', ' ')}. Limit {_BOUNDS[field]} characters."
    _require(type(value) is str and len(value) <= _BOUNDS[field], message)
    identifier = field in _IDS
    if identifier:
        _require(value == value.strip(), message)
    allowed = "" if identifier else "\t\n"
    _require(
        all(
            c in allowed or (ord(c) >= 32 and not 127 <= ord(c) <= 159 and not 0xD800 <= ord(c) <= 0xDFFF)
            for c in value
        ),
        message,
    )
    _require(optional or value.strip(), message)
    return value.strip()


def _validate(data, scope):
    _require(
        type(data) is dict
        and data.keys() == {"format", "scope", "entries"}
        and data["format"] == _FORMAT
        and data["scope"] == scope
    )
    rows = data["entries"]
    _require(type(rows) is list and len(rows) <= 4096)
    seen, cases, revisions = set(), set(), set()
    for r in rows:  # newest first
        _require(type(r) is dict and r.keys() == _FIELDS and r["scope"] == scope)
        for key in _BOUNDS:
            optional = key in ("choice", "choice_reason", "principle", "outcome")
            _require(_text(key, r[key], optional=optional) == r[key])
        _require(len(r["id"]) == 32 and r["id"] not in seen)
        _require(type(r["superseded"]) is bool and type(r["version"]) is int and r["version"] >= 1)
        _require(all(type(r[k]) in (int, float) and 0 <= r[k] < 1e12 and math.isfinite(r[k]) for k in _TIMES))
        _require(0 < r["created_at"] <= r["updated_at"])
        if r["choice"]:
            _require(not r["superseded"] and r["created_at"] <= r["decided_at"] <= r["updated_at"])
        else:
            _require(not any(r[k] for k in ("choice_reason", "principle", "outcome", "decided_at")))
            _require(r["superseded"] or r["case_id"] not in cases)
        ref = (r["case_id"], r["revision"])
        _require(ref not in revisions)
        revisions.add(ref)
        seen.add(r["id"])
        cases.add(r["case_id"])
    return rows


def _open_root(path, create):
    """Use descriptor-relative traversal, including for first-run creation."""
    fd = os.open("/", _DIR)
    try:
        for part in path.parts[1:]:
            _require(part != "..", "Choose a private decision directory.")
            try:
                child = os.open(part, _DIR, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    os.close(fd)
                    return None
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        _require(
            info.st_uid == os.geteuid() and info.st_mode & 0o777 == 0o700,
            "Decision storage needs a private owner-only folder.",
        )
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read(fd, name, scope):
    try:
        f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return []
    try:
        info = os.fstat(f)
        _require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and info.st_mode & 0o777 == 0o600
            and info.st_nlink == 1
            and 0 < info.st_size <= _LIMIT
        )
        with os.fdopen(f, "rb", closefd=False) as src:
            raw = src.read(_LIMIT + 1)
        _require(len(raw) == info.st_size)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise ShadowError(_INVALID) from exc
        return _validate(data, scope)
    finally:
        os.close(f)


def _write(fd, name, scope, rows):
    tmp = "." + name + ".tmp"
    # All writers hold the directory lock. Clear an interrupted write
    # without ever loading it as history or following links.
    try:
        os.unlink(tmp, dir_fd=fd)
    except FileNotFoundError:
        pass
    if not rows:
        os.unlink(name, dir_fd=fd)
    else:
        data = dict(format=_FORMAT, scope=scope, entries=rows)
        _require(len(rows) <= 4096, "Decision storage is full. Review older examples.")
        _validate(data, scope)
        raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        _require(len(raw) <= _LIMIT, "Decision storage is full. Review older examples.")
        f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(f, "wb") as dest:
                dest.write(raw)
                dest.flush()
                os.fsync(dest.fileno())
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            try:
                os.unlink(tmp, dir_fd=fd)
            except FileNotFoundError:
                pass
    os.fsync(fd)


def _touch(row):
    row["updated_at"] = max(row["updated_at"], time.time())
    row["version"] += 1


def _lookup(rows, key, expected_version):
    _text("id", key)
    for row in rows:
        if row["id"] == key:
            _require(
                expected_version is None or (type(expected_version) is int and row["version"] == expected_version),
                _STALE,
            )
            return row
    raise ShadowError("Decision unavailable in this workspace.")


def _correct_record(row, choice, reason):
    """Amend one confirmed record under its workspace lock. Never decide again."""
    _require(row["choice"] and not row["superseded"], "Record your decision first.")
    text = _text("choice", choice)
    why = _text("choice_reason", reason, optional=True)
    now = time.time()
    _require(row["updated_at"] <= now, "Check the clock before correcting this decision.")
    if (row["choice"], row["choice_reason"]) != (text, why):
        row.update(choice=text, choice_reason=why, updated_at=now, version=row["version"] + 1)
    return row


class ShadowStore:
    """Pass a dedicated local directory. Scope names are explicit and case-sensitive."""

    def __init__(self, root: Path):
        self.root = Path(root).absolute()

    @contextmanager
    def _session(self, scope, *, write=False, create=False):
        _text("scope", scope)
        name = "shadow-" + hashlib.sha256(scope.encode()).hexdigest() + ".json"
        fd = None
        try:
            fd = _open_root(self.root, create)
            if fd is None:
                yield []
                return
            op = fcntl.LOCK_EX if write else fcntl.LOCK_SH
            fcntl.flock(fd, op | fcntl.LOCK_NB)
            rows = _read(fd, name, scope)
            before = [r.copy() for r in rows] if write else None
            yield rows
            if write and before != rows:
                _write(fd, name, scope, rows)
        except BlockingIOError as exc:
            raise ShadowError("Decision storage is busy. Try again.") from exc
        except OSError as exc:
            raise ShadowError("Private decision storage unavailable. Check the folder and retry.") from exc
        finally:
            if fd is not None:
                os.close(fd)

    def begin(self, scope, case_id, revision, title, recommendation, reason):
        ref = (_text("case_id", case_id), _text("revision", revision))
        facts = dict(
            title=_text("title", title),
            recommendation=_text("recommendation", recommendation),
            reason=_text("reason", reason),
        )
        with self._session(scope, write=True, create=True) as rows:
            for r in rows:
                if (r["case_id"], r["revision"]) == ref:
                    _require(not r["superseded"] and all(r[k] == v for k, v in facts.items()), _STALE)
                    return r
            for r in rows:
                if r["case_id"] == case_id and not r["choice"] and not r["superseded"]:
                    r["superseded"] = True
                    _touch(r)
            now = time.time()
            row = dict(
                scope=scope,
                id=secrets.token_hex(16),
                case_id=case_id,
                revision=revision,
                **facts,
                choice="",
                choice_reason="",
                principle="",
                outcome="",
                version=1,
                created_at=now,
                decided_at=0.0,
                updated_at=now,
                superseded=False,
            )
            rows.insert(0, row)
            return row

    def decide(self, scope, id, revision, choice, reason="", principle="", *, expected_version=None):
        """Supply the current evidence revision, reading the source again before this call."""
        with self._session(scope, write=True) as rows:
            r = _lookup(rows, id, expected_version)
            _require(r["revision"] == _text("revision", revision) and not r["superseded"], _STALE)
            _require(not r["choice"], "This decision was already recorded.")
            r.update(
                choice=_text("choice", choice),
                choice_reason=_text("choice_reason", reason, optional=True),
                principle=_text("principle", principle, optional=True),
            )
            _touch(r)
            r["decided_at"] = r["updated_at"]
            return r

    def _edit(self, scope, key, field, value, expected_version):
        with self._session(scope, write=True) as rows:
            r = _lookup(rows, key, expected_version)
            _require(r["choice"], "Record your decision first.")
            text = _text(field, value, optional=(field == "principle"))
            if r[field] != text:
                r[field] = text
                _touch(r)
            return r

    def outcome(self, scope, id, text, *, expected_version=None):
        return self._edit(scope, id, "outcome", text, expected_version)

    def correct(self, scope, id, principle, *, expected_version=None):
        """Replace a confirmed principle or supply an empty string to revoke it."""
        return self._edit(scope, id, "principle", principle, expected_version)

    def forget(self, scope, id, *, expected_version=None):
        with self._session(scope, write=True) as rows:
            rows.remove(_lookup(rows, id, expected_version))
            return True

    def history(self, scope):
        with self._session(scope) as rows:
            return rows

    def principles(self, scope, case_id=None):
        """Only confirmed text. No reasons, source snapshots or cross-scope fallback."""
        if case_id is not None:
            _text("case_id", case_id)
        return list(
            dict.fromkeys(
                r["principle"]
                for r in self.history(scope)
                if r["principle"] and (case_id is None or r["case_id"] == case_id)
            )
        )
