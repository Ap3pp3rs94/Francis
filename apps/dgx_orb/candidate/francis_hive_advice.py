"""Single-use local opinion. Automatic selection never requests a cold start."""

from datetime import date
from pathlib import Path
import pwd
import json
import os
import subprocess
import threading
import time
import uuid

import francis_hive_review as local
from francis_workspace import digest
from francis_bolt import MODEL


# Bind host tools to the login account even when tests isolate preferences via HOME.
ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

PYTHON = ACCOUNT_HOME / ".hermes/tools/python-3.14.9+20261021-linux-arm64/bin/python3"
TIMEOUT = 48
OPTIONS = {
    "status": ("blocked", "queued", "running", "unknown", "done"),
    "owner": ("unconfirmed", "self", "delegate"),
    "timing": ("unknown", "overdue", "within", "later"),
    "prerequisites": ("none", "open", "complete"),
    "follow_ups": ("none", "one", "several"),
}
CHOICES = {
    "blocker": "Check what would clear the block before planning a handoff.",
    "backup": "Confirm who can take responsibility while you are away.",
    "acceptance": "Check that the delegate has accepted the work and has time for it.",
    "timing": "Confirm the deadline and any preparation needed before you leave.",
    "dependency": "Resolve the unfinished prerequisites first.",
    "outcome": "Verify the recorded outcome against the original goal.",
    "impact": "Check which follow-up would be ready once this is complete.",
    "source": "Check the latest evidence before deciding.",
}
ERRORS = {
    "invalid": "This review has changed or expired. Check the handoff again.",
    "offline": "I couldn’t verify a reply from Bolt on this DGX. The two local checks are still available.",
    "cancelled": "Opinion cancelled. I won’t apply the result.",
    "limit": "Bolt is busy. I haven’t retried it.",
    "invalid_answer": "The answer did not match the evidence. No advice was applied.",
    "timeout": "Bolt didn’t finish in time. The two local checks are still available.",
}


def choices(facts):
    if (
        type(facts) is not dict
        or facts.keys() != OPTIONS.keys()
        or any(type(facts[k]) is not str or facts[k] not in options for k, options in OPTIONS.items())
    ):
        raise ValueError("Invalid facts")
    status = facts["status"]
    if status == "done":
        return ["outcome", "source"]
    result = []
    if status == "unknown":
        result.append("source")
    if facts["prerequisites"] == "open":
        result.append("dependency")
    if status == "blocked":
        result.append("blocker")
    if status != "unknown":
        result.append("acceptance" if facts["owner"] == "delegate" else "backup")
    if facts["follow_ups"] != "none":
        result.append("impact")
    result.append("timing")
    if "source" not in result:
        result.append("source")
    return result


def prepare(model, view, receipt):
    if (
        receipt.get("state") not in ("agree", "uncertain")
        or receipt["scope"] != view["scope"]
        or receipt["view_key"] != view["key"]
        or receipt["day"] != date.today().isoformat()
        or not 0 <= time.time() - receipt["seen"] < 60
        or local.STOP.exists()
    ):
        raise ValueError(ERRORS["invalid"])
    current = model.fresh(view)
    selected = current["items"].get(receipt["selection"])
    if (
        not selected
        or current["state"] != "current"
        or receipt.get("authority_claim") is not False
        or type(receipt.get("released")) is not list
    ):
        raise ValueError(ERRORS["invalid"])
    due = selected["due"]
    age = (date.fromisoformat(due) - date.today()).days if due else None
    period = "unknown" if age is None else "overdue" if age < 0 else "later" if age >= 30 else "within"
    release = sorted(
        r["id"]
        for r in current["cases"]
        if r["id"] != selected["id"]
        and r["status"] in ("queued", "running")
        and [d for d in r["depends"] if current["items"].get(d, {}).get("status") != "done"] == [selected["id"]]
    )
    if period != receipt["period"] or release != sorted(receipt["released"]):
        raise ValueError(ERRORS["invalid"])
    deps = selected["depends"]
    pending = any(current["items"][k]["status"] != "done" for k in deps)
    size = len(receipt["released"])
    facts = dict(
        status=selected["status"],
        owner=selected["owner"] or "unconfirmed",
        timing=receipt["period"],
        prerequisites="open" if pending else "complete" if deps else "none",
        follow_ups="none" if not size else "one" if size == 1 else "several",
    )
    choices(facts)
    return facts


