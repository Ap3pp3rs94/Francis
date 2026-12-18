"""A bounded local status board shared by Reply, idle review and the Orb map.

Only enumerated states and small numeric identifiers cross the process boundary.
Each lane has one atomic snapshot. Writers drop updates instead of waiting for a
busy writer. A separate Reply snapshot keeps a short sequence of phase timings.
Readers never create files or trust display text from disk.
"""

from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import time


ROOT = Path.home() / ".local/share/francis/activity"
LANES = ("reply", "warmup", "review", "model", "business", "prediction")
ENGINES = ("", "auto", "bolt", "qwen", "flash")
FOCUS = {
    "atom_access": "ATOM signup and access",
    "atom_conflict": "Conflicting ATOM evidence",
    "atom_cohort": "ATOM customer progress",
    "atom_repeat": "Repeat ATOM builds",
    "atom_refresh": "Current ATOM access",
    "venture": "Interest in a new offer",
    "offer": "Private offer",
    "simulation": "Paper portfolio",
    "public_access": "Public ATOM notice",
    "baseline": "Which outcome matters most",
    "reassess": "An alternative explanation",
}
ACTIVE = {
    "planning": ("Choosing a goal", "I’m proposing a first experiment and a way to check it."),
    "rethinking": ("Reconsidering a goal", "I’m checking whether the original aim still fits."),
    "thinking": ("Thinking", "I’m working through the question."),
    "choosing": ("Choosing a model", "I’m checking what fits this turn."),
    "preparing": ("Preparing a model", "I’m getting a local model ready."),
    "answering": ("Writing a reply", "I’m putting my answer together."),
    "using_tool": ("Using a tool", "I’m waiting for a tool result."),
    "comparing": ("Comparing evidence", "I’m weighing what has changed."),
    "challenging": ("Testing an idea", "I’m looking for another explanation."),
    "remembering": ("Checking context", "I’m reviewing earlier decisions."),
    "evaluating": ("Checking a prediction", "I’m comparing the prediction with the evidence."),
    "reading": ("Reading evidence", "I’m checking what is known."),
    "drafting": ("Drafting an offer", "I’m preparing a private proposal."),
    "simulating": ("Running a simulation", "I’m using fictional prices and balances."),
}
TERMINAL = {
    "proposed": ("Goal proposed", "I proposed a first experiment in Reply."),
    "checked": ("Checked", "I checked the current review against the evidence."),
    "discarded": ("Discarded", "I kept the prior assessment because I couldn’t verify the new proposal."),
    "saved": ("Saved", "I saved a local record."),
    "revised": ("Revised", "I changed my assessment."),
    "confirmed": ("Confirmed", "The observation matched my prediction."),
    "missed": ("Missed", "The observation contradicted my prediction."),
    "inconclusive": ("Inconclusive", "The evidence was insufficient to decide."),
    "complete": ("Complete", "This step finished."),
    "waiting": ("Waiting", "I’m waiting for more information."),
    "paused": ("Paused", "This activity is paused."),
    "unavailable": ("Unavailable", "I couldn’t verify a result."),
    "cancelled": ("Cancelled", "This step was interrupted."),
    "idle": ("Idle", "No work is in progress here."),
}
PHASES = ACTIVE | TERMINAL
_TRAIL = "reply-trail"
_LAST_MODEL = "reply-last-model"
_LIMIT = 12
_FLAGS = os.O_NOFOLLOW | os.O_NONBLOCK
_ERRORS = (OSError, ValueError, TypeError, IndexError, KeyError, OverflowError, RecursionError, RuntimeError)


def _boot():
    key = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", key):
        raise ValueError
    return key


def _started(pid):
    # Linux stat field 22. The process name can contain spaces and parentheses.
    try:
        data = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
        if data[0] not in (b"Z", b"X", b"x"):
            return int(data[19])
    except (OSError, IndexError, ValueError):
        pass
    return None


def _directory(stack, *, write=False):
    if ROOT.resolve() != ROOT:
        raise ValueError
    if write:
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY | _FLAGS)
    stack.callback(os.close, fd)
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError
    if write:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def _valid(phase, engine, ref, focus):
    return (
        type(phase) is str
        and phase in PHASES
        and type(engine) is str
        and engine in ENGINES
        and type(focus) is str
        and (not focus or focus in FOCUS)
        and type(ref) is int
        and 0 <= ref <= 2**31 - 1
    )


