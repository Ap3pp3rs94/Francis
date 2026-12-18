"""Read-only learning projection shared by the journal, Reply and the Orb.

Only fixed lesson IDs, counts and per-model results leave the worker. Keep the
candidate stack and all source access off the GTK thread. No second history.
"""

from dataclasses import dataclass
from datetime import date
import hashlib
import json
import os
import re
import socket
import sqlite3
import time

import francis_focus as focus
import francis_life_state as state


PURPOSE = (
    "My standing aim is to understand your priorities, find useful work and verify whether it helps. "
    "I can review public sources and local records and prepare private work within your settings. "
    "I need your direction for external commitments."
)
TITLES = {
    "numbers": "Calculations and units",
    "constraints": "Following requirements",
    "correction": "Keeping corrections",
    "reference": "Names and versions",
    "evidence": "Checking evidence",
    "capability": "Knowing my capabilities",
}
REASONS = {
    "requested": "Chosen at your request.",
    "feedback": "You corrected a reply.",
    "retry": "A question needed another attempt.",
    "uncertain": "I expressed uncertainty in Reply.",
    "forecast": "A prediction missed.",
    "mismatch": "An answer failed a direct check.",
    "recheck": "A previous test missed a detail.",
    "rotation": "Routine practice without a clear difficulty.",
    "trial": "First correction trial.",
}
_ERRORS = (*state._ERRORS, RuntimeError, IndexError, sqlite3.Error)
_LIMIT = 16384


@dataclass(frozen=True)
class Lesson:
    day: str
    topic: str
    basis: str
    scores: tuple
    limited: bool

    @property
    def changed(self):
        return any(gain for _, _, _, gain in self.scores)

    @property
    def decision(self):
        if self.changed:
            return "Adopted in Auto"
        return "Kept prior method" if len(self.scores) == 2 else "Test incomplete"

    def results(self):
        for engine, before, after, changed in self.scores:
            yield f"{engine.title()} · {before}/12 to {after}/12 · " + ("Adopted" if changed else "Kept prior")


@dataclass(frozen=True)
class Daytime:
    day: str
    rounds: tuple
    scores: tuple
    posted: bool

    @property
    def progress(self):
        return f"Daytime · {sum(self.rounds)}/10 rounds complete"

    def describe(self):
        yield self.day + " · " + self.progress
        yield "Check which tools are available and which actions have confirmation."
        yield f"Qwen · {self.rounds[0]}/5 rounds. Bolt · {self.rounds[1]}/5 rounds."
        for key, before, after, adopted in self.scores:
            yield f"{key.title()} · {before}/12 to {after}/12 · " + ("Adopted" if adopted else "Kept prior")
        if self.posted:
            yield "Report delivered in Reply."


@dataclass(frozen=True)
class Outlook:
    target: str = ""
    topic: str = ""
    basis: str = ""
    count: int = 0
    days: int = 0
    limited: bool = False
    history: tuple = ()
    daytime: Daytime | None = None

    @property
    def topics(self):
        extra = "capability" if self.daytime else ""
        return tuple(dict.fromkeys(t for t in (self.topic, extra, *(r.topic for r in self.history)) if t))

    def latest(self, topic):
        return next((r for r in self.history if r.topic == topic), None)

    def describe(self, topic):
        if self.daytime and topic == "capability":
            yield from self.daytime.describe()
        if topic == self.topic and topic:
            yield ("Chosen for tonight · " if self.basis == "requested" else "Possible practice tonight · ") + TITLES[
                topic
            ]
            yield REASONS[self.basis]
            if self.count > 1:
                yield f"{self.count} related signals today."
            if self.days > 1:
                yield f"This came up on {self.days} of the last 7 days."
            if self.limited:
                yield "Some records were unavailable."
        for run in self.history:
            if run.topic == topic:
                yield run.day + " · " + run.decision
                yield REASONS[run.basis]
                yield from run.results()
                if run.limited:
                    yield "Some records were unavailable."


def project(target, progress):
    data = progress or {}
    history = []
    for row in data.get("history", ()):
        history.append([row[k] for k in ("day", "topic", "basis", "scores", "limited")])
    wire = [
        target,
        data.get("topic", ""),
        data.get("basis", ""),
        data.get("count", 0),
        data.get("days", 0),
        data.get("limited", False),
        history,
    ]
    if session := data.get("daytime"):
        wire.append([session[key] for key in ("day", "rounds", "scores", "posted")])
    return wire


def _scores(scores):
    if type(scores) not in (list, tuple) or len(scores) > 2:
        raise ValueError
    seen = set()
    for engine, before, after, gain in scores:
        if (
            engine not in ("bolt", "qwen")
            or engine in seen
            or not all(type(x) is int and 0 <= x <= 12 for x in (before, after))
            or type(gain) is not bool
            or gain
            and before >= after
        ):
            raise ValueError
        seen.add(engine)
    return tuple(tuple(s) for s in scores)


