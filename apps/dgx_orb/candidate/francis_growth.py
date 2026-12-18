"""Read-only learning projection shared by the journal, Reply and the Orb.

Only fixed IDs, counts, bounded readings and per-model results leave the worker. Keep the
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
_SYSTEM_FINDINGS = {
    "": "Baseline recorded · No finding reported.",
    "memory": "Review available memory.",
    "disk": "Review available disk space.",
    "load": "Review system load.",
    "gpu": "High GPU usage before practice on three checks.",
    "latency": "Review Reply latency.",
    "frames": "Review map frame failures.",
    "refresh": "Review map refresh delays.",
    "practice": "Several practice rounds ran slowly.",
    "stalled": "Three practice attempts ended without a score.",
    "preload": "Replaying past model choices suggests a different preload strategy could help.",
}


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
class Continuous:
    """The current or most recently recorded cycle. Progress alone never indicates a live call."""

    day: str
    cycle: int
    topic: str
    basis: str
    rounds: tuple
    scores: tuple

    @property
    def progress(self):
        return f"Cycle {self.cycle} · {sum(self.rounds)}/10 rounds complete"

    def active(self, keys):
        return sum(self.rounds) < 10 and "local.continuous" in keys and "lesson.study." + self.topic in keys

    def describe(self):
        yield self.day + " · " + self.progress
        yield REASONS[self.basis]
        yield f"Qwen · {self.rounds[0]}/5 rounds. Bolt · {self.rounds[1]}/5 rounds."
        for key, before, after, adopted in self.scores:
            yield f"{key.title()} · {before}/12 to {after}/12 · " + ("Adopted" if adopted else "Kept prior")


@dataclass(frozen=True)
class SystemReview:
    """Last recorded sample. The live capability marker has a separate lifetime."""

    stamp: int
    count: int
    free_mib: int | None
    disk_free_mib: int | None
    signal: str
    gpu_percent: int | None = None
    gpu_temp_c: int | None = None

    def describe(self):
        when = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(self.stamp))
        yield "Last sample · " + when
        yield f"{self.count} sample" + ("s" if self.count != 1 else "") + " recorded"
        if self.free_mib is not None:
            yield f"Available memory · {self.free_mib:,} MiB"
        if self.disk_free_mib is not None:
            yield f"Free disk space · {self.disk_free_mib:,} MiB"
        if self.gpu_percent is not None:
            temperature = f" · {self.gpu_temp_c} °C" if self.gpu_temp_c is not None else ""
            yield f"GPU before practice · {self.gpu_percent}%" + temperature
        if self.free_mib is None and self.disk_free_mib is None:
            yield "Memory and disk readings unavailable."
        yield _SYSTEM_FINDINGS[self.signal]


_AIMS = {
    "correction": "Keep unchanged details",
    "reference": "Separate similar records",
    "evidence": "Verify each claim",
    "numbers": "Check units and totals",
    "constraints": "Honor each requirement",
    "capability": "Check action receipts",
}


_ADVICE = {
    "testing": "Codex suggested an approach. I’m comparing it locally.",
    "adopted": "The Codex suggestion passed my independent check. I adopted it in Auto.",
    "declined": "I tested the Codex suggestion and didn’t adopt it.",
}


def coach_text(tag):
    engine, step = tag.split(".")
    return engine.title() + " · " + _ADVICE[step]


@dataclass(frozen=True)
class Goal:
    """A result and its next test, derived from a saved cycle, never model prose."""

    topic: str
    cycle: int
    phase: str
    first: int
    second: int
    models: int
    passed: int
    changed: int
    advice: str = ""

    @property
    def evidence(self):
        misses = self.first + self.second
        return (
            f"Cycle {self.cycle} · {misses} of {self.models * 12} details missed in the first round across {self.models} "
            + ("model." if self.models == 1 else "models.")
        )

    @property
    def title(self):
        return {
            "repair": _AIMS[self.topic],
            "verify": "Test fresh examples",
            "retest": "Recheck the change",
            "restore": "Recheck the rollback",
            "resolved": "Fresh check passed",
        }[self.phase]

    @property
    def detail(self):
        if self.phase == "resolved":
            return "Both models kept every detail on the fresh check. Revisit this skill if a new miss appears."
        if self.phase == "restore":
            return (
                "Removing an extra instruction performed better. Check that simpler approach again on fresh examples."
            )
        if self.phase == "retest":
            return "A different method improved a fresh check. Test it again against the simpler approach in a later cycle."
        if self.phase == "verify":
            return "The first round was clean. Try different examples and check both details independently."
        if self.passed == 2:
            return "The comparison still left a gap. Revisit this skill with new examples without losing previously correct details."
        return "Compare approaches on the missed details. Keep a change only if it improves fresh results and preserves every correct detail."

    def describe(self):
        yield self.evidence
        yield self.title + " · " + self.detail
        yield f"First detail missed {self.first} times. Second detail missed {self.second} times."
        yield f"Comparisons finished · {self.passed}/2. Methods changed · {self.changed}."
        if self.advice:
            yield coach_text(self.advice)


def _goals(rows):
    if type(rows) is not list or not 1 <= len(rows) <= len(TITLES):
        raise ValueError
    goals = []
    for fields in rows:
        if type(fields) is not list or len(fields) not in (8, 9):
            raise ValueError
        goal = Goal(*fields)
        if (
            type(goal.topic) is not str
            or goal.topic not in TITLES
            or goal.phase not in ("repair", "verify", "retest", "restore", "resolved")
            or any(type(x) is not int for x in fields[1:2] + fields[3:8])
            or len(fields) == 9
            and (
                type(goal.advice) is not str
                or not re.fullmatch(r"(?:qwen|bolt)\.(?:testing|adopted|declined)", goal.advice)
                or goal.advice.endswith(".adopted")
                and not goal.changed
                or goal.advice.endswith(".declined")
                and not goal.passed
                or goal.advice.endswith(".testing")
                and goal.passed == 2
            )
            or not 1 <= goal.cycle <= 2147483647
            or goal.models not in (1, 2)
            or not all(0 <= x <= 6 * goal.models for x in (goal.first, goal.second))
            or not 0 <= goal.changed <= goal.passed <= goal.models
            or (goal.phase in ("restore", "retest")) != bool(goal.changed)
            or goal.phase == "resolved"
            and goal.passed != 2
            or goal.phase == "verify"
            and (goal.first + goal.second or goal.passed == 2)
            or any(g.topic == goal.topic or g.cycle == goal.cycle for g in goals)
        ):
            raise ValueError
        goals.append(goal)
    return tuple(goals)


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
    continuous: Continuous | None = None
    system: SystemReview | None = None
    goals: tuple = ()

    @property
    def topics(self):
        extra = "capability" if self.daytime else ""
        current = self.continuous.topic if self.continuous else ""
        return tuple(
            dict.fromkeys(
                t
                for t in (self.topic, current, extra, *(r.topic for r in self.history), *(g.topic for g in self.goals))
                if t
            )
        )

    def latest(self, topic):
        return next((r for r in self.history if r.topic == topic), None)

    def describe(self, topic):
        for goal in self.goals:
            if goal.topic == topic:
                yield from goal.describe()
        if self.continuous and self.continuous.topic == topic:
            yield from self.continuous.describe()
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
    if (cycle := data.get("continuous")) is not None:
        if not session:
            wire.append(None)
        wire.append([cycle[key] for key in ("day", "cycle", "topic", "basis", "rounds", "scores")])
    if (system := data.get("system")) is not None:
        # Preserve the positions of both optional practice records.
        wire.extend([None] * (9 - len(wire)))
        wire.append(system)
    if goals := data.get("goals"):
        wire.extend([None] * (10 - len(wire)))
        wire.append(goals)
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


def _rounds(stamp, rounds, scores):
    if (
        type(stamp) is not str
        or date.fromisoformat(stamp).isoformat() != stamp
        or stamp > date.today().isoformat()
        or type(rounds) not in (tuple, list)
        or len(rounds) != 2
        or not all(type(n) is int and 0 <= n <= 5 for n in rounds)
    ):
        raise ValueError
    scores = _scores(scores)
    if {s[0] for s in scores} != {k for k, n in zip(("qwen", "bolt"), rounds, strict=True) if n == 5}:
        raise ValueError
    return tuple(rounds), scores


def _system(values):
    if type(values) is not list or len(values) not in (5, 7):
        raise ValueError
    stamp, count, free, disk, signal, *gpu = values
    if gpu:
        usage, temp = gpu
        if (
            type(usage) is not int
            or not 0 <= usage <= 100
            or (temp is not None and (type(temp) is not int or not 0 <= temp <= 150))
        ):
            raise ValueError
    if (
        type(stamp) is not int
        or not 0 < stamp <= time.time()
        or type(count) is not int
        or not 1 <= count <= 360
        or any(n is not None and (type(n) is not int or not 0 <= n < 2**63) for n in (free, disk))
        or type(signal) is not str
        or signal not in _SYSTEM_FINDINGS
    ):
        raise ValueError
    return SystemReview(stamp, count, free, disk, signal, *gpu)


def decode(message):
    target, topic, basis, count, days, limited, history, *extra = message
    session = continuous = None
    if len(extra) > 4 or (extra and extra[-1] is None):
        raise ValueError
    if extra and extra[0] is not None:
        stamp, rounds, scores, posted = extra[0]
        if type(posted) is not bool:
            raise ValueError
        session = Daytime(stamp, *_rounds(stamp, rounds, scores), posted)
    if len(extra) >= 2 and extra[1] is not None:
        if type(extra[1]) not in (tuple, list):
            raise ValueError
        stamp, cycle, name, reason, rounds, scores = extra[1]
        if (
            type(cycle) is not int
            or not 1 <= cycle <= 2147483647
            or type(name) is not str
            or name not in TITLES
            or type(reason) is not str
            or reason not in REASONS
        ):
            raise ValueError
        continuous = Continuous(stamp, cycle, name, reason, *_rounds(stamp, rounds, scores))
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
    system = _system(extra[2]) if len(extra) >= 3 and extra[2] is not None else None
    goals = _goals(extra[3]) if len(extra) == 4 else ()
    return Outlook(target, topic, basis, count, days, limited, tuple(runs), session, continuous, system, goals)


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
        state.ROOT / "system-review.json",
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
                    # Rebuild from current records on a save. Never serve a deleted or obsolete snapshot.
                    previous = self.snapshot[0]
                    current = _revision()
                    if previous != current:
                        day, old = previous
                        today, new = current
                        # Only nightly and system-review writes can take this fast path.
                        # Permission changes, removals and other sources wait for the watcher.
                        if day != today or any(
                            a != b and (i not in (3, 4) or b is None)
                            for i, (a, b) in enumerate(zip(old, new, strict=True))
                        ):
                            return True
                        self.refresh()
                        if self.snapshot is None or os.path.lexists(self.life.STOP):
                            return True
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