def _load(fd, lane):
    try:
        file = os.open(lane + ".json", os.O_RDONLY | _FLAGS, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(file, "rb") as stream:
        info = os.fstat(file)
        if not (
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_size <= 1024
        ):
            raise PermissionError
        return json.loads(stream.read(1025))


def _store(fd, name, record):
    temp = name + ".next"
    try:
        os.unlink(temp, dir_fd=fd)
    except FileNotFoundError:
        pass
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _FLAGS, 0o600, dir_fd=fd), "wb") as out:
        out.write(json.dumps(record, separators=(",", ":")).encode())
    os.replace(temp, name + ".json", src_dir_fd=fd, dst_dir_fd=fd)


def _rows(fd, lane, boot, now):
    data = _load(fd, lane)
    if data is None:
        return []
    saved_boot, entries = data
    if saved_boot != boot or type(entries) is not list or len(entries) > 3:
        return []
    valid = []
    for i, entry in enumerate(entries):
        if type(entry) is not list:
            raise ValueError
        if len(entry) == 6:  # Earlier status files had no focus.
            entry.append("")
        phase, engine, ref, stamp, pid, start, focus = entry
        if (
            not _valid(phase, engine, ref, focus)
            or type(stamp) is not int
            or type(pid) is not int
            or not 0 < pid <= 2**31 - 1
            or type(start) is not int
            or start < 0
        ):
            raise ValueError
        age = (now - stamp) / 1e9
        if phase in ACTIVE:
            if i == 0 and 0 <= age <= 150 and _started(pid) == start:
                valid.append(entry)
        elif 0 <= age <= 86400:
            valid.append(entry)
    return valid


def finish(lane):
    """End an observation without changing any outcome or another worker's signal."""
    if type(lane) is not str or lane not in LANES:
        return
    try:
        with ExitStack() as stack:
            fd = _directory(stack)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            boot, pid = _boot(), os.getpid()
            entries = _rows(fd, lane, boot, time.clock_gettime_ns(time.CLOCK_BOOTTIME))
            if entries and entries[0][0] in ACTIVE and entries[0][4:6] == [pid, _started(pid)]:
                _store(fd, lane, [boot, entries[1:]])
    except _ERRORS:
        pass


def clear(*lanes):
    """Forget the requested lanes, including any interrupted writes. False means retry."""
    if not lanes or any(type(lane) is not str or lane not in LANES for lane in lanes):
        return False
    try:
        with ExitStack() as stack:
            try:
                fd = _directory(stack)
            except FileNotFoundError:
                return True
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for lane in lanes + ((_TRAIL, _LAST_MODEL) if "reply" in lanes else ()):
                for suffix in (".json", ".next"):
                    try:
                        os.unlink(lane + suffix, dir_fd=fd)
                    except FileNotFoundError:
                        pass
            return True
    except _ERRORS:
        return False


def emit(lane, phase, *, engine="", ref=0, focus=""):
    """Best effort only. Never wait on another writer, accept free text or flush to disk synchronously."""
    if type(lane) is not str or lane not in LANES or not _valid(phase, engine, ref, focus):
        return
    try:
        with ExitStack() as stack:
            fd = _directory(stack, write=True)
            boot, pid = _boot(), os.getpid()
            now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
            start = _started(pid)
            if start is None:
                return
            head = [phase, engine, ref, now, pid, start, focus]
            entries = _rows(fd, lane, boot, now)
            live = [head] if phase in ACTIVE else []
            saved = [] if live else [head]
            for row in entries:
                if row[0] in ACTIVE:
                    # One live slot per lane. A competing busy reply must not
                    # end work in another process or for a different record.
                    unrelated = row[4:6] != [pid, start] or (ref and row[2] and row[2] != ref)
                    if unrelated and live and lane == "reply":
                        return  # Another Reply process still owns this turn.
                    if not live and unrelated and (lane == "reply" or phase != "paused"):
                        live.append(row)
                elif row[:3] != head[:3] or row[6] != focus:
                    saved.append(row)
            _store(fd, lane, [boot, live + saved[:2]])
            if lane == "reply" and (not live or live[0] is head):
                _transition(fd, boot, head, entries)
    except _ERRORS:
        pass


