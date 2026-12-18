"""Francis's optional local judgment about speaking up after an improvement.

A one-time supervised update of Bolt's output layer, used only on later, verified
practice gains. The only inference input is a skill, a fixed reason and a count.
The model can withhold an optional update. It cannot grant permission to speak.
"""

import base64
from datetime import date
import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import tempfile
import time

import francis_activity as activity
import francis_capabilities as calls
import francis_nightly as nightly
import francis_practice as practice
import francis_private_model as pm
import francis_timing_model as model

_NAME = "timing-v1.json"
_LIMIT = 32768
_ERRORS = (*nightly._ERRORS, RuntimeError, pm.PrivateUnavailable, subprocess.SubprocessError)
_PHASES = {
    "local.timing_load": "I’m preparing Bolt for a timing check.",
    "local.timing_examples": "I’m running synthetic examples through Bolt to learn when to speak up.",
    "local.timing_fit": "I’m adjusting a small set of weights in Bolt’s output layer.",
    "local.timing_test": "I’m comparing the original and adjusted weights on two subjects I left out of training.",
    "local.timing_choose": "I’m deciding whether a verified improvement is worth mentioning.",
}


def _digest(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _valid(data):
    if (
        type(data) is not dict
        or data.keys() != {"enabled", "id", "cursor", "last", "decision", "retry", "test"}
        or type(data["enabled"]) is not bool
        or not re.fullmatch("[a-f0-9]{32}", data["id"])
        or type(data["cursor"]) is not int
        or not 0 <= data["cursor"] <= 2147483647
        or type(data["retry"]) is not int
        or data["retry"] < 0
        or data["decision"] not in ("", "map", "shared")
        or (data["last"] != "" and date.fromisoformat(data["last"]).isoformat() != data["last"])
    ):
        raise ValueError
    test = data["test"]
    if test is None:
        if data["decision"]:
            raise ValueError
        return
    if not data["enabled"] or type(test) is not dict or test.keys() != {"day", "scores", "vector", "checksum"}:
        raise ValueError
    if (
        not nightly._day(test["day"])
        or type(test["scores"]) is not list
        or len(test["scores"]) != 2
        or any(not re.fullmatch("[01]{28}", bits) for bits in test["scores"])
        or test["checksum"] != _digest([test["day"], test["scores"], test["vector"]])
        or bool(test["vector"]) != won(test["scores"])
        or type(test["vector"]) is not str
        or (not test["vector"] and data["decision"])
    ):
        raise ValueError
    if test["vector"]:
        model.validate_vector(base64.b64decode(test["vector"], validate=True))


def won(scores):
    prior, trained = scores
    return (
        trained != prior
        and practice._preserves(prior, trained)
        and trained.count("1") >= 25
        and all(
            bit == "1" for bit, (_, speak) in zip(trained, model.examples(evaluation=True), strict=True) if not speak
        )
    )


def read():
    return practice._read_private(_NAME, _LIMIT, _valid)


def _save(data):
    _valid(data)
    practice._write_private(_NAME, data)


def configure(enabled):
    fd = practice.state.lock("practice.lock")
    try:
        book = nightly.read()
        if enabled and (not nightly._always(book) or not nightly._permitted()):
            return False
        try:
            old = read()
        except _ERRORS:
            if enabled:
                raise
            old = None
        if enabled and old and old["enabled"]:
            return True
        if not enabled:
            import francis_tuning as tuning

            try:
                tuning.forget_timing()
            except tuning._ERRORS:
                pass
        cursor = max((run["cycle"] for run in (book or {}).get("cycles", ())), default=0)
        _save(
            dict(
                enabled=enabled,
                id=secrets.token_hex(16),
                cursor=cursor,
                last=old["last"] if old else "",
                decision="",
                retry=0,
                test=None,
            )
        )
        return True
    finally:
        os.close(fd)


def _best(run):
    return max(
        (
            (after - before, key, before, after)
            for key, before, after, changed in nightly._result(run)["scores"]
            if changed
        ),
        default=None,
    )


def note(run):
    """Use Francis's own recorded decision and proof, including for a later follow-up."""
    _, key, before, after = _best(run)
    change = nightly.change_text(run["topic"], nightly._gain(run, key))
    return (
        f"I’ve been working on {nightly._TOPICS[run['topic']]}. In Auto I’ll {change}. "
        f"With {key.title()}, I got {after} of 12 details right on fresh examples, up from {before}.\n"
        f"Practice {run['cycle']} · {run['day']}"
    )


def summary():
    try:
        data = read()
        if not data:
            return "My practice changes how I answer. I haven’t enabled weight training for when to speak up."
        if not data["enabled"]:
            return "I’ve turned off my timing adapter. I keep optional practice gains on the map."
        book = nightly.read()
        if not nightly._always(book) or not nightly._permitted():
            return "My work on when to speak up is paused."
        for key in calls.read():
            if key in _PHASES:
                return _PHASES[key]
        test = data["test"]
        if test is None:
            return "I plan to train a small set of Bolt weights on when to speak up. I have no verified result yet."
        prior, trained = (row.count("1") for row in test["scores"])
        result = (
            f"I trained a small Bolt adapter on 56 synthetic examples of when to speak up. "
            f"On 28 held-out examples, I matched the target {trained} times with it and {prior} without it. "
        )
        if not test["vector"]:
            return result + "I didn’t keep the change. Optional improvements stay on the map."
        result += "I use it only to decide whether to mention practice gains. My base models are unchanged."
        if data["decision"]:
            run = next((r for r in book.get("cycles", ()) if r["cycle"] == data["cursor"]), None)
            if run and nightly.complete(run) and _best(run):
                verb = "mentioned" if data["decision"] == "shared" and run["posted"] else "kept on the map"
                result += f" The last improvement I {verb} was about {model._SUBJECTS[run['topic']]}."
        return result
    except _ERRORS:
        return "I can’t verify my timing results right now."


def _unoccupied():
    """Read one existing, read-only GTK flag. No window contents, drafts or keystrokes."""
    try:
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        desc = bus.call_sync(
            "org.francis.OrbCenter",
            "/org/francis/OrbCenter",
            "org.gtk.Actions",
            "Describe",
            GLib.Variant("(s)", ("local-reply-state",)),
            None,
            Gio.DBusCallFlags.NO_AUTO_START,
            250,
            None,
        )
        return desc.unpack() == ((False, "", ["quiet"]),)
    except (ImportError, RuntimeError):
        return False
    except GLib.Error:
        return False


def _latest(book, data, today):
    # Consider only the newest completed cycle, never a queue of old notices.
    run = next((r for r in reversed(book.get("cycles", [])) if nightly.complete(r)), None)
    if run and run["day"] == today and not run["posted"] and run["cycle"] > data["cursor"] and _best(run):
        return run
    return None


def _job(book, data, today):
    if not nightly._always(book) or not data or not data["enabled"]:
        return None
    if not data["test"]:
        return "train"
    if (
        not data["test"]["vector"]
        or data["last"] >= today
        or any(run["day"] == today and run["posted"] for run in book.get("cycles", ()))
    ):
        return None
    run = _latest(book, data, today)
    return str(run["cycle"]) if run else None


def _ready(w, stamp, job, *, running=False):
    if not stamp or stamp != w._chat_stamp() or not w._enabled() or not w._allowed(silent=job == "train"):
        return False
    if time.time() - stamp[-2] / 1e9 < (8 if job == "train" else 180):
        return False
    return (
        w.watcher._available(time.monotonic(), checking_model=running)
        and w._free()
        and _unoccupied()
        and pm._available() >= (8192 if running else pm.MIN_MIB["bolt"] + 16384)
    )


def calculate(w, job, token):
    """Supervised child. It has no delivery or persistence path."""
    data = read()
    book = nightly.read()
    today = date.today().isoformat()
    if not data or data["id"] != token or _job(book, data, today) != job or not _ready(w, w._chat_stamp(), job):
        return os.EX_TEMPFAIL
    signal.signal(signal.SIGTERM, lambda *_: exit_child())
    deadline = time.monotonic() + 95
    try:
        if job == "train":
            vector = model.train(deadline)
            scores = model.evaluate(deadline, vector)
            encoded = base64.b64encode(vector).decode() if won(scores) else ""
            result = dict(day=today, scores=scores, vector=encoded, checksum=_digest([today, scores, encoded]))
        else:
            run = _latest(book, data, today)
            text = model.prompt(run["topic"], run["reason"], _best(run)[0])
            model.frozen()
            with model.Session(deadline, base64.b64decode(data["test"]["vector"], validate=True)) as session:
                with calls.running("local.timing_choose"):
                    activity.emit("model", "comparing", engine="bolt")
                    result = session.choose(text)
        print(json.dumps(result, separators=(",", ":")), flush=True)
        return 0
    finally:
        activity.finish("model")


def exit_child():
    raise SystemExit(os.EX_TEMPFAIL)


def _supervise(w, job, data, stamp, *, action="--timing-step", reader=None):
    python = w.watcher._PYTHON
    args = [
        python,
        "-IB",
        "-c",
        pm._LAUNCH,
        str(os.getpid()),
        python,
        "-IB",
        str(w._HERE),
        action,
        job,
        data["id"],
    ]
    deadline = time.monotonic() + 100
    # An anonymous file avoids a blocked pipe for the 16 KiB adapter.
    with (
        tempfile.TemporaryFile(dir=pm._RUN) as output,
        subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.DEVNULL,
            cwd="/",
            umask=0o077,
            env=w.watcher._environment(),
        ) as child,
    ):
        try:
            while child.poll() is None:
                if time.monotonic() >= deadline or not _ready(w, stamp, job, running=True):
                    return None
                current = (reader or read)()
                if not current or current["id"] != data["id"] or not nightly._always(nightly.read()):
                    return None
                time.sleep(0.1)
            if child.returncode or time.monotonic() >= deadline or output.tell() > _LIMIT:
                return None
            output.seek(0)
            return json.load(output, object_pairs_hook=practice.state.sources._unique)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def _commit(w, job, expected, book, stamp, result):
    fd = practice.state.lock("practice.lock", create=False)
    try:
        data = read()
        today = date.today().isoformat()
        if (
            data != expected
            or nightly.read() != book
            or _job(book, data, today) != job
            or not _ready(w, stamp, job, running=True)
        ):
            return
        if job == "train":
            if type(result) is not dict or result.get("day") != today:
                return
            data["test"] = result
        else:
            if type(result) is not bool:
                return
            run = _latest(book, data, today)
            if result:
                # Reserve the day before appending. An uncertain write must never lead to a second interruption.
                previous = data["last"]
                data["last"] = today
                _save(data)
                if not w._deliver(note(run), guard=lambda: _unoccupied() and stamp == w._chat_stamp() and w._enabled()):
                    data["last"] = previous
                    _save(data)
                    return
                run["posted"] = True
                nightly._save(book)
            data.update(cursor=run["cycle"], decision="shared" if result else "map")
        data["retry"] = 0
        _save(data)
    finally:
        os.close(fd)


def check(w, *, defer):
    """Return whether this tick used the model. Keep ordinary practice independent."""
    if defer:
        return False
    stamp = w._chat_stamp()
    fd = practice.state.lock("practice.lock", create=False)
    try:
        data = read()
        book = nightly.read()
        job = _job(book, data, date.today().isoformat())
        if not job or time.time() < data["retry"] or not _ready(w, stamp, job):
            return False
        # Back off on failure, preemption or power loss. Never starve practice.
        data["retry"] = int(time.time()) + 1800
        _save(data)
    finally:
        os.close(fd)
    result = _supervise(w, job, data, stamp)
    if result is not None:
        _commit(w, job, data, book, stamp, result)
    return True
