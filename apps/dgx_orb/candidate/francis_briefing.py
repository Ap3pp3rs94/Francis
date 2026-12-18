"""Owner-requested Home summaries. Only fixed phrases and bounded counts leave this process."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
import base64
import fcntl
import hashlib
import io
import json
import os
import select
from pathlib import Path
import stat
import subprocess
import threading
import time
import wave

import francis_context as desktop
import francis_initiative as initiative
import francis_launcher as launcher
import francis_resident as resident
from francis_workspace import MAX_CASES, rehearse

ENTRY = Path.home() / ".local/share/francis/speech-warm-v1/run"
DIGEST = "ffc0237958178f85b5a06b99ded2b374618848e0cb440a76819dac62dfd95a74"
PLAYER = "/usr/bin/pw-play"
STALE = "Refresh this workspace before listening. The reading changed or expired."
QUIET = "Francis is paused or in quiet hours. The summary stays silent."
STOPPED = "Summary stopped."
UNAVAILABLE = "I couldn’t verify the local voice. The written summary is still here."
DESKTOP = "I need an active, unlocked DGX desktop to speak."
FAILED = "I couldn’t play the summary. Check your local audio output."
BUSY = "A summary is already in progress."
MAX_AGE = 60


class Refused(Exception):
    pass


def check(ok, message=STALE):
    if not ok:
        raise Refused(message)


@dataclass(frozen=True)
class Choice:
    tab: str
    days: int = 30
    away: bool = True
    done: frozenset = frozenset()
    backups: frozenset = frozenset()


def recent(stamp):
    now = time.time()
    return (
        type(stamp) in (float, int)
        and 0 <= now - stamp <= MAX_AGE
        and datetime.fromtimestamp(stamp).date() == date.today()
    )


def count(n, ending):
    return f"{n} {'item' if n == 1 else 'items'} {ending}"


def words(view, choice):
    """No user text, board name, date, identifier or model response in speech."""
    check(view["state"] == "current" and recent(view["read_at"]))
    cases = view["cases"]
    check(len(cases) <= MAX_CASES and len(cases) == len(view["items"]))
    check(
        all(
            c["board"] == view["scope"]
            and view["items"][c["id"]] == c
            and c["status"] in ("done", "queued", "running", "blocked", "unknown")
            and all(k in view["items"] for k in c["depends"])
            for c in cases
        )
    )
    active = [c for c in cases if c["status"] != "done"]
    check(len(view["open"]) == len(active) and {c["id"] for c in view["open"]} == {c["id"] for c in active})
    if choice.tab == "focus":
        check(not choice.done and not choice.backups)
        if not active:
            return (
                "There are no open items in this workspace. You can include completed work in Focus."
                if cases
                else "This workspace has no recorded items. Start by adding a commitment in Focus."
            )
        blocked = sum(c["status"] == "blocked" for c in active)
        uncertain = sum(c["status"] == "unknown" for c in active)
        missing = sum(not c["due"] for c in active)
        overdue = sum(bool(c["due"]) and date.fromisoformat(c["due"]) < date.today() for c in active)
        lead = "You have " + count(len(active), "open in this workspace. ")
        if blocked:
            return (
                lead + f"{blocked} {'is' if blocked == 1 else 'are'} on hold. Check the evidence for a blocker first."
            )
        if uncertain:
            return lead + f"I couldn't verify the status of {uncertain}. Check the source before deciding."
        if overdue:
            return lead + f"{overdue} {'is' if overdue == 1 else 'are'} overdue. Start with the earliest deadline."
        if missing:
            return (
                lead + f"{missing} {'has' if missing == 1 else 'have'} no due date. Check which needs a deadline first."
            )
        return lead + "The open items all have dates. Review the earliest deadline first."
    check(
        choice.tab == "outlook"
        and type(choice.days) is int
        and choice.days in (7, 30, 90)
        and type(choice.away) is bool
    )
    check(choice.done.isdisjoint(choice.backups) and choice.done <= {c["id"] for c in active})
    rows = rehearse(view, choice.days, choice.away, choice.done, date.today(), covering=choice.backups)
    # Count the projected open rows only. Assumed completions leave the
    # simulation, but never change the source reading or Focus totals.
    pending = [rows[c["id"]] for c in active if rows[c["id"]]["state"] != "restored"]
    states = Counter(r["state"] for r in pending)
    mode = "away" if choice.away else "available"
    lead = f"In this simulation, you're {mode} for {choice.days} days. "
    if choice.done or choice.backups:
        lead += (
            "It assumes "
            + " and ".join(
                f"{n} {label}" + ("s" if n != 1 else "")
                for n, label in ((len(choice.done), "completion"), (len(choice.backups), "backup"))
                if n
            )
            + ". "
        )
    if not active:
        return lead + "No open work is recorded. Add a commitment to try the scenario."
    if not pending:
        return lead + "All open work is assumed complete. Check the real status in Focus."
    lead += ("That leaves " if choice.done else "You have ") + count(len(pending), "open. ")
    if states["away"]:
        lead += count(states["away"], "would need you. ")
    facts = [
        f"{n} {'is' if n == 1 else 'are'} {label}"
        for state, label in (("blocked", "blocked"), ("waiting", "waiting"), ("unknown", "unverified"))
        if (n := states[state])
    ]
    if facts:
        lead += (", ".join(facts[:-1]) + " and " if len(facts) > 1 else "") + facts[-1] + ". "
    # Dates are a separate dimension and may be missing on a blocked item.
    missing = sum(not r["due"] for r in pending)
    if missing:
        lead += f"{missing} {'has' if missing == 1 else 'have'} no due date. "
    if states["blocked"]:
        return lead + "Review blockers in Focus."
    if states["away"]:
        return lead + "Try a backup to see what changes."
    if states["waiting"]:
        return lead + "Check the prerequisites in Focus."
    if states["unknown"]:
        return lead + "Check ownership and status first."
    if missing:
        return lead + "Confirm the missing dates in Focus."
    return lead + "Check deadlines and coverage in Focus."


def permission(binding, *, local_only=False):
    check(resident._stop() is False, STOPPED)
    prefs = initiative.Initiative(launcher.BUBBLE.parent / "runtime/conversation")
    now = time.time()
    check(
        not prefs.error
        and not prefs.prefs.muted
        and now >= prefs.prefs.snoozed_until
        and not initiative._quiet(prefs.prefs, now),
        QUIET,
    )
    if not local_only:
        check(desktop.ready(binding) is True, DESKTOP)


def verified_entry():
    path = ENTRY
    check(path.resolve(strict=True) == path, UNAVAILABLE)
    for item, mode in ((path.parent, stat.S_IFDIR | 0o700), (path, stat.S_IFREG | 0o700)):
        info = item.lstat()
        check(info.st_uid == os.getuid() and info.st_mode == mode, UNAVAILABLE)
    check(info.st_nlink == 1 and 1 <= info.st_size <= 32768, UNAVAILABLE)
    check(hashlib.sha256(path.read_bytes()).hexdigest() == DIGEST, UNAVAILABLE)
    return path


def _render(job, text):
    check(len(text) <= 320 and len(text.split()) <= 45, UNAVAILABLE)
    packet = json.dumps({"text": text}, separators=(",", ":")).encode() + b"\n"
    data = job.pipe([verified_entry()], packet, playing=False)
    check(0 < len(data) < 2200000 and data.count(b"\n") == 1, UNAVAILABLE)
    reply = json.loads(data)
    check(type(reply) is dict and set(reply) == {"wav"}, UNAVAILABLE)
    raw = base64.b64decode(reply["wav"], validate=True)
    with wave.open(io.BytesIO(raw), "rb") as w:
        frames = w.getnframes()
        check(w.getparams()[:3] == (1, 2, 24000) and 3600 < frames <= 720000, UNAVAILABLE)
        pcm = w.readframes(frames)
        check(len(pcm) == 2 * frames and any(pcm), UNAVAILABLE)
        return pcm


def _play(job, pcm):
    job.pipe(
        [PLAYER, "--remote=pipewire-0", "--format=s16", "--channels=1", "--rate=24000", "--latency=30ms", "-"],
        pcm,
        playing=True,
    )


class Delivery:
    """One fresh click, no replay, queue, audio files or automatic speech."""

    def __init__(self, model, view, choice, binding):
        self.model = model
        self.source = {k: view[k] for k in ("scope", "key", "name", "read_at")}
        self.choice = choice
        self.binding = binding
        self.deadline = time.monotonic() + 48
        self.lock = threading.Lock()
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.note = "Checking this reading on your DGX…"
        self.process = None

    def start(self):
        threading.Thread(target=self.run, name="francis-summary", daemon=True).start()

    def cancel(self):
        self.cancelled.set()
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                self.process.kill()

    def guard(self):
        check(not self.cancelled.is_set() and time.monotonic() < self.deadline, STOPPED)
        check(recent(self.source["read_at"]))

    def reading(self):
        self.guard()
        try:
            fresh = self.model.fresh(self.source)
        except (OSError, ValueError, RuntimeError, KeyError):
            raise Refused(STALE) from None
        check(all(fresh[k] == self.source[k] for k in ("key", "name", "scope")))
        return words(fresh, self.choice)

    def confirm_playback(self, *, check_desktop=True):
        # Desktop verification can block. Re-read the evidence after it and
        # recheck the local stop and quiet controls just before releasing PCM.
        self.guard()
        if check_desktop:
            permission(self.binding)
        check(self.reading() == self.text)
        permission(self.binding, local_only=True)
        self.guard()

    audio_limit = 1440000
    playback_limit = 33

    def synthesize(self):
        return _render(self, self.text)

    def _stream(self, child, payload, deadline):
        """Feed full readings without blocking Home or replaying a prefix.

        A timed-out communicate followed by communicate(None) can leave
        stdin partly written. Keep an explicit offset and bound each write
        to the amount that fits when the pipe becomes writable.
        """
        check(0 < len(payload) <= self.audio_limit, FAILED)
        self.confirm_playback(check_desktop=False)
        fd = child.stdin.fileno()
        os.set_blocking(fd, False)
        poller = select.poll()
        poller.register(fd, select.POLLOUT)
        remaining = memoryview(payload)
        due = time.monotonic() + 0.5
        while True:
            self.guard()
            now = time.monotonic()
            if now >= due:
                self.confirm_playback()
                now = time.monotonic()
                due = now + 0.5
            left = min(due, deadline) - now
            check(left > 0, FAILED)
            if not remaining:
                try:
                    rc = child.wait(timeout=left)
                    self.guard()
                    check(rc == 0, FAILED)
                    return
                except subprocess.TimeoutExpired:
                    continue
            events = poller.poll(max(1, int(left * 1000)))
            if not events:
                continue
            # Cancellation kills the child and can surface as POLLERR.
            self.guard()
            check(events[0][1] == select.POLLOUT, FAILED)
            try:
                n = os.write(fd, remaining[: select.PIPE_BUF])
            except BlockingIOError:
                continue
            except BrokenPipeError:
                self.guard()
                raise Refused(FAILED) from None
            check(n > 0, FAILED)
            remaining = remaining[n:]
            if not remaining:
                child.stdin.close()

    def pipe(self, args, payload, *, playing):
        env = {"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"}
        if playing:
            env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
        deadline = min(self.deadline, time.monotonic() + (self.playback_limit if playing else 25))
        problem = FAILED if playing else UNAVAILABLE
        self.guard()
        with subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if playing else subprocess.PIPE,
            close_fds=True,
            cwd="/",
            env=env,
        ) as child:
            try:
                with self.lock:
                    self.process = child
                if playing and len(payload) > select.PIPE_BUF:
                    return self._stream(child, payload, deadline)
                while True:
                    if playing:
                        # Also cover revocation during process creation. Never
                        # resend the buffer on a timed-out communicate call.
                        self.confirm_playback(check_desktop=payload is None)
                    else:
                        self.guard()
                    left = deadline - time.monotonic()
                    check(left > 0, problem)
                    try:
                        data, _ = child.communicate(payload, timeout=min(0.55, left))
                        check(not self.cancelled.is_set(), STOPPED)
                        check(child.returncode == 0, problem)
                        return data
                    except subprocess.TimeoutExpired:
                        payload = None
                        if not playing:
                            permission(self.binding)
            finally:
                with self.lock:
                    self.process = None
                if child.poll() is None:
                    child.kill()

    def run(self):
        fd = None
        try:
            self.guard()
            if self.binding is None:
                self.binding = launcher._bind(False)
            permission(self.binding)
            self.text = self.reading()
            self.guard()
            fd = os.open(verified_entry().parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Refused(BUSY)
            self.note = "Preparing your summary locally…"
            pcm = self.synthesize()
            self.confirm_playback()
            self.note = "Reading this summary aloud…"
            _play(self, pcm)
            self.guard()
            self.note = "Summary finished."
        except Refused as exc:
            self.note = STOPPED if self.cancelled.is_set() else str(exc)
        except Exception:
            self.note = STOPPED if self.cancelled.is_set() else UNAVAILABLE
        finally:
            if fd is not None:
                os.close(fd)
            self.done.set()