class Once:
    def __init__(self, model, view, receipt):
        self.seen = time.monotonic()
        self.facts = prepare(model, view, receipt)
        self.stamp = digest([receipt["trace"], receipt["scope"], receipt["selection"], view["key"], self.facts])
        self._lock = threading.Lock()
        self.used = False

    def validate(self, model, view, receipt, consume=False):
        with self._lock:
            if consume:
                if self.used:
                    raise ValueError
                self.used = True
            facts = prepare(model, view, receipt)
            if (
                facts != self.facts
                or not 0 <= time.monotonic() - self.seen < 60
                or self.stamp != digest([receipt["trace"], receipt["scope"], receipt["selection"], view["key"], facts])
            ):
                raise ValueError
            return facts


def request(facts, stop, validate, *, resident=False):
    # Start with no record. Wait for the local Hermes worker, then recheck
    # scope, cancellation and expiry just before supplying the approved labels.
    import select

    env = dict(HOME=str(ACCOUNT_HOME), PATH="/usr/bin:/bin", LANG="C.UTF-8")
    script = Path(__file__).resolve().with_name("francis_hive_provider.py")
    end = time.monotonic() + (3.0 if resident else TIMEOUT)
    with subprocess.Popen(
        [str(PYTHON), "-IB", str(script), "--resident" if resident else "--opinion"],
        cwd="/",
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        close_fds=True,
    ) as p:
        try:

            def line():
                buf = bytearray()
                while len(buf) < 240:
                    local.check_stop(stop, end)
                    if not select.select([p.stdout], [], [], 0.05)[0]:
                        continue
                    ch = p.stdout.read(1)
                    if not ch:
                        raise OSError
                    if ch == b"\n":
                        return bytes(buf)
                    buf.extend(ch)
                raise OSError

            if line() != b"READY":
                raise OSError
            validate()
            local.check_stop(stop, end)
            p.stdin.write(json.dumps(facts, sort_keys=True).encode() + b"\n")
            p.stdin.close()
            raw = line()
            p.wait(timeout=max(0, min(2, end - time.monotonic())))
            local.check_stop(stop, end)
            if p.returncode != 0:
                raise OSError
            return json.loads(raw)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=1)


def consult(model, view, receipt, ticket, stop, *, resident=False):
    start = time.monotonic()
    try:
        with local.exclusive():
            facts = ticket.validate(model, view, receipt, consume=True)
            if stop.is_set():
                return dict(state="cancelled")
            if not local.capacity():
                return dict(state="capacity")

            def revalidate():
                ticket.validate(model, view, receipt)

            outcome = request(facts, stop, revalidate, resident=True) if resident else request(facts, stop, revalidate)
            if stop.is_set():
                return dict(state="cancelled")
            revalidate()
            if type(outcome) is not dict:
                return dict(state="invalid_answer")
            if outcome.get("state") in ("offline", "limit", "invalid_answer"):
                return dict(state=outcome["state"])
            if (
                outcome.keys() != {"choice", "model"}
                or outcome["model"] != MODEL
                or outcome["choice"] not in choices(facts)
            ):
                return dict(state="invalid_answer")
            selected = outcome["choice"]
            return dict(
                state="suggested",
                opinion=CHOICES[selected],
                choice=selected,
                local_first=CHOICES[choices(facts)[0]],
                agrees=selected == choices(facts)[0],
                model=MODEL,
                parent=receipt["trace"],
                id=uuid.uuid4().hex,
                elapsed_ms=round(1000 * (time.monotonic() - start), 1),
                authority_claim=False,
            )
    except local.ReviewError as exc:
        return dict(state=exc.code)
    except (ValueError, TypeError, KeyError):
        return dict(state="invalid")
    except subprocess.TimeoutExpired:
        return dict(state="timeout")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return dict(state="offline")
