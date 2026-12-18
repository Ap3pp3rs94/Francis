"""Private operator reports, one per saved forecast item, never task events.

The timestamp is when the operator recorded the report. It does not date
an outside conversation or establish that anybody took over the work.
"""

from datetime import date
import hashlib
import json
import os
import re
import secrets
import time

import francis_baseline as baseline
import francis_baseline_store as files
import francis_recap as recap
import francis_retire as retirement
from francis_shadow import _open_root
from francis_workspace import BOARDS, CHANGED, MAX_CASES, _load, _unique, require

_STALE = "The handoff report changed. Refresh before continuing."
_INVALID = "Review the saved handoff reports before making another change."
_STATES = ("accepted", "declined", "pending")
_SOURCES = ("conversation", "message", "update")


def paths(scope):
    return files._handoff_paths(scope)


def _supported():
    require(
        getattr(files, "SUPPORTS_HANDOFFS", False) and getattr(retirement, "SUPPORTS_HANDOFFS", False),
        "Reopen Francis to manage handoff reports.",
    )


def _codes(state, source):
    return type(state) is str and state in _STATES and type(source) is str and source in _SOURCES


def _forecast(fd, scope):
    """Read the comparison inside the existing workspace transaction."""
    if fd is None:
        return None
    path, pending = files._paths(scope)
    if files._stat(fd, pending) is not None:
        return None
    record = files._read(fd, path)
    if record is not None:
        data = files._decode(record[0], scope)
        if data is not None:
            return data, record[1]
    return None


def _decode(raw, forecast):
    if forecast is None:
        return None
    saved, token = forecast
    try:
        data = json.loads(raw.decode("ascii"), object_pairs_hook=_unique)
        require(
            type(data) is dict
            and data.keys() == {"version", "scope", "baseline", "change", "rows"}
            and type(data["version"]) is int
            and data["version"] == 1
            and data["scope"] == saved["scope"]
            and data["baseline"] == token
            and re.fullmatch("[0-9a-f]{24}", data["change"])
            and type(data["rows"]) is dict
            and 0 < len(data["rows"]) <= MAX_CASES
            and data["rows"].keys() <= {r["item"] for r in saved["rows"]},
            _INVALID,
        )
        start = date.fromisoformat(saved["start"])
        now = time.time()
        for row in data["rows"].values():
            require(
                type(row) is dict
                and row.keys() == {"state", "source", "revision", "stamp"}
                and _codes(row["state"], row["source"])
                and files._hash(row["revision"])
                and type(row["stamp"]) is int
                and 0 < row["stamp"] <= now
                and row["stamp"] >= saved.get("captured_at", 0)
                and date.fromtimestamp(row["stamp"]) >= start,
                _INVALID,
            )
        return data
    except (ValueError, TypeError, OverflowError, OSError, RecursionError):
        return None


def read(model, scope, name):
    """Return a digest even for an unreadable report so it can be forgotten."""
    _supported()
    with files._record(model, scope, name, paths=paths) as (fd, path, _):
        record = files._read(fd, path)
        if record is None:
            return None, None
        try:
            forecast = _forecast(fd, scope)
        except (OSError, ValueError):
            forecast = None
        return _decode(record[0], forecast), record[1]


def _clock(view, brief):
    now = time.time()
    require(
        type(now) in (int, float)
        and 0 < now < 253402300800
        and type(view.get("read_at")) in (int, float)
        and 0 < view["read_at"] <= brief.captured <= now
        and now - brief.captured < recap.LIMIT
        and 0 < brief.deadline - time.monotonic() <= recap.LIMIT
        and date.fromtimestamp(view["read_at"]) == date.fromtimestamp(now) == date.today(),
        recap.STALE,
    )
    return int(now)


def _verify(model, view, brief, window, position, *, saving=False):
    _supported()
    require(
        type(view) is dict
        and type(brief) is recap.Brief
        and type(window) is recap.Window
        and window.scope == brief.scope == view.get("scope")
        and type(window.matches) is frozenset
        and type(view.get("items")) is dict
        and window.matches <= view["items"].keys()
        and type(brief.since) is tuple
        and type(position) is int
        and 1 <= position <= len(brief.since),
        CHANGED,
    )
    # Rebuild the full interval, including historical corrections that leave
    # the latest status alone. Fence that read on both sides for a write.
    fence = _evidence(model, view, window) if saving else None
    window.validate(model, view, brief)
    _clock(view, brief)
    return fence


def _resolve(model, fd, view, brief, window, position, forecast):
    require(forecast and forecast[1] == brief.saved == window.token, CHANGED)
    saved, _ = forecast
    model._check_local(view, _load(fd, view["scope"]))
    state, start, changes = recap._compare(view, forecast, date.fromtimestamp(brief.captured))
    require(
        state == "current"
        and start == window.start
        and changes == brief.since
        and saved.get("captured_at") == window.captured_at,
        CHANGED,
    )
    item = saved["rows"][position - 1]["item"]
    delta = changes[position - 1]
    key = delta.key
    if key is None or key in window.identity_uncertain or delta.status not in ("queued", "blocked", "running"):
        return item, None
    require(key in window.matches and sum(d.key == key for d in changes) == 1, CHANGED)
    case = view["items"][key]
    if not case["local"] and not case.get("source_key"):
        return item, None
    # The saved item tag is the durable identity, including for legacy
    # matches. Bind the report to the *current* entire prerequisite graph.
    reading = baseline._reading(view, start, saved["salt"])
    revision = next(row["revision"] for current, row in reading if current["id"] == key)
    return item, revision


