"""Local, pull-only coaching. No model calls, free-form instructions, tools or chat content."""

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import francis_methods as methods  # noqa: E402

_TTL = 4 * 3600


def _ticket(value):
    return type(value) is str and bool(re.fullmatch("[0-9a-f]{32}", value))


def validate(book):
    if "coaching" in book and not _ticket(book["coaching"]):
        raise ValueError
    if "proposal" in book:
        proposal = book["proposal"]
        if type(proposal) is not list or len(proposal) != 3 or "coaching" not in book:
            raise ValueError
        ticket, key, expires = proposal
        if not _ticket(ticket) or not methods.valid(key) or type(expires) is not int or not 0 < expires < 2**32:
            raise ValueError


def _ready():
    import francis_practice_worker as worker
    import francis_dgx_review as probes

    return bool(
        worker._enabled()
        and worker._allowed(silent=True)
        and worker._free()
        and probes.read_live_status(probes._STATUS)
    )


def enable(active):
    import francis_nightly as n

    if type(active) is not bool:
        return False
    fd = n.state.lock(n._LOCK, create=False)
    try:
        book = n.read()
        if not book or (active and not n._always(book)):
            return False
        if active:
            book.setdefault("coaching", secrets.token_hex(16))
        else:
            book.pop("coaching", None)
            book.pop("proposal", None)
        n._save(book)
        return True
    finally:
        os.close(fd)


def _opportunities(book, issued):
    """Derive a repeatable request from two finished baselines. Assessment examples stay sealed."""
    import francis_nightly as n

    if "coaching" not in book or not n._always(book):
        return
    seen = set()
    cycles = book.get("cycles", [])
    for current in reversed(cycles):
        topic = current["topic"]
        if topic in seen:
            continue
        seen.add(topic)
        recent = [r for r in reversed(cycles) if r["topic"] == topic][:2]
        if len(recent) != 2 or not all(n.complete(r) and r["day"] <= n.date.today().isoformat() for r in recent):
            continue
        for engine in n.practice.ENGINES:
            prior = n._method(book, engine, topic)
            if any(r["prior"][engine] != prior or engine in r.get("advice", {}) or n._gain(r, engine) for r in recent):
                continue
            counts = []
            excluded = {prior} if methods.valid(prior) else set()
            for r in recent:
                base = r["scores"][engine]["base"]
                pairs = [base[i : i + 2] for i in range(0, 12, 2)]
                counts.append([pairs.count(bits) for bits in ("01", "10", "00")])
                if r.get("adaptive"):
                    excluded.add(methods.compose(topic, base, prior))
            if not any(a and b for a, b in zip(*counts, strict=True)):
                continue
            misses = [sum(pair) for pair in zip(*counts, strict=True)]
            # Re-enabling rotates the salt so old tickets cannot be replayed.
            ingredients = [
                book["coaching"],
                issued // 3600,
                topic,
                engine,
                [r["cycle"] for r in recent],
                counts,
                sorted(excluded),
            ]
            ticket = hashlib.sha256(json.dumps(ingredients).encode("ascii")).hexdigest()[:32]
            yield dict(
                status="request", ticket=ticket, skill=topic, engine=engine, misses=misses, exclude=sorted(excluded)
            )


def _pending(book):
    if "proposal" in book:
        ticket, key, expires = book["proposal"]
        if 0 < expires - time.time() <= _TTL:
            for offer in _opportunities(book, expires - _TTL):
                if offer["ticket"] == ticket and key not in offer["exclude"]:
                    return offer, key
    return None


def _request(book, issued):
    import francis_nightly as n

    if not book or "coaching" not in book or not n._always(book):
        return {"status": "off"}
    if not n._permitted() or not _ready():
        return {"status": "deferred"}
    if _pending(book):
        return {"status": "queued"}
    return max(_opportunities(book, issued), key=lambda offer: sum(offer["misses"]), default={"status": "idle"})


def request():
    import francis_nightly as n

    return _request(n.read(), int(time.time()))


def suggest(ticket, key):
    """An offer never edits an active round, the calendar or a proven method."""
    import francis_nightly as n

    if not _ticket(ticket) or not methods.valid(key):
        return False
    fd = n.state.lock(n._LOCK, create=False)
    try:
        book = n.read()
        issued = int(time.time())
        current = _request(book, issued)
        if current.get("ticket") != ticket or key in current["exclude"]:
            return False
        book["proposal"] = [ticket, key, issued + _TTL]
        n._save(book)
        return True
    finally:
        os.close(fd)


def take(book, topic):
    """Consume once under the scheduler's lock, only on the skill Francis already chose."""
    pending = _pending(book)
    if not pending:
        book.pop("proposal", None)
        return {}
    offer, key = pending
    if offer["skill"] != topic:
        return {}
    del book["proposal"]
    return {offer["engine"]: key}


def status(run):
    import francis_nightly as n

    if not run.get("advice"):
        return ""
    engine, key = next(iter(run["advice"].items()))
    result = "testing"
    if "transfer" in run["scores"][engine]:
        result = "adopted" if n._gain(run, engine) == key else "declined"
    return engine + "." + result


def summary():
    import francis_nightly as n
    import francis_growth as growth

    book = n.read()
    if not book or "coaching" not in book:
        return "Codex coaching is off. I can still practice locally."
    if not n._always(book) or not n._permitted():
        return "Coaching is paused."
    lines = [
        "I can ask Codex for a different approach from grouped practice scores. I decide what to keep by testing it here."
    ]
    if pending := _pending(book):
        offer, key = pending
        lines.append(
            f"I have a suggestion for {growth.TITLES[offer['skill']].lower()} with {offer['engine'].title()}. It will have to pass a fresh check."
        )
        lines.append("Proposed checks · " + methods.instruction(offer["skill"], key))
    for run in reversed(book.get("cycles", [])):
        if tag := status(run):
            lines.append(growth.TITLES[run["topic"]] + " · " + growth.coach_text(tag))
            lines.append("Suggested checks · " + methods.instruction(run["topic"], next(iter(run["advice"].values()))))
            break
    return "\n".join(lines)


def main(args):
    if args == ["--request"]:
        return request()
    if len(args) == 3 and args[0] == "--suggest":
        return {"status": "queued" if suggest(*args[1:]) else "declined"}
    if args in (["--enable"], ["--disable"]):
        return {"status": "updated" if enable(args[0] == "--enable") else "unavailable"}
    raise ValueError


if __name__ == "__main__":
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit(2)
    os.umask(0o077)
    os.chdir("/")
    try:
        print(json.dumps(main(sys.argv[1:]), separators=(",", ":")))
    except Exception:
        print('{"status":"unavailable"}')
        raise SystemExit(1) from None
