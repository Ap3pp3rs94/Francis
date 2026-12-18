"""Opt-in local recollections. Only a scoped, recent, identical situation can surface."""

from contextlib import contextmanager
from datetime import date
import json
import os
import re
import secrets
import stat
import time

from francis_workspace import BASE, CHANGED, _load, _locked, _unique, digest, require, clean
from francis_horizon import _ID
from francis_recap import consequences
import francis_still as still

LIMIT = 12 * 1024 * 1024
MAX = 48
DAY = 86400
BAD = "Moment storage needs review. No records were replaced."
FULL = "Moment storage is full. Forget a moment or use a smaller image."
STALE = "This moment or its source changed. Refresh before continuing."
STATES = {"queued", "blocked", "unknown", "done", "running"}
FIELDS = {
    "id",
    "when",
    "days",
    "title",
    "status",
    "due",
    "owner",
    "open",
    "waiting",
    "link",
    "version",
    "caption",
    "image",
}
LABELS = {
    "matches": "Matches the current record",
    "expired": "History only · review window ended",
    "changed": "History only · conditions changed",
    "closed": "History only · now marked done",
    "cleared": "History only · no longer listed as blocked",
    "missing": "No matching record",
    "unknown": "Current conditions unverified",
    "time": "Check the date",
    "archive": "Kept for reference only",
}


def paths(scope):
    path = "moments-" + digest(scope) + ".json"
    return path, "." + path + ".new"


def _get(fd, path):
    if fd is None:
        return
    try:
        info = os.stat(path, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.geteuid()
        and info.st_nlink == 1
        and stat.S_IMODE(info.st_mode) == 0o600
        and 0 < info.st_size <= LIMIT,
        BAD,
    )
    return (info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size)


@contextmanager
def _open(model, scope, name, edit=False, create=False):
    require(type(scope) is str and (scope in BASE or re.fullmatch("org-[a-f0-9]{20}", scope)), CHANGED)
    with _locked(model.root, edit=edit, create=create) as fd:
        require((BASE if scope in BASE else _load(fd, None)).get(scope) == name and type(name) is str, CHANGED)
        path, pending = paths(scope)
        require(_get(fd, pending) is None, BAD)
        yield fd, path, pending, _get(fd, path)


def _valid(row):
    require(type(row) is dict and row.keys() == FIELDS, BAD)
    for k, n in (("id", 32), ("link", 64), ("version", 64)):
        require(type(row[k]) is str and re.fullmatch("[a-f0-9]{" + str(n) + "}", row[k]), BAD)
    for k in ("when", "days", "open", "waiting"):
        require(type(row[k]) is int, BAD)
    require(
        0 < row["when"] < 253402214400
        and row["days"] in (0, 1, 7, 30)
        and 0 <= row["waiting"] <= row["open"] <= 256
        and row["status"] in STATES
        and row["owner"] in ("", "self", "delegate")
        and type(row["due"]) is str
        and (not row["due"] or date.fromisoformat(row["due"]).isoformat() == row["due"]),
        BAD,
    )
    require(
        clean(row["title"], 180) == row["title"]
        and (row["caption"] == "" or clean(row["caption"], 240) == row["caption"]),
        BAD,
    )
    require(type(row["image"]) is str and len(row["image"]) <= still.MAX_TEXT, BAD)


def _rows(fd, path, token, scope):
    if token is None:
        return []
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd), "rb") as f:
        info = os.fstat(f.fileno())
        require((info.st_dev, info.st_ino) == token[:2], BAD)
        raw = f.read(LIMIT + 1)
    require(len(raw) == token[-1] and _get(fd, path) == token, BAD)
    try:
        data = json.loads(raw.decode("utf8"), object_pairs_hook=_unique)
        require(
            data.keys() == {"format", "scope", "rows", "checksum"}
            and data["format"] == "moments.1"
            and data["scope"] == scope
            and type(data["rows"]) is list
            and 0 < len(data["rows"]) <= MAX
        )
        rows = data["rows"]
        require(data["checksum"] == digest([scope, rows]))
        for row in rows:
            _valid(row)
        require(len({r["id"] for r in rows}) == len(rows))
        return rows
    except (TypeError, KeyError, AttributeError, ValueError, RecursionError, OverflowError):
        raise ValueError(BAD) from None


def read(model, scope, name):
    with _open(model, scope, name) as (fd, path, _, token):
        return _rows(fd, path, token, scope), token


def token_now(model, scope, name):
    with _open(model, scope, name) as (_, __, ___, token):
        return token