def decode(message):
    target, topic, basis, count, days, limited, history, *extra = message
    session = None
    if extra:
        ((stamp, rounds, scores, posted),) = extra
        if (
            date.fromisoformat(stamp).isoformat() != stamp
            or stamp > date.today().isoformat()
            or type(rounds) not in (tuple, list)
            or len(rounds) != 2
            or not all(type(n) is int and 0 <= n <= 5 for n in rounds)
            or type(posted) is not bool
        ):
            raise ValueError
        scores = _scores(scores)
        if {s[0] for s in scores} != {k for k, n in zip(("qwen", "bolt"), rounds, strict=True) if n == 5}:
            raise ValueError
        session = Daytime(stamp, tuple(rounds), scores, posted)
    if not (
        re.fullmatch(r"(?:[0-9a-f]{64})?", target)
        and type(count) is int
        and 0 <= count <= 400
        and type(days) is int
        and 0 <= days <= 7
        and type(limited) is bool
        and type(history) is list
        and len(history) <= 31
    ):
        raise ValueError
    if basis == "requested":
        if topic not in TITLES or count or days:
            raise ValueError
    elif topic != "":
        if (
            topic not in TITLES
            or basis not in ("feedback", "retry", "uncertain", "forecast", "mismatch")
            or not days
            or not count
        ):
            raise ValueError
    elif (basis, count, days) != ("", 0, 0):
        raise ValueError
    runs = []
    for day, name, reason, scores, partial in history:
        if (
            date.fromisoformat(day).isoformat() != day
            or date.fromisoformat(day) > date.today()
            or runs
            and runs[-1].day <= day
            or name not in TITLES
            or reason not in REASONS
            or type(partial) is not bool
        ):
            raise ValueError
        runs.append(Lesson(day, name, reason, _scores(scores), partial))
    return Outlook(target, topic, basis, count, days, limited, tuple(runs), session)


def collect(life):
    """Resolve only a candidate, never start it. The worker rechecks eligibility before acting."""
    data = state.read()
    if not data or data["paused_at"] or os.path.lexists(life.STOP):
        return project("", None)
    if state.current(data):
        return project("", life.nightly.progress())
    pending = life.work.pending(data)
    source = min(state.candidates(data), key=life.work.priority, default=None)
    first = pending if pending and (not source or life.work.priority(pending) <= life.work.priority(source)) else source
    return project(state.version(first) if first else "", life.nightly.progress())


def _address():
    return f"\0francis.outlook.{os.getuid()}.{hashlib.sha256(os.fsencode(state.ROOT)).hexdigest()[:24]}"


def _revision():
    # A deletion, a change to settings or a new outcome invalidates the projection.
    chat = state.sources.CHAT
    paths = (
        chat,
        chat.parent / ".initiative" / "settings.json",
        state.sources.REVIEWS,
        state.ROOT / "nightly.json",
        state.ROOT / "correction-practice.json",
        state.ROOT / "life.json",
    )
    values = []
    for path in paths:
        try:
            item = path.lstat()
            values.append((item.st_dev, item.st_ino, item.st_ctime_ns, item.st_size))
        except FileNotFoundError:
            values.append(None)
    return date.today(), tuple(values)


class Publisher:
    """The life watcher sends an in-memory projection to same-user readers. No incoming commands."""

    def __init__(self, life):
        self.life = life
        self.listener = None
        self.snapshot = None

    def refresh(self):
        stamp = time.monotonic()
        try:
            version = _revision()
            if self.snapshot and self.snapshot[0] == version and 0 <= stamp - self.snapshot[1] < 12:
                return
            view = collect(self.life)
            decode(view)
            payload = json.dumps(view, separators=(",", ":")).encode("ascii")
            self.snapshot = (version, stamp, payload) if len(payload) <= _LIMIT and version == _revision() else None
        except _ERRORS:
            self.snapshot = None

    def serve(self, *_):
        try:
            with self.listener.accept()[0] as peer:
                peer.setblocking(False)
                if self.snapshot and focus._peer(peer) and not os.path.lexists(self.life.STOP):
                    version, stamp, payload = self.snapshot
                    if version == _revision() and 0 <= time.monotonic() - stamp < 20:
                        peer.send(payload)
        except _ERRORS:
            pass
        return True

    def attach(self, glib):
        try:
            self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self.listener.setblocking(False)
            self.listener.bind(_address())
            self.listener.listen(4)
            glib.io_add_watch(self.listener.fileno(), glib.PRIORITY_DEFAULT, glib.IO_IN, self.serve)
        except _ERRORS:
            if self.listener is not None:
                self.listener.close()
            self.listener = None


def read():
    try:
        if not state.watching():
            return Outlook()
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
            peer.settimeout(0.07)
            peer.connect(_address())
            if focus._peer(peer):
                message = peer.recv(_LIMIT + 1)
                if message and len(message) <= _LIMIT:
                    return decode(json.loads(message))
    except _ERRORS:
        pass
    return Outlook()
