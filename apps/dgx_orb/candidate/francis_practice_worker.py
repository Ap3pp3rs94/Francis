"""A dated, local correction lesson. Each timer tick runs at most one six-case batch."""

from contextlib import closing
from datetime import date, datetime, time as local_time
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time

_HERE = Path(__file__).resolve()
if __name__ == "__main__":
    sys.path.insert(0, str(_HERE.parent))

import francis_activity as activity  # noqa: E402
from francis_initiative import Initiative, _quiet  # noqa: E402
import francis_life_state as state  # noqa: E402
import francis_life_worker as watcher  # noqa: E402
import francis_models as models  # noqa: E402
import francis_practice as lesson  # noqa: E402
from francis_practice_cases import CASES, matches  # noqa: E402
import francis_private_model as pm  # noqa: E402
from orb_message_store import OrbMessages  # noqa: E402

_LIMIT = 110
_ERRORS = (*state._ERRORS, RuntimeError, sqlite3.Error, subprocess.SubprocessError)
_BUSY = "SELECT 1 FROM message WHERE status='sending' OR (status='waiting' AND expires>?) LIMIT 1"
_PHASE = dict(base="remembering", scope="comparing", source="comparing", check="challenging", transfer="comparing")
_FIELDS = {"updated": {"type": "string"}, "retained": {"type": "string"}}
_SCHEMA = dict(type="object", properties=_FIELDS, required=list(_FIELDS), additionalProperties=False)


