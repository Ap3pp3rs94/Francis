"""Restrained local question policy. No desktop, microphone, chat or model access.

Only a goal typed in the preference form may supply free text. Context samples,
counts, question text and answers never go to disk. A question is an offer to
talk. It cannot authorize or trigger an action.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import time

try:
    from francis_voice import VOICES, DEFAULT_VOICE, DEFAULT_PACE, MIN_PACE, MAX_PACE
except ModuleNotFoundError as exc:
    if exc.name != "francis_voice":
        raise
    VOICES = (
        ("en-us", "US English"),
        ("en-us+m3", "US English · low"),
        ("en-us+f3", "US English · bright"),
        ("en-gb", "British English"),
    )
    DEFAULT_VOICE, DEFAULT_PACE, MIN_PACE, MAX_PACE = "en-us", 155, 110, 210


DIRECTORY = ".initiative"
FILENAME = "settings.json"
MAX_BYTES = 8192
GOAL_LIMIT = 160
FRESH_SECONDS = 6
MAX_GAP = 12
CONTEXT_SECONDS = 180
MIN_INTERVAL = 4 * 3600
DAY = 86400
KINDS = ("blocked", "delivery", "context")
_WORK = {
    "input": "A task is waiting for input. Want to look at the request together?",
    "due": "A task you cover has reached its due date. Want to review it together?",
}
CONTEXTS = ("design", "writing", "coding", "planning", "browsing", "research")
_COUNTS = (
    "turn_leases",
    "running_subagents",
    "reported_workers",
    "handoffs_in_flight",
    "awaiting_delivery",
    "running_assignments",
    "blocked_assignments",
    "queued_assignments",
    "unverified_records",
)
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class Preferences:
    questions: bool = False
    context: bool = False
    # Separate, explicit GTK choice. Observing a category or setting a local
    # goal never implies consent to attach it to a message.
    chat_context: bool = False
    voice: bool = False
    narrate: bool = False
    voice_id: str = DEFAULT_VOICE
    pace: int = DEFAULT_PACE
    goal: str = field(default="", repr=False)
    snoozed_until: float = 0.0
    muted: bool = False
    quiet_start: int = 21
    quiet_end: int = 8
    daily_limit: int = 2
    ignored: tuple = ()
    understood: tuple = ()


@dataclass(frozen=True)
class Context:
    kind: str
    ambiguous: bool
    verified: bool
    observed: float


@dataclass(frozen=True)
class Prompt:
    kind: str
    text: str
    token: str
    context_kind: str = ""
    work: str = ""


def _topic(kind):
    # Work and blocked assignments share the existing action-needed topic.
    # Neither a new preference nor a work-specific cooldown goes to disk.
    return "blocked" if kind == "work" else kind


def _require(ok):
    if not ok:
        raise ValueError("Invalid Francis preferences")


def _timestamp(value):
    return type(value) in (int, float) and 0 < value < 32503680000 and math.isfinite(value)


def _valid(p):
    _require(all(type(item) is bool for item in (p.questions, p.context, p.chat_context, p.voice, p.narrate, p.muted)))
    _require(type(p.voice_id) is str and p.voice_id in dict(VOICES))
    _require(type(p.pace) is int and MIN_PACE <= p.pace <= MAX_PACE)
    _require(type(p.goal) is str and len(p.goal) <= GOAL_LIMIT and p.goal.isprintable())
    _require(_timestamp(p.snoozed_until) or (type(p.snoozed_until) in (int, float) and p.snoozed_until == 0))
    _require(all(type(hour) is int and 0 <= hour < 24 for hour in (p.quiet_start, p.quiet_end)))
    _require(p.quiet_start != p.quiet_end and type(p.daily_limit) is int and 1 <= p.daily_limit <= 3)
    for items, options in ((p.ignored, KINDS), (p.understood, CONTEXTS)):
        _require(type(items) is tuple and len(items) == len(set(items)) and set(items) <= set(options))
    return replace(p, goal=p.goal.strip())


def _encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True, sort_keys=True, allow_nan=False).encode("ascii")


def _decode(data):
    envelope = json.loads(data.decode("ascii"))
    _require(type(envelope) is dict and envelope.keys() == {"payload", "checksum"})
    body = envelope["payload"]
    _require(hashlib.sha256(_encode(body)).hexdigest() == envelope["checksum"])
    _require(type(body) is dict and body.keys() == {"version", "preferences", "shown"})
    _require(type(body["version"]) is int and body["version"] == 1)
    values = body["preferences"]
    _require(type(values) is dict)
    values.setdefault("chat_context", False)  # Read older, local-only settings without opting in.
    values.setdefault("narrate", False)  # Missing settings cannot opt in to speech.
    _require(values.keys() == asdict(Preferences()).keys())
    for name in ("ignored", "understood"):
        _require(type(values[name]) is list)
        values[name] = tuple(values[name])
    prefs = _valid(Preferences(**values))
    rows = body["shown"]
    _require(type(rows) is list and len(rows) <= 3)
    last = 0.0
    for row in rows:
        _require(type(row) is list and len(row) == 2 and _timestamp(row[0]) and row[0] >= last and row[1] in KINDS)
        last = row[0]
    return prefs, tuple(tuple(row) for row in rows)


def _identity(info):
    _require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) == 0o600
        and info.st_nlink == 1
        and 0 < info.st_size <= MAX_BYTES
    )
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size


def _existing(fd):
    try:
        return _identity(os.stat(FILENAME, dir_fd=fd, follow_symlinks=False))
    except FileNotFoundError:
        return None


class _Storage:
    """Private child of the supplied runtime, never a shared or linked target."""

    def __init__(self, root):
        self.root = Path(root)
        self.identity = None

    @contextmanager
    def _open(self, create=False):
        _require(self.root.anchor == "/" and ".." not in self.root.parts)
        fd = os.open("/", _DIR)
        try:
            for part in self.root.parts[1:]:
                child = os.open(part, _DIR, dir_fd=fd)
                os.close(fd)
                fd = child
            parent = os.fstat(fd)
            _require(parent.st_uid == os.geteuid() and not parent.st_mode & 0o022)
            if create:
                try:
                    os.mkdir(DIRECTORY, 0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
            child = os.open(DIRECTORY, _DIR, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            _require(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield fd
        finally:
            os.close(fd)

    def load(self):
        try:
            with self._open() as directory:
                self.identity = _existing(directory)
                if self.identity is None:
                    return Preferences(), ()
                fd = os.open(FILENAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, "rb") as stream:
                    _require(_identity(os.fstat(fd)) == self.identity)
                    data = stream.read(MAX_BYTES + 1)
                    _require(len(data) == self.identity[-1] and _existing(directory) == self.identity)
        except FileNotFoundError:
            _require(self.identity is None)
            return Preferences(), ()
        return _decode(data)

    def save(self, prefs, shown):
        body = {"version": 1, "preferences": asdict(prefs), "shown": shown}
        data = _encode({"payload": body, "checksum": hashlib.sha256(_encode(body)).hexdigest()})
        _require(len(data) <= MAX_BYTES)
        with self._open(True) as directory:
            _require(_existing(directory) == self.identity)
            name = ".pending-" + os.urandom(12).hex()
            fd = os.open(
                name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600, dir_fd=directory
            )
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(fd)
                    written = _identity(os.fstat(fd))
                    _require(written[-1] == len(data))
                _require(_identity(os.stat(name, dir_fd=directory, follow_symlinks=False)) == written)
                _require(_existing(directory) == self.identity)
                os.replace(name, FILENAME, src_dir_fd=directory, dst_dir_fd=directory)
                self.identity = _existing(directory)
                _require(self.identity[:2] == written[:2])
                os.fsync(directory)
            finally:
                try:
                    os.unlink(name, dir_fd=directory)
                except FileNotFoundError:
                    pass


def _valid_hive(hive):
    return (
        type(hive) is dict
        and hive.get("state") == "current"
        and all(type(hive.get(k)) is int and 0 <= hive[k] <= 100000 for k in _COUNTS)
        and hive["unverified_records"] == 0
    )


def _quiet(p, now):
    hour = time.localtime(now).tm_hour
    if p.quiet_start < p.quiet_end:
        return p.quiet_start <= hour < p.quiet_end
    return hour >= p.quiet_start or hour < p.quiet_end


def _text(kind, count):
    if kind == "blocked":
        if count == 1:
            return "An assignment needs attention. Want to take a look together?"
        return f"{count} assignments need attention. Want to review them together?"
    if kind == "delivery":
        if count == 1:
            return "A handoff is waiting for delivery. Want to check its status?"
        return f"{count} handoffs are waiting for delivery. Want to check their status?"
    return "What are you working toward here? I can remember the goal if you’d like."


class Initiative:
    """Call poll only when a passive question card can be shown without taking focus.

    The first complete poll and every recovery set a baseline. Only a verified
    increase across adjacent samples can raise a Hive question. No backlog is
    replayed on restart or when quiet time ends.
    """

    def __init__(self, root, *, clock=time.time):
        self._storage = _Storage(root)
        self._clock = clock
        self._unavailable = False
        self.error = ""
        self.pending = None
        self._reset()
        try:
            self.prefs, self._shown = self._storage.load()
        except (ValueError, TypeError, OSError, KeyError, RecursionError, OverflowError):
            self._fail()

    def _fail(self):
        self.prefs, self._shown = Preferences(muted=True, narrate=False), ()
        self._unavailable = True
        self.pending = None
        self._reset()
        self.error = "Private settings unavailable. Questions and voice are off."

    def _reset(self):
        self._previous = None
        self._dwell = None

    def _commit(self, prefs, shown):
        if self._unavailable:
            return False
        try:
            if prefs != self.prefs or shown != self._shown:
                self._storage.save(prefs, shown)
        except (OSError, ValueError, TypeError):
            self._fail()
            return False
        self.error = ""
        self.prefs, self._shown = prefs, shown
        return True

    def configure(self, **updates):
        """Only direct settings actions may supply the goal. Never pass a transcript."""
        if self._unavailable:
            return False
        try:
            prefs = _valid(replace(self.prefs, **updates))
        except (TypeError, ValueError):
            self.error = "Please check your settings and keep the goal to one short line."
            return False
        old = self.prefs
        if not self._commit(prefs, self._shown):
            return False
        if any(
            getattr(prefs, k) != getattr(old, k)
            for k in ("questions", "context", "muted", "snoozed_until", "quiet_start", "quiet_end")
        ):
            self._reset()
        if prefs.goal != old.goal or prefs.understood != old.understood:
            self._dwell = None
        if (
            not prefs.questions
            or prefs.muted
            or prefs.snoozed_until > old.snoozed_until
            or self.pending
            and (
                _topic(self.pending.kind) in prefs.ignored
                or self.pending.kind == "work"
                and not prefs.context
                or self.pending.kind == "context"
                and (not prefs.context or prefs.goal or self.pending.context_kind in prefs.understood)
            )
        ):
            self.pending = None
        return True

    def snooze(self, seconds=3600, *, now=None):
        now = self._clock() if now is None else now
        if type(seconds) is not int or not 0 <= seconds <= 7 * DAY or not _timestamp(now):
            return False
        return self.configure(snoozed_until=now + seconds if seconds else 0.0)

    def dismiss(self, prompt, never=False):
        if not self.pending or self.pending != prompt or type(never) is not bool:
            return False
        if never and not self.configure(ignored=tuple(sorted(set(self.prefs.ignored) | {_topic(prompt.kind)}))):
            return False
        self.pending = None
        self._dwell = None
        return True

    def answer(self, prompt, goal=None):
        """Acknowledge an offer. Only a deliberate goal-field value is accepted."""
        if not self.pending or self.pending != prompt:
            return False
        if prompt.kind == "context":
            updates = {"understood": tuple(sorted(set(self.prefs.understood) | {prompt.context_kind}))}
            if goal is not None:
                updates["goal"] = goal
            if not self.configure(**updates):
                return False
        elif goal is not None:
            return False
        self.pending = None
        self._dwell = None
        return True

    def reset_ignored(self):
        return self.configure(ignored=(), understood=())

    def poll(self, hive, *, observed, busy, unanswered, context=None, now=None, work=None):
        """Accept a verified one-shot work transition from the controller.

        Work is never queued here. Its source remains in the controller, which
        must recheck it before navigation. The old Hive baseline still applies
        to increases in aggregate counters.
        """
        if work is not None and (type(work) is not str or work not in _WORK or self.error):
            self._reset()
            return None
        now = self._clock() if now is None else now
        p = self.prefs
        if (
            not p.questions
            or p.muted
            or self.pending is not None
            or self._unavailable
            or busy is not False
            or unanswered is not False
            or not _timestamp(now)
            or now < p.snoozed_until
            or _quiet(p, now)
            or not _timestamp(observed)
            or not 0 <= now - observed <= FRESH_SECONDS
            or not _valid_hive(hive)
            or hive["turn_leases"]
        ):
            self._reset()
            return None
        if p.context or context is not None:
            if (
                not isinstance(context, Context)
                or context.verified is not True
                or type(context.ambiguous) is not bool
                or context.kind not in CONTEXTS
                or not _timestamp(context.observed)
                or not 0 <= now - context.observed <= FRESH_SECONDS
            ):
                self._reset()
                return None

        recent = tuple(row for row in self._shown if now - row[0] < DAY)
        if len(recent) >= p.daily_limit or (recent and now - recent[-1][0] < MIN_INTERVAL):
            self._reset()
            return None
        old = self._previous
        blocked, delivery = hive["blocked_assignments"], hive["awaiting_delivery"]
        self._previous = observed, blocked, delivery
        if not old or not 0 <= observed - old[0] <= MAX_GAP:
            old = self._previous
            self._dwell = None
        if (
            p.context
            and context.ambiguous
            and not p.goal
            and context.kind not in p.understood
            and not any(kind == "context" for _, kind in recent)
        ):
            if (
                not self._dwell
                or context.kind != self._dwell[0]
                or not 0 <= context.observed - self._dwell[2] <= MAX_GAP
            ):
                self._dwell = (context.kind, context.observed, context.observed)
            else:
                self._dwell = (context.kind, self._dwell[1], context.observed)
        else:
            self._dwell = None

        # A private browser can share a class with an ordinary browser.
        # Match the non-private eligible categories in francis_context.
        offer_work = work is not None and p.context and context.kind != "browsing"
        choices = (
            ("work", 0, offer_work),
            ("blocked", blocked, observed > old[0] and blocked > old[1]),
            ("delivery", delivery, observed > old[0] and delivery > old[2]),
            ("context", 0, self._dwell and self._dwell[2] - self._dwell[1] >= CONTEXT_SECONDS),
        )
        for kind, count, eligible in choices:
            topic = _topic(kind)
            if not eligible or topic in p.ignored:
                continue
            # Refuse an offer if its cooldown could not be saved first.
            if not self._commit(p, recent + ((now, topic),)):
                return None
            text = _WORK[work] if kind == "work" else _text(kind, count)
            self.pending = Prompt(
                kind,
                text,
                os.urandom(12).hex(),
                context.kind if kind == "context" else "",
                work=work if kind == "work" else "",
            )
            self._reset()
            return self.pending
        return None