def _commit(fd, path, pending, token, scope, rows):
    if not rows:
        require(token and _get(fd, path) == token, STALE)
        os.unlink(path, dir_fd=fd)
        os.fsync(fd)
        return
    require(len(rows) <= MAX, FULL)
    data = dict(format="moments.1", scope=scope, rows=rows, checksum=digest([scope, rows]))
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    require(len(raw) <= LIMIT, FULL)
    with os.fdopen(os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd), "wb") as f:
        start = os.fstat(f.fileno())
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            require(_get(fd, pending)[:2] == (start.st_dev, start.st_ino) and _get(fd, path) == token, STALE)
            os.replace(pending, path, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            try:
                current = os.stat(pending, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                current = None
            if current and os.path.samestat(current, start):
                os.unlink(pending, dir_fd=fd)
    os.fsync(fd)


def _facts(view, key):
    """Only this item's evidence and its dependency paths affect relevance."""
    items = view["items"]
    row = items[key]
    require(
        view["state"] == "current" and row["board"] == view["scope"] and row["id"] == key and _ID.fullmatch(key),
        CHANGED,
    )
    stack = [key]
    ancestors = set()
    while stack:
        k = stack.pop()
        if k in ancestors:
            continue
        require(k in items and items[k]["board"] == view["scope"], CHANGED)
        ancestors.add(k)
        stack.extend(items[k]["depends"])
    count, first = consequences(view, key)
    signature = digest(
        [
            [
                (
                    k,
                    items[k]["revision"],
                    items[k]["status"],
                    items[k]["owner"],
                    items[k]["due"],
                    items[k].get("coverage_state"),
                )
                for k in sorted(ancestors)
            ],
            count,
            sorted(first),
        ]
    )
    return dict(
        title=row["title"],
        status=row["status"],
        due=row["due"],
        owner=row["owner"],
        open=count,
        waiting=len(first),
        version=signature,
    )


def remember(model, view, key, caption="", days=7, image="", *, expected):
    scope, name = view["scope"], view["name"]
    require(type(days) is int and days in (0, 1, 7, 30), CHANGED)
    if image:
        still.check(image)
    now = model.fresh(view)
    facts = _facts(now, key)
    require(facts == _facts(view, key), STALE)
    uid = secrets.token_hex(16)
    row = dict(
        id=uid, when=int(time.time()), days=days, caption=caption, image=image, link=digest([scope, uid, key]), **facts
    )
    _valid(row)
    with _open(model, scope, name, True, True) as (fd, path, pending, token):
        require(token == expected, STALE)
        model._check_local(now, _load(fd, scope))
        rows = _rows(fd, path, token, scope)
        require(all(r["id"] != uid for r in rows), STALE)
        _commit(fd, path, pending, token, scope, [row, *rows])
    return uid


def forget(model, scope, name, row, *, expected):
    with _open(model, scope, name, True) as (fd, path, pending, token):
        require(token and token == expected, STALE)
        rows = _rows(fd, path, token, scope)
        require(row in rows, STALE)
        _commit(fd, path, pending, token, scope, [r for r in rows if r != row])


def match(view, row, now=None):
    if not view or view.get("state") != "current":
        return "unknown", None
    key = next((k for k in view["items"] if row["link"] == digest([view["scope"], row["id"], k])), None)
    if not key:
        return "missing", None
    age = (time.time() if now is None else now) - row["when"]
    if age < 0:
        return "time", key
    current = view["items"][key]
    if current["status"] == "unknown":
        return "unknown", key
    if current["status"] == "done":
        return "closed", key
    if current["status"] != "blocked" and row["status"] == "blocked":
        return "cleared", key
    try:
        facts = _facts(view, key)
    except (ValueError, KeyError, TypeError):
        return "unknown", key
    if any(row[k] != v for k, v in facts.items()):
        return "changed", key
    if not row["days"]:
        return "archive", key
    if age >= row["days"] * DAY:
        return "expired", key
    if row["due"] and date.fromtimestamp(row["when"]) <= date.fromisoformat(row["due"]) < date.fromtimestamp(
        row["when"] + age
    ):
        return "expired", key
    return "matches", key


def search(rows, query):
    terms = query.casefold().split()

    def hay(r):
        return " ".join(
            (r["title"], r["caption"], r["status"], r["due"], date.fromtimestamp(r["when"]).isoformat())
        ).casefold()

    return [r for r in rows if all(q in hay(r) for q in terms)]