def due(data, now):
    if not data or data["posted"]:
        return None
    morning = datetime.combine(date.fromisoformat(data["day"]), local_time())
    minutes = (now - morning).total_seconds() / 60
    if minutes >= 420:
        return "report" if minutes < 540 else None
    count = sum(minutes >= start for start in (-120, 30, 120, 240, 300))
    # Give each model a turn even when its peer is unavailable for the entire night.
    order = lesson.ENGINES[:: -1 if int(minutes // 10) % 2 else 1]
    for engine in order:
        rows = data["scores"][engine]
        if len(rows) < count:
            return engine, lesson.STEPS[len(rows)]
    return None


def _enabled():
    journal = state.read()
    return bool(
        journal
        and journal["work_enabled"]
        and not journal["paused_at"]
        and not state.current(journal)
        and state.watching()
        and models.read("mode") == "auto"
    )


def _allowed():
    settings = Initiative(state.sources.CHAT.parent)
    prefs = settings.prefs
    now = time.time()
    return (
        not settings.error
        and prefs.chat_context
        and not prefs.muted
        and now >= prefs.snoozed_until
        and not _quiet(prefs, now)
    )


def _free():
    chat = state.sources.CHAT
    stamp = state.sources._snapshot(chat)
    with closing(sqlite3.connect(chat.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        free = not db.execute(_BUSY, (time.time(),)).fetchone()
    return free and stamp == state.sources._snapshot(chat)


def _current(data, task, *, running=False):
    if not watcher._available(time.monotonic(), checking_model=running) or not _enabled() or not _allowed():
        return False
    if lesson.read() != data or not _free():
        return False
    # Once admitted, the worker keeps its slot across a ten-minute timer boundary.
    pending = due(data, datetime.now())
    if task == "report":
        return pending == task
    return (
        isinstance(pending, tuple)
        and (running or pending == task)
        and pm._available() >= (8192 if running else pm.MIN_MIB[task[0]] + 16384)
    )


def _test(model, engine, step, rows, deadline):
    import francis_bolt_chat as chat

    key = lesson.winner(rows) if step == "transfer" else step
    cases = CASES[6:] if step in ("check", "transfer") else CASES[:6]
    bits = []
    for case in cases:
        # Exercise the same transparent switch boundary as Reply without changing the user's model.
        prior = "bolt" if engine == "qwen" else "qwen"
        turns = [(f"/model {prior}", "Model selected."), *case.history, (f"/model {engine}", "Model selected.")]
        history = chat.continuity._select(reversed(turns), case.question)
        if tuple(history) != case.history:
            raise ValueError("The model switch lost context.")
        messages = chat._prompt(
            chat.companion.BUBBLE + case.question,
            None,
            {},
            history,
            models.Choice(engine, False),
            managed=False,
            conversation=False,
            synthetic=True,
        )
        if key in lesson.TACTICS:
            messages[0]["content"] += "\n" + lesson.TACTICS[key]
        remaining = deadline - time.monotonic()
        if remaining < 1:
            raise ValueError
        reply = model.generate(
            messages,
            max_tokens=96,
            temperature=0,
            seed=42,
            timeout=min(25, remaining),
            response_format={"type": "json_object", "schema": _SCHEMA},
        )
        (row,) = reply["choices"]
        message = row["message"]
        if (
            row.get("finish_reason") != "stop"
            or message.get("role") != "assistant"
            or any(message.get(k) for k in ("tool_calls", "function_call", "refusal"))
            or type(message.get("content")) is not str
            or len(message["content"]) > 1024
        ):
            raise ValueError
        answer = json.loads(message["content"])
        if type(answer) is not dict or set(answer) != set(_FIELDS) or not all(type(v) is str for v in answer.values()):
            raise ValueError
        bits.extend("1" if ok else "0" for ok in matches(case, answer))
    return "".join(bits)


def _batch(engine, step):
    data = lesson.read()
    if not data or not _current(data, (engine, step)):
        return 1
    deadline = time.monotonic() + _LIMIT
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        activity.emit("model", "preparing", engine=engine)
        with pm.PrivateModel(engine, deadline) as model:
            activity.emit("model", _PHASE[step], engine=engine)
            model.reuse_prefix = True
            bits = _test(model, engine, step, data["scores"][engine], deadline)
        print(bits, end="", flush=True)
        return 0
    finally:
        activity.finish("model")


def _supervise(data, task):
    python = "/usr/bin/python3"
    cmd = [python, "-IB", "-c", pm._LAUNCH, str(os.getpid()), python, "-IB", str(_HERE), "--batch", *task]
    deadline = time.monotonic() + _LIMIT
    with subprocess.Popen(
        cmd,
        cwd="/",
        env=watcher._environment(),
        umask=0o077,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as child:
        try:
            while child.poll() is None:
                if time.monotonic() >= deadline or not _current(data, task, running=True):
                    return None
                time.sleep(0.15)
            if not child.returncode and time.monotonic() < deadline:
                return child.stdout.read(13).decode("ascii")
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
    return None


def _post(data):
    chat = state.sources.CHAT
    message = lesson.report(data)
    inbox = OrbMessages(chat.parent.parent)
    if inbox.file != chat:
        raise ValueError
    with inbox._transaction() as db:
        if (
            db.execute(_BUSY, (time.time(),)).fetchone()
            or not _enabled()
            or not _allowed()
            or not watcher._available(time.monotonic())
            or due(data, datetime.now()) != "report"
        ):
            return False
        if not db.execute(
            "SELECT 1 FROM message WHERE author='Francis' AND reply_to IS NULL AND body=? LIMIT 1", (message,)
        ).fetchone():
            inbox._append(db, "Francis", message)
    data["posted"] = True
    return True


def tick():
    data = lesson.read()
    task = due(data, datetime.now())
    if not task:
        return False
    for _ in range(watcher.QUIET):
        if not _current(data, task):
            return False
        time.sleep(1)
    if not _current(data, task):
        return False
    if task != "report":
        bits = _supervise(data, task)
        if bits is None:
            return False
    fd = state.lock("practice.lock", create=False)
    try:
        if not _current(data, task, running=task != "report"):
            return False
        if task == "report":
            if not _post(data):
                return False
        else:
            engine, step = task
            data["scores"][engine][step] = bits
        lesson._save(data)
        return True
    finally:
        os.close(fd)


def main(args):
    if len(args) == 2 and args[0] == "--enroll":
        lesson.enroll(date.fromisoformat(args[1]))
    elif args == ["--tick"]:
        tick()
    elif len(args) == 3 and args[0] == "--batch" and args[1] in lesson.ENGINES and args[2] in lesson.STEPS:
        return _batch(*args[1:])
    else:
        return 2
    return 0


if __name__ == "__main__":
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit(2)
    os.chdir("/")
    os.umask(0o077)
    env = watcher._environment()
    os.environ.clear()
    os.environ.update(env)
    try:
        raise SystemExit(main(sys.argv[1:]))
    except _ERRORS:
        raise SystemExit(1) from None
