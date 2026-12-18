"""One evidence-led skill update per local day. Only synthetic text reaches training."""

import base64
from contextlib import ExitStack
from datetime import date
import http.client
import json
import os
import secrets
import signal
import time

import francis_discretion as timing
import francis_skill_model as skills
import francis_tuning as tuning
from francis_skill_record import _decode, _proof, _save, read, won

nightly, practice, calls = timing.nightly, timing.practice, timing.calls
_ERRORS = (*timing._ERRORS, http.client.HTTPException, IndexError, AttributeError)


def configure(enabled):
    fd = practice.state.lock("practice.lock")
    try:
        if enabled and (not nightly._always(nightly.read()) or not nightly._permitted()):
            return False
        data = read()
        if data and data["enabled"] == enabled:
            return True
        data = data or dict(first=date.today().isoformat(), history=[], active={}, pending=None)
        data.update(id=secrets.token_hex(16), enabled=enabled, retry=0)
        _save(data)
        return True
    finally:
        os.close(fd)


def _gaps(book, source, data):
    """Use the method actually kept. Limit each subject to its last four tests."""
    recent = {}
    sessions = book["history"] + ([book["daytime"]] if "daytime" in book else []) + book.get("cycles", [])
    for run in reversed(sessions):
        if run["day"] != source or not nightly.complete(run):
            continue
        counts = recent.setdefault(run["topic"], [])
        if len(counts) < 4:
            field = "transfer" if nightly._gain(run, "bolt") else "check"
            counts.append(run["scores"]["bolt"][field].count("0"))
    last = {row["topic"]: row["day"] for row in data["history"]}
    # Give other unresolved skills a turn after an attempt. Ongoing drills
    # test the unassisted model and can't prove the new check has failed.
    previous = data["history"][-1]["topic"] if data["history"] else ""
    ranked = [(topic, sum(counts), 12 * len(counts)) for topic, counts in recent.items() if sum(counts)]
    return sorted(
        ranked, key=lambda item: (item[0] == previous, -item[1], -item[1] / item[2], last.get(item[0], ""), item[0])
    )


def _select(book, data, today, source):
    # A request for a different lesson is honored by ordinary practice.
    # It isn't by itself evidence that a skill needs new weights.
    observed = {k: v for k, v in book.items() if k != "choice"}
    topic, reason, count, limited = nightly._choose(observed, source, observed_only=True)
    total = 0
    if limited or reason not in nightly._WEIGHT:
        gaps = _gaps(book, source, data)
        if not gaps:
            return None
        topic, count, total = gaps[0]
        reason = "practice"
    return dict(day=today, source=source, topic=topic, reason=reason, count=count, total=total)


def rollover(book, today, yesterday):
    """Called under the practice lock before yesterday's references expire."""
    data = read()
    if data and data["enabled"] and nightly._always(book) and data["first"] < today:
        data["pending"] = _select(book, data, today, yesterday)
        _save(data)


def _plan(book, data, today):
    if not data or not data["enabled"] or not nightly._always(book) or data["first"] > today:
        return None
    if data["history"] and data["history"][-1]["day"] >= today:
        return None
    if data["first"] == today:
        return _select(book, data, today, today)
    if data["pending"] and data["pending"]["day"] == today and book["history"] and book["history"][-1]["day"] == today:
        return data["pending"]
    return None


def calculate(w, job, token):
    data = read()
    plan = _plan(nightly.read(), data, date.today().isoformat())
    if not plan or job != "train" or token != data["id"] or not timing._ready(w, w._chat_stamp(), job):
        return os.EX_TEMPFAIL
    signal.signal(signal.SIGTERM, lambda *_: timing.exit_child())
    topic = plan["topic"]
    prior = _decode(data["active"][topic]) if topic in data["active"] else None
    deadline = time.monotonic() + 95
    try:
        with calls.running("lesson.weights." + topic):
            replay = tuning.replay(topic, plan["day"])
            if replay:
                plan = dict(plan, replay=replay)
            vector = skills.train(plan["day"], topic, prior, deadline, replay=replay)
            scores = skills.evaluate(plan["day"], topic, prior, vector, deadline)
        receipt = dict(proof=dict(plan, scores=scores), vector=base64.b64encode(vector).decode() if won(scores) else "")
        print(json.dumps(receipt, separators=(",", ":")), flush=True)
        return 0
    finally:
        calls.activity.finish("model")


def _commit(w, data, plan, stamp, result):
    fd = practice.state.lock("practice.lock", create=False)
    try:
        if (
            read() != data
            or _plan(nightly.read(), data, date.today().isoformat()) != plan
            or not timing._ready(w, stamp, "train", running=True)
        ):
            return False
        if type(result) is not dict or result.keys() != {"proof", "vector"}:
            return False
        row = result["proof"]
        _proof(row)
        topic = plan["topic"]
        if "replay" in row:
            if not tuning.allows_replay(topic, row["replay"]):
                return False
            plan = dict(plan, replay=row["replay"])
        if (
            row != dict(plan, scores=row["scores"])
            or len(row["scores"]) != 2 + int(topic in data["active"])
            or (not won(row["scores"]) and result["vector"] != "")
        ):
            return False
        row["morning"] = any(r["day"] == row["day"] and not r["posted"] for r in nightly.read()["history"])
        if won(row["scores"]):
            _decode(result)
            data["active"][topic] = result
        data.update(history=data["history"][-30:] + [row], retry=0, pending=None)
        _save(data)
        return True
    finally:
        os.close(fd)


