"""Private practice. Each timer tick runs at most one six-case batch."""

from contextlib import ExitStack, closing, nullcontext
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
import francis_capabilities as capabilities  # noqa: E402
from francis_initiative import Initiative, _quiet  # noqa: E402
import francis_life_state as state  # noqa: E402
import francis_life_worker as watcher  # noqa: E402
import francis_models as models  # noqa: E402
import francis_nightly as nightly  # noqa: E402
import francis_practice as lesson  # noqa: E402
from francis_practice_cases import CASES, matches  # noqa: E402
import francis_private_model as pm  # noqa: E402
from orb_message_store import OrbMessages  # noqa: E402

_LIMIT = 110
_DEFERRED = os.EX_TEMPFAIL  # The foreground owns the slot. No attempt to score.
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
    if "cycle" in data:
        if minutes < 0:
            return None
        # A calendar boundary during the quiet check must not cancel an eligible
        # round. Balance progress, alternating the starting model by cycle.
        order = lesson.ENGINES[:: 1 if data["cycle"] % 2 else -1]
        order = sorted(order, key=lambda key: len(data["scores"][key]))
        for engine in order:
            count = len(data["scores"][engine])
            if count < len(lesson.STEPS) and pm._available() >= pm.MIN_MIB[engine] + 16384:
                return engine, lesson.STEPS[count]
        return None
    recurring = "topic" in data
    if recurring and not 0 <= minutes < 1440:
        return None
    if data.get("reason") == "daytime":
        if minutes < 420:
            return None
        if minutes < 17 * 60:
            order = lesson.ENGINES[:: -1 if int(minutes // 10) % 2 else 1]
            for engine in order:
                count = len(data["scores"][engine])
                if count < len(lesson.STEPS):
                    return engine, lesson.STEPS[count]
        return "report"
    if minutes >= 420:
        return "report" if recurring or minutes < 540 else None
    count = sum(minutes >= start for start in (-120, 30, 120, 240, 300))
    # Give each model a turn even when its peer is unavailable for the entire night.
    order = lesson.ENGINES[:: -1 if int(minutes // 10) % 2 else 1]
    for engine in order:
        rows = data["scores"][engine]
        if len(rows) < count:
            return engine, lesson.STEPS[len(rows)]
    return None


def _enabled(*, need_auto=True):
    journal = state.read()
    return bool(
        journal
        and journal["work_enabled"]
        and not journal["paused_at"]
        and not state.current(journal)
        and state.watching()
        and (not need_auto or models.read("mode") == "auto")
    )


def _allowed(*, silent=False):
    settings = Initiative(state.sources.CHAT.parent)
    prefs = settings.prefs
    now = time.time()
    return (
        not settings.error
        and prefs.chat_context
        and not prefs.muted
        and now >= prefs.snoozed_until
        and (silent or not _quiet(prefs, now))
    )


def _chat_stamp():
    """Spot even a short Reply exchange that settled between two idle checks."""
    try:
        return state.sources._snapshot(state.sources.CHAT)
    except _ERRORS:
        return None


def _free():
    chat = state.sources.CHAT
    stamp = state.sources._snapshot(chat)
    with closing(sqlite3.connect(chat.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        free = not db.execute(_BUSY, (time.time(),)).fetchone()
    return free and stamp == state.sources._snapshot(chat)


def _current(data, task, *, running=False):
    recurring = "topic" in data
    if (
        not watcher._available(time.monotonic(), checking_model=running)
        or not _enabled(need_auto=not recurring or task != "report")
        or not _allowed(silent=recurring and task != "report")
    ):
        return False
    stored = (
        nightly.continuous()
        if "cycle" in data
        else nightly.daytime()
        if data.get("reason") == "daytime"
        else nightly.current()
        if recurring
        else lesson.read()
    )
    if stored != data or not _free():
        return False
    if running and "cycle" in data:
        return pm._available() >= 8192
    # Once admitted, a worker can finish across a timer boundary.
    pending = due(data, datetime.now())
    if task == "report":
        return pending == task
    return (
        isinstance(pending, tuple)
        and (running or pending == task)
        and pm._available() >= (8192 if running else pm.MIN_MIB[task[0]] + 16384)
    )


def _mark(run, engine, step, phase):
    """Publish only the worker's current operation, never a prompt, answer or score."""
    mode = "continuous" if "cycle" in run else "daytime" if run.get("reason") == "daytime" else "nightly"
    topic = run.get("topic", "correction")
    return capabilities.running(f"lesson.run.{mode}.{topic}.{engine}.{step}.{phase}")


def _test(model, engine, step, rows, deadline, run=None, *, report=False):
    import francis_bolt_chat as chat

    bank = CASES
    if run and "topic" in run:
        bank = nightly.drills.cases(run["topic"], run["day"], cycle=run.get("cycle"))
        instruction = nightly.test_instruction(run, engine, step, rows)
    else:
        key = lesson.winner(rows) if step == "transfer" else step
        instruction = lesson.TACTICS.get(key, "")
    cases = bank[6:] if step in ("check", "transfer") else bank[:6]
    bits = []
    for index, case in enumerate(cases, 1):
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
        if instruction:
            messages[0]["content"] += "\n" + instruction
        remaining = deadline - time.monotonic()
        if remaining < 1:
            raise ValueError
        with _mark(run, engine, step, f"case{index}") if report else nullcontext():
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


def _batch(engine, step, *, recurring=False, daytime=False, ongoing=False):
    data = (
        nightly.continuous()
        if ongoing
        else nightly.daytime()
        if daytime
        else nightly.current()
        if recurring
        else lesson.read()
    )
    if not data or not _current(data, (engine, step)):
        return _DEFERRED
    deadline = time.monotonic() + _LIMIT
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    with ExitStack() as stack:
        try:
            model = stack.enter_context(
                pm.PrivateModel(engine, deadline, loading=lambda: _mark(data, engine, step, "loading"))
            )
        except pm.PrivateUnavailable as exc:
            # The Reply pool can own the nonblocking lease after a turn ends.
            if isinstance(exc.__context__, BlockingIOError) or str(exc) == "Another local Reply model is in use.":
                return _DEFERRED
            raise
        if not _current(data, (engine, step), running=True):
            return _DEFERRED
        stack.callback(activity.finish, "model")
        with (
            capabilities.running("local.continuous" if ongoing else "local.daytime" if daytime else "local.nightly"),
            capabilities.running("lesson.study." + data.get("topic", "correction")),
        ):
            activity.emit("model", _PHASE[step], engine=engine)
            model.reuse_prefix = True
            bits = _test(model, engine, step, data["scores"][engine], deadline, data, report=True)
    print(bits, end="", flush=True)
    return 0


def _supervise(data, task):
    python = "/usr/bin/python3"
    action = "--night-batch" if "topic" in data else "--batch"
    if data.get("reason") == "daytime":
        action = "--day-batch"
    if "cycle" in data:
        action = "--ongoing-batch"
    cmd = [python, "-IB", "-c", pm._LAUNCH, str(os.getpid()), python, "-IB", str(_HERE), action, *task]
    stamp = _chat_stamp()
    if stamp is None:
        return _DEFERRED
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
                if _chat_stamp() != stamp or not _current(data, task, running=True):
                    return _DEFERRED if "cycle" in data else None
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.1)
            if child.returncode == _DEFERRED:
                return _DEFERRED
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
    message = nightly.report(data) if "topic" in data else lesson.report(data)
    inbox = OrbMessages(chat.parent.parent)
    if inbox.file != chat:
        raise ValueError
    with inbox._transaction() as db:
        if (
            db.execute(_BUSY, (time.time(),)).fetchone()
            or not _enabled(need_auto="topic" not in data)
            or not _allowed()
            or not watcher._available(time.monotonic())
            or due(data, datetime.now()) != "report"
        ):
            return False
        if not db.execute(
            "SELECT 1 FROM message WHERE author='Francis' AND reply_to IS NULL AND body=? LIMIT 1", (message,)
        ).fetchone():
            with capabilities.running("local.post_report"):
                inbox._append(db, "Francis", message)
    data["posted"] = True
    return True


def _idle():
    return watcher._available(time.monotonic()) and _free()


def _deliver(message, *, guard=None):
    if not _enabled(need_auto=False) or not _allowed() or not _idle():
        return False
    chat = state.sources.CHAT
    inbox = OrbMessages(chat.parent.parent)
    if inbox.file != chat:
        return False
    with inbox._transaction() as db:
        if (
            db.execute(_BUSY, (time.time(),)).fetchone()
            or not _allowed()
            or not _enabled(need_auto=False)
            or not watcher._available(time.monotonic())
            or (guard is not None and not guard())
        ):
            return False
        if not db.execute(
            "SELECT 1 FROM message WHERE author='Francis' AND reply_to IS NULL AND body=?", (message,)
        ).fetchone():
            with capabilities.running("local.post_report"):
                inbox._append(db, "Francis", message)
    return True


def _share_gain():
    if not _allowed():
        return
    fd = state.lock("practice.lock", create=False)
    try:
        book = nightly.read()
        if not nightly._always(book):
            return
        for run in reversed(book.get("cycles", [])):
            if run["posted"] or not nightly.complete(run):
                continue
            if any(nightly._gain(run, engine) for engine in lesson.ENGINES):
                if _deliver(nightly.continuous_result(run)):
                    run["posted"] = True
                    nightly._save(book)
                return
    finally:
        os.close(fd)


def _night(now):
    data = nightly.current()
    if not data or data["day"] < now.date().isoformat():
        # Reserve the dated lesson before choosing any ongoing topic. Quiet
        # hours delay posting the result but allow silent work to continue.
        if not _enabled(need_auto=now.hour < 7) or not _allowed(silent=True) or not _idle():
            return None
        data = nightly.begin(now.date())
    return data


def tick(*, recurring=False, daytime=False, ongoing=False):
    if ongoing:
        if not _enabled() or not _allowed(silent=True) or not _idle():
            return False
        data = nightly.begin_continuous(datetime.now().date())
    elif daytime:
        data = nightly.daytime()
    elif recurring:
        book = nightly.read()
        now = datetime.now()
        if not book or not book["enabled"] or book["first"] > now.date().isoformat():
            return False
        data = _night(now)
    else:
        data = lesson.read()
    task = due(data, datetime.now())
    if not task:
        return False
    stamp = _chat_stamp()
    if stamp is None:
        return False
    with _mark(data, *task, "waiting") if watcher.QUIET and task != "report" else nullcontext():
        for _ in range(watcher.QUIET):
            if _chat_stamp() != stamp or not _current(data, task):
                return False
            time.sleep(1)
    if _chat_stamp() != stamp or not _current(data, task):
        return False
    if task != "report":
        started = time.monotonic()
        bits = _supervise(data, task)
        if bits == _DEFERRED or _chat_stamp() != stamp:
            return False
        if bits is None:
            if ongoing:
                try:
                    import francis_improvement

                    fd = state.lock("practice.lock", create=False)
                    try:
                        if _current(data, task) and _chat_stamp() == stamp:
                            francis_improvement.round_time(None)
                    finally:
                        os.close(fd)
                except _ERRORS:
                    pass
            return False
    fd = state.lock("practice.lock", create=False)
    try:
        if not _current(data, task, running=task != "report") or _chat_stamp() != stamp:
            return False
        if task == "report":
            if not _post(data):
                return False
        else:
            engine, step = task
            data["scores"][engine][step] = bits
        if recurring or daytime or ongoing:
            nightly.save_run(data)
            if ongoing:
                try:
                    import francis_improvement

                    francis_improvement.round_time(time.monotonic() - started)
                except _ERRORS:
                    pass
        else:
            lesson._save(data)
        return True
    finally:
        os.close(fd)


def scheduled():
    """Use one timer and one inference slot. Dated work gets first choice."""
    book = nightly.read()
    if not nightly._always(book):
        if not tick(recurring=True):
            tick(daytime=True)
        return
    stamp = _chat_stamp()
    if stamp is None or not _enabled(need_auto=False) or not _allowed(silent=True) or not _free():
        return
    defer = False
    try:
        import francis_improvement as improve

        defer = improve.review(_deliver)
    except _ERRORS:
        pass
    if _chat_stamp() != stamp or not _enabled(need_auto=False) or not _allowed(silent=True) or not _idle():
        return
    now = datetime.now()
    if book["first"] <= now.date().isoformat():
        night = _night(now)
        if night is None:
            return
        task = due(night, now)
        if task and (task != "report" or _allowed()):
            tick(recurring=True)
            return
    task = due(nightly.daytime(), now)
    if task and (task != "report" or _allowed()):
        tick(daytime=True)
        return
    import francis_discretion as timing

    try:
        if timing.read() is None:
            _share_gain()
        elif timing.check(sys.modules[__name__], defer=defer):
            return
    except timing._ERRORS:
        pass  # Never turn a missing judgment into permission to interrupt.
    if not defer:
        import francis_tuning as tuning
        import francis_weights as weights

        if _enabled() and timing._unoccupied():
            tuning.sync()
        try:
            if weights.check(sys.modules[__name__]):
                return
        except weights._ERRORS:
            pass  # No decision about new weights may block ordinary practice.
        tick(ongoing=True)


def main(args):
    if len(args) == 3 and args[0] == "--weight-step":
        import francis_weights as weights

        return weights.calculate(sys.modules[__name__], *args[1:])
    if len(args) == 3 and args[0] == "--timing-step":
        import francis_discretion as timing

        return timing.calculate(sys.modules[__name__], *args[1:])
    if len(args) == 2 and args[0] == "--enroll":
        lesson.enroll(date.fromisoformat(args[1]))
    elif args == ["--tick"]:
        tick()
    elif args == ["--nightly"]:
        scheduled()
    elif args == ["--continuous"]:
        if not nightly.set_continuous(True):
            return 1
    elif len(args) == 2 and args[0] == "--daytime":
        now = datetime.now()
        if not 7 <= now.hour < 17 or args[1] != now.date().isoformat():
            return 2
        nightly.start_daytime(now.date())
    elif args == ["--enable-nightly"]:
        nightly.configure(True)
    elif (
        len(args) == 3
        and args[0] in ("--batch", "--night-batch", "--day-batch", "--ongoing-batch")
        and args[1] in lesson.ENGINES
        and args[2] in lesson.STEPS
    ):
        return _batch(
            *args[1:],
            recurring=args[0] == "--night-batch",
            daytime=args[0] == "--day-batch",
            ongoing=args[0] == "--ongoing-batch",
        )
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
    if sys.argv[1:2] in (["--nightly"], ["--timing-step"], ["--weight-step"]):
        # The read-only Reply focus flag is on the same login session's bus.
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={pm._RUN}/bus"
    try:
        raise SystemExit(main(sys.argv[1:]))
    except _ERRORS:
        raise SystemExit(1) from None
