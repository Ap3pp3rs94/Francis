"""Volatile app visits plus a separate, owner-edited local preferences file.

The sampler receives only catalog-approved opaque keys, never names, documents
or raw classes. Pass None for *every* privacy boundary, including idle, locked,
unrecognized and unverified samples. A paired visit indicates succession only.
"""

from collections import Counter, deque
import fcntl
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time

from francis_shadow import _open_root


_NAME = "app-preferences.json"
_KEY = re.compile("[0-9a-f]{32}")
_MODES = ("free", "purpose", "still", "off")
_ROLES = ("design", "writing", "coding", "planning", "research")
_MAX_CHOICES = 512
_MAX_BYTES = 32768
MAX_VISITS = 256
TTL = 30 * 60
_MIN_DWELL = 3.0
_MAX_GAP = 12.0


class _Changed(ValueError):
    """A confirmation is stale. Leave the other session visits intact."""


def _key(value):
    return type(value) is str and bool(_KEY.fullmatch(value))


def _default(mode="free"):
    return dict(mode=mode, apps={}, share=False)


def _validate(data):
    if (
        type(data) is not dict
        or data.keys() != {"mode", "apps", "share"}
        or data["mode"] not in _MODES
        or type(data["share"]) is not bool
        or type(data["apps"]) is not dict
        or len(data["apps"]) > _MAX_CHOICES
        or any(not _key(k) or v not in (*_ROLES, "ignore") for k, v in data["apps"].items())
    ):
        raise ValueError("Invalid app preferences.")
    return data


def _unique(items):
    data = dict(items)
    if len(items) != len(data):
        raise ValueError("Duplicate preference.")
    return data


def _read(fd):
    if fd is None:
        return None
    try:
        handle = os.open(_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(handle, "rb") as source:
        info = os.fstat(handle)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or not 0 < info.st_size <= _MAX_BYTES
        ):
            raise ValueError("Private app preferences unavailable.")
        raw = source.read(_MAX_BYTES + 1)
        if len(raw) != info.st_size:
            raise ValueError("Incomplete preferences.")
        return _validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique))


def _write(fd, data):
    # Never serialize any part of the session. Only the three typed settings
    # above have a representation on disk.
    raw = json.dumps(_validate(data), sort_keys=True, separators=(",", ":")).encode()
    temp = "." + _NAME + "." + secrets.token_hex(8)
    handle = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as dest:
            dest.write(raw)
            dest.flush()
            os.fsync(dest.fileno())
        os.replace(temp, _NAME, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temp, dir_fd=fd)
        except FileNotFoundError:
            pass


