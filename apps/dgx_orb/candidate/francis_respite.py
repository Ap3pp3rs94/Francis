"""Explicit, occurrence-specific Reply hides. No work, message or preference writes."""

from __future__ import annotations
from dataclasses import dataclass
import hashlib
import json
import math
import os
import re
import stat
import time

from francis_initiative import _Storage
from francis_horizon import MAX_CASES

NAME = "holds.json"
HOUR = 3600
LIMIT = 128 * 1024
UNAVAILABLE = "Timed hides unavailable. Check private storage and reopen Francis."
CHANGED = "This shortcut changed. Refresh Needs you before trying again."


def _require(ok):
    if not ok:
        raise ValueError(UNAVAILABLE)


def _clock(now):
    _require(type(now) in (float, int) and 0 < now < 253402214400 and math.isfinite(now))
    return now


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


@dataclass(frozen=True, slots=True, repr=False)
class Ticket:
    start: float
    tags: tuple

    @property
    def end(self):
        return self.start + HOUR


def _pack(salt, items):
    data = [1, salt, [(r.start, r.tags) for r in items]]
    return _encode([data, hashlib.sha256(_encode(data)).hexdigest()])


def _unpack(data):
    try:
        (version, salt, entries), _ = json.loads(data.decode("ascii"))
        _require(type(version) is int and version == 1 and type(salt) is str and re.fullmatch("[a-f0-9]{32}", salt))
        _require(type(entries) is list and 0 < len(entries) <= MAX_CASES)
        seen = set()
        items = []
        for start, tags in entries:
            _require(type(tags) is list and len(tags) in (1, 3))
            for tag in tags:
                _require(type(tag) is str and re.fullmatch("[a-f0-9]{64}", tag) and tag not in seen)
                seen.add(tag)
            items.append(Ticket(_clock(start), tuple(tags)))
        _require(_pack(salt, items) == data)
        return salt, tuple(items)
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
        raise ValueError(UNAVAILABLE) from None


def _identity(info):
    _require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.geteuid()
        and info.st_nlink == 1
        and stat.S_IMODE(info.st_mode) == 0o600
        and 0 < info.st_size <= LIMIT
    )
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size


def _current(fd):
    try:
        return _identity(os.stat(NAME, dir_fd=fd, follow_symlinks=False))
    except FileNotFoundError:
        return None


class Holds:
    """Single controller. Use the settings directory's verified lock for writes.
    No timers or new threads. A regular tick does at most a deadline comparison.
    """

    def __init__(self, root, clock=time.time):
        self._storage = _Storage(root)
        self.clock = clock
        self._id = None
        self._salt = None
        self.error = False
        self._index(())
        try:
            self._load()
            self.expire()
        except (ValueError, OSError):
            self.error = True

    def _index(self, items):
        self.items = items
        self._tags = {tag: item for item in items for tag in item.tags}
        self.first = min((i.end for i in items), default=None)
        self.last = max((i.start for i in items), default=None)

    def _load(self):
        try:
            with self._storage._open() as fd:
                self._id = _current(fd)
                if not self._id:
                    return
                flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
                with os.fdopen(os.open(NAME, flags, dir_fd=fd), "rb") as f:
                    _require(_identity(os.fstat(f.fileno())) == self._id)
                    data = f.read(LIMIT + 1)
                _require(len(data) == self._id[-1] and _current(fd) == self._id)
                self._salt, items = _unpack(data)
                self._index(items)
        except FileNotFoundError:
            _require(self._id is None)

    def _save(self, items):
        if self.error:
            raise ValueError(UNAVAILABLE)
        try:
            with self._storage._open(create=True) as fd:
                _require(_current(fd) == self._id)
                if items:
                    data = _pack(self._salt, items)
                    tmp = ".holds-" + os.urandom(12).hex()
                    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC
                    handle = os.open(tmp, flags, 0o600, dir_fd=fd)
                    try:
                        with os.fdopen(handle, "wb") as stream:
                            stream.write(data)
                            stream.flush()
                            os.fsync(handle)
                            made = _identity(os.fstat(handle))
                        _require(
                            made[-1] == len(data)
                            and _current(fd) == self._id
                            and _identity(os.stat(tmp, dir_fd=fd, follow_symlinks=False)) == made
                        )
                        os.replace(tmp, NAME, src_dir_fd=fd, dst_dir_fd=fd)
                        self._id = _current(fd)
                        _require(self._id and self._id[:2] == made[:2])
                    finally:
                        try:
                            os.unlink(tmp, dir_fd=fd)
                        except FileNotFoundError:
                            pass
                else:
                    os.unlink(NAME, dir_fd=fd)
                    self._id = self._salt = None
                os.fsync(fd)
            self._index(items)
        except (ValueError, OSError):
            self.error = True
            raise ValueError(UNAVAILABLE) from None

    def expire(self):
        if self.error or not self.items:
            return
        try:
            now = _clock(self.clock())
            if self.first <= now or now < self.last:
                self._save(tuple(i for i in self.items if i.start <= now < i.end))
        except (ValueError, OSError):
            self.error = True

    def _keys(self, n):
        for t in (n.token, *n.aliases):
            yield hashlib.sha256(_encode([self._salt, n.scope, n.key, n.lane, t])).hexdigest()

    def match(self, n):
        if self.items and not self.error:
            for tag in self._keys(n):
                item = self._tags.get(tag)
                if item and item.start <= self.clock() < item.end:
                    return item

    def hide(self, n):
        self.expire()
        if self.error:
            raise ValueError(UNAVAILABLE)
        now = _clock(self.clock())
        if not n.observed <= now < n.until or self.match(n):
            raise ValueError(CHANGED)
        if len(self.items) >= MAX_CASES:
            raise ValueError("Your timed hides are full. Restore one in Needs you or try again later.")
        if not self._salt:
            self._salt = os.urandom(16).hex()
        tags = tuple(self._keys(n))
        if len(tags) not in (1, 3) or len(set(tags)) != len(tags):
            raise ValueError(CHANGED)
        ticket = Ticket(now, tags)
        self._save(self.items + (ticket,))
        return ticket

    def restore(self, n, ticket):
        self.expire()
        if self.error:
            raise ValueError(UNAVAILABLE)
        if not ticket or self.match(n) is not ticket:
            raise ValueError(CHANGED)
        self._save(tuple(t for t in self.items if t is not ticket))
