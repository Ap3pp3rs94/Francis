"""One opt-in correction lesson. Only exact-match bits and fixed method names survive."""

from datetime import date
import json
import os
from pathlib import Path
import re
import tempfile

import francis_life_state as state

_NAME = "correction-practice.json"
ENGINES = ("qwen", "bolt")
TACTICS = {
    "scope": (
        "Apply each user correction only to the subject and field they changed. Keep all other confirmed details "
        "with their original subjects. Disregard obsolete assistant summaries."
    ),
    "source": (
        "For each requested detail, work backwards through the user's statements about that subject. "
        "Use the latest confirmed value, resolving references to earlier choices. Exclude tentative suggestions."
    ),
}
STEPS = ("base", *TACTICS, "check", "transfer")


def _validate(data):
    if (
        type(data) is not dict
        or set(data) != {"day", "scores", "posted"}
        or type(data["posted"]) is not bool
        or date.fromisoformat(data["day"]).isoformat() != data["day"]
        or type(data["scores"]) is not dict
        or set(data["scores"]) != set(ENGINES)
    ):
        raise ValueError("Invalid correction lesson.")
    for rows in data["scores"].values():
        if (
            type(rows) is not dict
            or set(rows) != set(STEPS[: len(rows)])
            or any(type(bits) is not str or not re.fullmatch("[01]{12}", bits) for bits in rows.values())
        ):
            raise ValueError("Invalid correction scores.")


def read():
    return _read_private(_NAME, 4096, _validate)


def _read_private(name, limit, validate):
    try:
        state._root()
        fd = os.open(state.ROOT / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        state._check(os.fstat(fd))
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError
    data = json.loads(raw, object_pairs_hook=state.sources._unique)
    validate(data)
    return data


def _save(data):
    _validate(data)
    _write_private(_NAME, data)


def _write_private(name, data):
    state._root()
    with tempfile.NamedTemporaryFile(dir=state.ROOT, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(json.dumps(data, separators=(",", ":")).encode())
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(tmp, state.ROOT / name)
        finally:
            tmp.unlink(missing_ok=True)


def enroll(day):
    fd = state.lock("practice.lock")
    try:
        if read() is not None:
            raise ValueError("Already enrolled. Clear the earlier lesson first.")
        _save(dict(day=day.isoformat(), scores={engine: {} for engine in ENGINES}, posted=False))
    finally:
        os.close(fd)


def forget():
    try:
        fd = state.lock("practice.lock", create=False)
    except FileNotFoundError:
        return False
    try:
        (state.ROOT / _NAME).unlink()
        return True
    except FileNotFoundError:
        return False
    finally:
        os.close(fd)


def _preserves(before, after):
    return all(a <= b for a, b in zip(before, after, strict=True))


def winner(scores, prior=""):
    """Freeze the choice using only the first six conversations. Ties favor scope."""
    candidates = (key for key in TACTICS if key != prior)
    return max(candidates, key=lambda key: (_preserves(scores["base"], scores[key]), scores[key].count("1")))


def adopted(scores, prior=""):
    if "transfer" in scores:
        key = winner(scores, prior)
        if (
            _preserves(scores["base"], scores[key])
            and _preserves(scores["check"], scores["transfer"])
            and scores["transfer"] != scores["check"]
        ):
            return key
    return ""


def guidance(engine):
    try:
        data = read()
        key = adopted(data["scores"].get(engine, {})) if data else ""
        if key:
            journal = state.read()
            if journal and journal["work_enabled"] and not journal["paused_at"]:
                return "\n" + TACTICS[key]
    except state._ERRORS:
        pass
    return ""


def report(data):
    from francis_practice_cases import CASES

    lines = [
        f"Correction practice · {data['day']}\nThe test checks which details survive a model switch in fictional conversations."
    ]
    # Describe a missed check from the fixed exercises without quoting a model or a real conversation.
    baselines = [scores.get("base", "") for scores in data["scores"].values()]
    for field, pair in enumerate(zip(*baselines)):
        if pair == ("0", "0"):
            example = CASES[field // 2].example
            detail = "the unchanged detail" if field % 2 else "the correction"
            lines.append(f"I missed {detail} with both models in the first round. {example}")
            break
    for engine, scores in data["scores"].items():
        label = engine.title()
        if "transfer" not in scores:
            if not scores:
                lines.append(f"{label} · No completed exercises. No change.")
                continue
            baseline = scores["base"].count("1")
            lines.append(
                f"{label} · I got {baseline}/12 details right in the first round. "
                f"I’ve completed {len(scores)} of {len(STEPS)} rounds. I haven’t finished the fresh test. No change."
            )
            continue
        before, after = scores["check"], scores["transfer"]
        key = adopted(scores)
        retained = after if key else before
        result = {
            "scope": "In Auto I’ll limit each correction to the detail you changed.",
            "source": "In Auto I’ll trace each detail to your latest confirmed choice.",
            "": "I kept the existing approach.",
        }[key]
        lines.append(
            f"{label} · On six fresh examples the original approach got {before.count('1')}/12 details right, "
            f"the alternative {after.count('1')}/12. {result} "
            f"The approach I kept got {retained[::2].count('1')}/6 changes and {retained[1::2].count('1')}/6 unchanged details right."
        )
    return "\n".join(lines)


def summary():
    try:
        data = read()
        return report(data) if data else ""
    except state._ERRORS:
        return "I can’t verify the correction practice record."