class Patterns:
    """One session in RAM. A restart retains only explicit operator choices."""

    def __init__(self, root: Path):
        self.root = Path(root).absolute()
        self._lock = threading.RLock()
        self._prefs = _default()
        self._configured = False
        self._forgotten = set()
        self._unreviewed_paused = False
        self._visits = deque(maxlen=MAX_VISITS)
        self.reset()

    def _boundary(self):
        self._settled = self._candidate = None

    def reset(self):
        """End the observation session without changing the owner's consent."""
        with self._lock:
            self._visits.clear()
            self._last = self._received = None
            self._boundary()

    def _forget_here(self, key):
        # Never store an erased key on disk. Even repeated mass removals
        # cannot grow a session's suppression list without limit.
        if key in self._forgotten or len(self._forgotten) < _MAX_CHOICES:
            self._forgotten.add(key)
        else:
            self._unreviewed_paused = True
        self._discard(key)

    def _discard(self, key):
        # Removing B from A -> B -> C cannot create a fictitious A -> C.
        kept = deque(maxlen=MAX_VISITS)
        gap = False
        for stamp, app, linked in self._visits:
            if app != key:
                kept.append((stamp, app, linked and not gap))
            gap = app == key
        self._visits = kept
        if self._settled == key or (self._candidate and self._candidate[0] == key):
            self._boundary()

    def _accept(self, data):
        old, new = self._prefs["apps"], data["apps"]
        for key in old.keys() - new.keys():
            self._forget_here(key)
        for key, role in new.items():
            self._forgotten.discard(key)
            if role == "ignore" and old.get(key) != role:
                self._discard(key)
        if data["mode"] == "off":
            self.reset()
        self._prefs = data

    def _access(self, edit=None, *, expected=None):
        fd = None
        try:
            fd = _open_root(self.root, edit is not None)
            if edit is not None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            data = _read(fd)
            if data is None:
                # A vanished preferences file cannot lift a pause or an
                # exclusion in an already running session.
                data = _default("off" if self._configured else "free")
            else:
                self._configured = True
            self._accept(data)
            if edit is not None:
                # Compare the settings the owner saw while holding the same
                # directory lock as the write. Another Home may have changed
                # a role, excluded an app or paused learning since then.
                if expected is not None and data != expected:
                    raise _Changed("App choices changed. Refresh Presence and review again.")
                changed = dict(data, apps=data["apps"].copy())
                if edit(changed) is not False:  # forgetting only visits is session-local
                    _write(fd, changed)
                    self._configured = True
                    self._accept(changed)
        except _Changed:
            raise
        except (ValueError, OSError, RecursionError) as exc:
            self.reset()
            if edit is not None:
                raise ValueError("Could not safely save app preferences.") from exc
            return _default("off")
        finally:
            if fd is not None:
                os.close(fd)
        return dict(self._prefs, apps=self._prefs["apps"].copy())

    def config(self):
        """Read the latest owner choices. Unsafe storage always pauses learning."""
        with self._lock:
            return self._access()

    def mode(self, value, *, expected=None):
        if value not in _MODES:
            raise ValueError("Unknown movement setting.")
        with self._lock:
            self._access(lambda prefs: prefs.update(mode=value), expected=expected)

    def remember(self, key, label, *, expected=None):
        if not _key(key) or label not in (*_ROLES, "ignore"):
            raise ValueError("Choose an app and a supported role.")
        with self._lock:
            self._access(lambda prefs: prefs["apps"].update({key: label}), expected=expected)

    def sharing(self, value, *, expected=None):
        if type(value) is not bool:
            raise ValueError("Choose whether to share reviewed roles.")
        with self._lock:
            self._access(lambda prefs: prefs.update(share=value), expected=expected)

    def shared_role(self, key, *, deliberate=False, chat_context=False):
        """Caller must supply a fresh, eligible key for this specific submission."""
        if not _key(key) or deliberate is not True or chat_context is not True:
            return None
        with self._lock:
            prefs = self._access()
            role = prefs["apps"].get(key)
            if prefs["mode"] != "off" and prefs["share"] and role in _ROLES:
                return role
        return None

    def clear_and_pause(self, *, expected):
        """Pause learning and remove all roles, exclusions, sharing and visits."""
        with self._lock:
            self._access(lambda prefs: prefs.update(_default("off")), expected=expected)
            self._forgotten.clear()
            self._unreviewed_paused = False

    def forget(self, key=None, *, expected=None):
        """Forget one app. Preserve forget() as the legacy explicit clear operation."""
        if key is None and expected is None:
            return self.clear_and_pause(expected=None)
        if not _key(key):
            raise ValueError("Choose an app to forget.")
        with self._lock:

            def remove(prefs):
                if key in prefs["apps"]:
                    del prefs["apps"][key]
                    return
                if self._last is not None:
                    self._expire(self._last + (time.monotonic() - self._received))
                if expected is not None and not any(app == key for _, app, _ in self._visits):
                    raise _Changed("App choices changed. Refresh Presence and review again.")
                return False

            self._access(remove, expected=expected)
            self._forget_here(key)

    def _expire(self, now):
        while self._visits and now - self._visits[0][0] >= TTL:
            self._visits.popleft()
        if self._settled and (not self._visits or now - self._visits[-1][0] > 2 * _MAX_GAP):
            self._settled = None
        if self._last is not None and now - self._last > _MAX_GAP:
            self._boundary()

    def sample(self, key, now_monotonic):
        """True only for a settled app, with one visit per continuous stay."""
        with self._lock:
            prefs = self._access()
            now = now_monotonic
            if type(now) not in (int, float) or not 0 <= now < 1e12 or not math.isfinite(now) or prefs["mode"] == "off":
                self._boundary()
                return False
            if self._last is not None and now < self._last:
                self.reset()
            self._expire(now)
            self._last, self._received = now, time.monotonic()
            if (
                not _key(key)
                or key in self._forgotten
                or (self._unreviewed_paused and key not in prefs["apps"])
                or prefs["apps"].get(key) == "ignore"
            ):
                self._boundary()
                return False
            if self._candidate or key != self._settled:
                if self._candidate is None or self._candidate[0] != key:
                    self._candidate = (key, now)
                    return False
                if now - self._candidate[1] < _MIN_DWELL:
                    return False
            if key == self._settled:
                self._visits[-1] = (now, key, self._visits[-1][2])
            else:
                self._visits.append((now, key, self._settled is not None))
            self._settled, self._candidate = key, None
            return True

    def sample_with_transition(self, key, now_monotonic):
        """Expose only the edge of an already verified, continuous app change."""
        with self._lock:
            prior = self._settled
            confirmed = self.sample(key, now_monotonic)
            switched = bool(confirmed and prior and prior != key and self._visits and self._visits[-1][2])
            return confirmed, switched

    def counts(self):
        """An undirected pair counts a change between two consecutive stable apps."""
        with self._lock:
            self._access()
            if self._last is not None:
                self._expire(self._last + (time.monotonic() - self._received))
            visits, pairs = Counter(), Counter()
            previous = None
            for _, key, linked in self._visits:
                visits[key] += 1
                if linked and previous is not None:
                    pairs[tuple(sorted((previous, key)))] += 1
                previous = key
            return dict(visits), dict(pairs)