def check(w):
    data = read()
    if not data or not data["enabled"] or time.time() < data["retry"]:
        return False
    today = date.today().isoformat()
    if data["history"] and data["history"][-1]["day"] >= today:
        return False
    stamp = w._chat_stamp()
    fd = practice.state.lock("practice.lock", create=False)
    try:
        plan = _plan(nightly.read(), data, today)
        if not plan or data != read() or not timing._ready(w, stamp, "train"):
            return False
        # A warm Reply can be quiet and still own the model. Wait for the
        # next tick instead of spending the retry window on a denied lease.
        with ExitStack() as lease:
            try:
                skills.pm._reserve(lease)
            except skills.pm.PrivateUnavailable:
                return False
        data.update(retry=int(time.time()) + 900, id=secrets.token_hex(16))
        _save(data)
    finally:
        os.close(fd)
    result = timing._supervise(w, "train", data, stamp, action="--weight-step", reader=read)
    if result is not None:
        _commit(w, data, plan, stamp, result)
    return True


def _enabled(data):
    return bool(data and data["enabled"] and nightly._always(nightly.read()) and nightly._permitted())


def layers():
    """Load verified adapters at scale zero on an ordinary private Bolt launch."""
    try:
        data = read()
        if not _enabled(data) or not data["active"]:
            return ()
        skills.model.frozen()
        return tuple(skills.model.adapter(_decode(data["active"][t])) for t in sorted(data["active"]))
    except _ERRORS:
        return ()


def apply(engine, body, history):
    """No additional model, free-form output, history export or recording of the request."""
    try:
        if (
            not isinstance(engine, skills.pm.PrivateModel)
            or engine.key != "bolt"
            or not engine._stack
            or len(body) > 768
            or "<|" in body
            or engine._remaining() < 4
        ):
            return None
        topic = nightly.signals.relevant(body, history)
        if not topic:
            return None
        data = read()
        if not _enabled(data) or topic not in data["active"]:
            return None
        index = sorted(data["active"]).index(topic)
        expected = skills.model.adapter(_decode(data["active"][topic]))
        layer = engine._address.parent / f"skill-{index}.gguf"
        # An older warm worker might still have a different generation loaded.
        if layer.is_symlink() or layer.stat().st_size != len(expected) or layer.read_bytes() != expected:
            return None
        with calls.running("lesson.weights." + topic), calls.running("local.weight_apply"):
            first = skills.choose(engine, skills.cases.prompt(topic, body), index, timeout=1.5)
        if read() != data or not nightly._permitted() or not nightly._always(nightly.read()):
            return None
        return topic, skills.cases.SKILLS[topic].checks[0 if first else 1]
    except _ERRORS:
        return None


def _why(plan):
    if plan["reason"] == "practice":
        return f"I missed {plan['count']} of {plan['total']} details in my recent Bolt practice on {plan['source']}."
    return nightly._reason(plan["topic"], plan["reason"])


def describe(row):
    before, after = (s.count("1") for s in row["scores"][-2:])
    decision = "I kept the new weights." if won(row["scores"]) else "I kept my previous approach."
    first, second = skills.cases.SKILLS[row["topic"]].distinction
    return (
        _why(row)
        + f" I trained a small Bolt adapter for {nightly._TOPICS[row['topic']]} on 48 synthetic requests. "
        + (f"I revisited study examples from {row['replay']}. " if "replay" in row else "")
        + f"I practiced deciding whether to {first} or {second}. "
        + f"On 24 separate examples I chose the intended check {before} times before training and {after} afterward. "
        + decision
    )


def report(day):
    try:
        data = read()
        if data:
            for row in reversed(data["history"]):
                if row["day"] == day and row["source"] < day and row.get("morning"):
                    return describe(row)
    except _ERRORS:
        pass
    return ""


def summary():
    try:
        data = read()
        if not data or not data["enabled"]:
            return "My daily skill training is off. I’m not using those weights."
        if not _enabled(data):
            return "I’ve paused daily skill training and use of the learned checks."
        book = nightly.read()
        today = date.today().isoformat()
        keys = calls.read()
        for topic, title in nightly._TOPICS.items():
            if "lesson.weights." + topic in keys:
                for key, action in (
                    ("load", "preparing Bolt"),
                    ("examples", "studying synthetic examples"),
                    ("fit", "adjusting weights"),
                    ("test", "comparing weights on held-out examples"),
                    ("apply", "using a learned check"),
                    ("replay", "reviewing earlier examples"),
                    ("store", "saving a training record"),
                ):
                    if "local.weight_" + key in keys:
                        return f"I’m {action} for {title}."
        result = ""
        if data["history"]:
            row = data["history"][-1]
            result = row["day"] + " · " + describe(row) + " "
        if data["active"]:
            result += "I can use the checks I kept before relevant Auto replies with local Bolt. "
        if plan := _plan(book, data, today):
            when = "I’ll retry when Reply is quiet" if data["retry"] else "I’ll work on this when Reply is quiet"
            return result + f"I chose {nightly._TOPICS[plan['topic']]}. " + _why(plan) + " " + when + "."
        next_plan = _select(book, data, today, today)
        if next_plan:
            return (
                result
                + f"Based on today so far, I’d work on {nightly._TOPICS[next_plan['topic']]} next. "
                + _why(next_plan)
            )
        return (
            result
            + "I’ll choose my next skill when I have evidence of a difficulty. I train on synthetic examples only."
        )
    except _ERRORS:
        return "I can’t verify my daily training results right now."