def read():
    """Return live work first, then recent distinct outcomes, newest first in each group."""
    rows = []
    try:
        with ExitStack() as stack:
            fd = _directory(stack)
            boot, now = _boot(), time.clock_gettime_ns(time.CLOCK_BOOTTIME)
            for lane in LANES:
                try:
                    for phase, engine, ref, stamp, _, _, focus in _rows(fd, lane, boot, now):
                        label, detail = PHASES[phase]
                        rows.append(
                            dict(
                                lane=lane,
                                phase=phase,
                                engine=engine,
                                ref=ref,
                                age=(now - stamp) / 1e9,
                                live=phase in ACTIVE,
                                label=label,
                                detail=detail,
                                **({"focus": focus} if focus else {}),
                            )
                        )
                except _ERRORS:
                    continue
    except _ERRORS:
        return []
    return sorted(rows, key=lambda row: (not row["live"], row["age"]))


def _model_turn(steps):
    return steps[-1][0] in TERMINAL and any(
        phase in {"thinking", "planning", "rethinking", "challenging", "drafting", "answering"} for phase, _, _ in steps
    )


def _steps(fd, boot, entries, *, previous=False):
    # Tie the timing file to the verified snapshot. A mismatched or interrupted
    # write never advertises work after a worker died or a new turn started.
    data = _load(fd, _LAST_MODEL if previous else _TRAIL)
    if not entries or not data:
        return []
    saved_boot, pid, start, updated, steps = data
    head = entries[0]
    if (
        saved_boot != boot
        or any(type(value) is not int for value in (pid, start, updated))
        or not 0 < pid <= 2**31 - 1
        or start < 0
        or not 0 <= updated <= head[3]
        or type(steps) is not list
        or not 1 <= len(steps) <= _LIMIT
    ):
        return []
    last = 0
    for i, (phase, engine, stamp) in enumerate(steps):
        if (
            not _valid(phase, engine, 0, "")
            or type(stamp) is not int
            or not last <= stamp <= updated
            or (phase in TERMINAL and i != len(steps) - 1)
        ):
            return []
        last = stamp
    if updated - steps[0][2] > 150 * 10**9:
        return []
    if previous:
        return steps if _model_turn(steps) and last == updated else []
    if head[3:6] != [updated, pid, start] or steps[-1][:2] != head[:2]:
        return []
    return steps


def _transition(fd, boot, head, entries):
    phase, engine, _, now, pid, start, _ = head
    try:
        steps = _steps(fd, boot, entries)
    except (ValueError, TypeError, IndexError, KeyError, OverflowError, RecursionError):
        steps = []  # Recover from bad timing data on the next valid update.
    if phase == "reading" or not steps or entries[0][4:6] != [pid, start] or steps[-1][0] in TERMINAL:
        steps = []
    if not steps or steps[-1][:2] != [phase, engine]:
        steps.append([phase, engine, now])
    steps = steps[-_LIMIT:]
    record = [boot, pid, start, now, steps]
    _store(fd, _TRAIL, record)
    if _model_turn(steps):
        _store(fd, _LAST_MODEL, record)


def trail():
    """Live turn, then its outcome. Status shortcuts keep the last model run visible."""
    try:
        with ExitStack() as stack:
            fd = _directory(stack)
            boot, now = _boot(), time.clock_gettime_ns(time.CLOCK_BOOTTIME)
            entries = _rows(fd, "reply", boot, now)
            steps = _steps(fd, boot, entries)
            if [step[0] for step in steps] in (["reading", "complete"], ["reading", "preparing", "complete"]):
                try:
                    prior = _steps(fd, boot, entries, previous=True)
                    if prior and now - prior[-1][2] <= 86400 * 10**9:
                        steps = prior
                except _ERRORS:
                    pass  # A damaged archive should not hide a valid current snapshot.
            result = []
            for index, (phase, engine, stamp) in enumerate(steps):
                live = index == len(steps) - 1 and phase in ACTIVE
                end = now if live else steps[index + 1][2] if phase in ACTIVE else stamp
                result.append(
                    dict(
                        lane="reply",
                        phase=phase,
                        engine=engine,
                        label=PHASES[phase][0],
                        age=(now - stamp) / 1e9,
                        live=live,
                        duration=(end - stamp) / 1e9,
                    )
                )
            return result
    except _ERRORS:
        return []