def match(model, view, brief, window, position):
    _verify(model, view, brief, window, position)
    scope = view["scope"]
    with files._record(model, scope, view["name"]) as (fd, _, __):
        result = _resolve(model, fd, view, brief, window, position, _forecast(fd, scope))
        _clock(view, brief)
        return result


def _identity(root, name):
    """Only metadata. The workspace transaction must not reacquire other locks."""
    fd = _open_root(root, False)
    if fd is None:
        return None
    try:
        info = files._stat(fd, name)
        if info is not None:
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    finally:
        os.close(fd)


def _evidence(model, view, window):
    """Fence other scoped stores and dated board rows across lock acquisition."""
    scope = view["scope"]
    require(type(scope) is str and type(window.captured) in (int, float), CHANGED)
    shadow = "shadow-" + hashlib.sha256(scope.encode()).hexdigest() + ".json"
    memory = _identity(model.memory.root, shadow)
    if scope not in BOARDS:
        return memory, None, None
    coverage = _identity(model.root / "coverage", "coverage-" + scope + ".json")
    board = frozenset(k for k in window.matches if not view["items"][k]["local"])
    versions = {r["id"]: r["revision"] for r in view["cases"] if not r["local"]}
    if board:
        values = recap.horizon.window_events(model.home, scope, board, window.start, window.until)
        require(values[0] >= window.captured and values[1] == versions, CHANGED)
        return memory, coverage, values[1:]
    # Even an all-local cohort can have prerequisites on this board.
    current = recap.horizon.read_board(model.home, scope)
    require(current["state"] == "current" and {r["id"]: r["revision"] for r in current["cases"]} == versions, CHANGED)
    return memory, coverage, None


def _reviewed(fd, path, token):
    require(token is None or files._hash(token), _STALE)
    record = files._read(fd, path)
    # An absent report must have been reviewed as absent, too.
    require((record[1] if record else None) == token, _STALE)
    return record


def _replace(fd, path, pending, record, raw):
    """Replace only the exact reviewed private file after staging its successor."""
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    with os.fdopen(os.open(pending, flags, 0o600, dir_fd=fd), "wb") as stream:
        original = os.fstat(stream.fileno())
        try:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            ready = os.fstat(stream.fileno())
            require(
                ready.st_size == len(raw)
                and files._check(ready) == files._check(files._stat(fd, pending))
                and files._read(fd, path) == record,
                _STALE,
            )
            os.replace(pending, path, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            current = files._stat(fd, pending)
            if current is not None and os.path.samestat(current, original):
                os.unlink(pending, dir_fd=fd)
        final = files._stat(fd, path)
        files._check(final)
        require(os.path.samestat(final, original), _STALE)
        os.fsync(fd)


def _commit(fd, path, pending, forecast, record, rows):
    saved, token = forecast
    data = dict(version=1, scope=saved["scope"], baseline=token, change=secrets.token_hex(12), rows=rows)
    raw = json.dumps(data, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("ascii")
    require(len(raw) <= files._LIMIT and _decode(raw, forecast) == data, _INVALID)
    if record is None:
        files._publish(fd, path, pending, raw)
    else:
        _replace(fd, path, pending, record, raw)
    return hashlib.sha256(raw).hexdigest()


def save(model, view, brief, window, position, token, state, source):
    require(_codes(state, source), _INVALID)
    require(token is None or files._hash(token), _STALE)
    fence = _verify(model, view, brief, window, position, saving=True)
    scope = view["scope"]
    with files._record(model, scope, view["name"], paths=paths, edit=True) as (fd, path, pending):
        forecast = _forecast(fd, scope)
        item, revision = _resolve(model, fd, view, brief, window, position, forecast)
        require(revision is not None, CHANGED)
        record = _reviewed(fd, path, token)
        data = _decode(record[0], forecast) if record else {"rows": {}}
        require(data is not None, _INVALID)
        require(_evidence(model, view, window) == fence, CHANGED)
        rows = data["rows"]
        rows[item] = dict(state=state, source=source, revision=revision, stamp=_clock(view, brief))
        return _commit(fd, path, pending, forecast, record, rows)


def forget(model, scope, name, token, item=None):
    """Erasure never requires a readable board, active item or current clock."""
    _supported()
    require(files._hash(token) and (item is None or files._hash(item)), _STALE)
    with files._record(model, scope, name, paths=paths, edit=True) as (fd, path, pending):
        if item is None:
            files._remove(fd, path, token)
            return None
        record = _reviewed(fd, path, token)
        forecast = _forecast(fd, scope)
        data = _decode(record[0], forecast)
        require(data is not None and item in data["rows"], _STALE)
        del data["rows"][item]
        if not data["rows"]:
            files._remove(fd, path, token)
            return None
        return _commit(fd, path, pending, forecast, record, data["rows"])
