"""Encrypted, versioned training bundles on the existing removable journal volume.

Only committed synthetic comparisons can enter storage. Reply never consults
the removable volume. The worker can reuse verified study examples, but
never installs a model or an instruction from disk.
"""

from contextlib import contextmanager
import hashlib
import hmac
import json
import os
import re
import secrets
import time

import francis_archive as archive
import francis_capabilities as calls
import francis_practice as practice
import francis_skill_cases as cases
import francis_skill_record as records

_NAME = "tuning-v1.json"
_SIZE = 65536
_LIMIT = 8 * 1024 * 1024
_TOPICS = {*cases.SKILLS, "timing"}
_ERRORS = (*practice.state._ERRORS, RuntimeError, ImportError)


def _valid(data):
    if (
        type(data) is not dict
        or data.keys() != {"enabled", "secret", "timing", "entries", "retry", "cursor"}
        or type(data["enabled"]) is not bool
        or not re.fullmatch("[0-9a-f]{64}", data["secret"])
        or not re.fullmatch("[0-9a-f]{64}", data["timing"])
        or type(data["cursor"]) is not int
        or not 0 <= data["cursor"] < 2**31
        or type(data["retry"]) is not int
        or data["retry"] < 0
        or type(data["entries"]) is not list
        or len(data["entries"]) > 65536
    ):
        raise ValueError
    seen = set()
    for item in data["entries"]:
        if type(item) is not list or len(item) != 3:
            raise ValueError
        day, topic, digest = item
        if (
            not records._day(day)
            or topic not in _TOPICS
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or (day, topic) in seen
        ):
            raise ValueError
        seen.add((day, topic))


def _read():
    return practice._read_private(_NAME, _LIMIT, _valid)


def _save(data):
    _valid(data)
    practice._write_private(_NAME, data)


def configure(enabled):
    import francis_nightly as nightly

    fd = practice.state.lock("practice.lock")
    try:
        current = records.read()
        if enabled and (
            not current or not current["enabled"] or not nightly._always(nightly.read()) or not nightly._permitted()
        ):
            return False
        data = _read() or dict(secret=secrets.token_hex(32), timing=secrets.token_hex(32), entries=[], cursor=0)
        data.update(enabled=enabled, retry=0)
        _save(data)
        return True
    finally:
        os.close(fd)


def allows_replay(topic, day):
    index = _read()
    return bool(index and index["enabled"] and any(e[:2] == [day, topic] for e in index["entries"]))


def forget_timing():
    """The timing token is rotated on disable. Drop the unusable references."""
    index = _read()
    if index:
        index["entries"] = [e for e in index["entries"] if e[1] != "timing"]
        index["timing"] = secrets.token_hex(32)
        _save(index)


def status():
    """Use local receipts only, even when a drive is unresponsive."""
    try:
        data = _read()
        if not data or not data["enabled"]:
            return "My tuning archive is off."
        count = len(data["entries"])
        text = f"I’ve saved and verified {count} encrypted training {'bundle' if count == 1 else 'bundles'} so far. This count comes from my local records."
        if data["retry"]:
            text += " A copy still needs verification. I’ll retry while idle."
        return text
    except _ERRORS:
        return "I can’t verify my tuning archive index."


def _raw(bundle):
    return json.dumps(bundle, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _bundle(row, vector):
    day, topic = row["day"], row["topic"]
    source = row.get("replay", "")
    return dict(
        version=1,
        day=day,
        topic=topic,
        scores=row["scores"],
        vector=vector,
        replay=source,
        study=cases.training(day, topic, source),
        exam=list(cases.examples(day, topic, exam=True)),
    )


def _pending(index, data):
    """No journal entries, conversation identifiers or feedback text in the archive."""
    import francis_discretion as timing

    stored = {(d, t) for d, t, _ in index["entries"]}
    active = data["active"]
    rows = {(row["day"], row["topic"]): row for row in data["history"]}
    for topic, item in active.items():
        rows[(item["proof"]["day"], topic)] = item["proof"]
    for day, topic in sorted(rows):
        if (day, topic) not in stored:
            row = rows[(day, topic)]
            item = active.get(topic)
            vector = item["vector"] if item and item["proof"] == row else ""
            yield _bundle(row, vector)
    timing_data = timing.read()
    test = timing_data and timing_data["test"]
    if test and (test["day"], "timing") not in stored:
        yield dict(
            version=1,
            topic="timing",
            day=test["day"],
            scores=test["scores"],
            vector=test["vector"],
            study=list(timing.model.examples(evaluation=False)),
            exam=list(timing.model.examples(evaluation=True)),
        )


@contextmanager
def _location(index, entry):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    day, topic, digest = entry
    with archive._volume() as (_, folder, mount, volume, key):
        token = bytes.fromhex(index["timing" if topic == "timing" else "secret"])
        label = b"Francis/tuning-v1\0" + volume + b"\0" + token
        aad = b"\0".join([day.encode("ascii"), topic.encode("ascii"), bytes.fromhex(digest)])
        name = hmac.digest(key, b"name\0" + label + b"\0" + aad, "sha256").hex()
        cipher = AESGCM(hmac.digest(key, b"key\0" + label, "sha256"))
        yield folder, mount, volume, name, cipher, aad


def _recover(index, entry):
    with _location(index, entry) as (folder, mount, volume, name, cipher, aad):
        size = archive._NONCE + _SIZE + 16
        blob = archive._file(folder, name, size)
        if len(blob) != size:
            raise ValueError
        payload = cipher.decrypt(blob[: archive._NONCE], blob[archive._NONCE :], aad)
        raw = payload.rstrip(b"\0")
        if hashlib.sha256(raw).hexdigest() != entry[2]:
            raise ValueError
        bundle = json.loads(raw, object_pairs_hook=practice.state.sources._unique)
        if bundle["version"] != 1 or [bundle["day"], bundle["topic"]] != entry[:2]:
            raise ValueError
        if bundle["vector"]:
            records._decode(bundle)
        archive._check_mount(mount, folder, volume)
        return bundle


def recover(day, topic):
    """Read an authenticated snapshot without overwriting or activating anything."""
    index = _read()
    if index and index["enabled"]:
        for entry in index["entries"]:
            if entry[:2] == [day, topic]:
                return _recover(index, entry)
    return None


def _copy(index, bundle):
    raw = _raw(bundle)
    if not 0 < len(raw) <= _SIZE:
        raise ValueError
    entry = [bundle["day"], bundle["topic"], hashlib.sha256(raw).hexdigest()]
    with _location(index, entry) as (folder, mount, volume, name, cipher, aad):
        try:
            os.stat(name, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            nonce = os.urandom(archive._NONCE)
            blob = nonce + cipher.encrypt(nonce, raw.ljust(_SIZE, b"\0"), aad)
            archive._publish(folder, mount, volume, name, blob)
    if _raw(_recover(index, entry)) != raw:
        raise ValueError
    return entry


def _record(snapshot, entry):
    fd = practice.state.lock("practice.lock", create=False)
    try:
        if _read() != snapshot:
            return False
        if entry is None:
            snapshot["retry"] = int(time.time()) + 900
            snapshot["cursor"] = (snapshot["cursor"] + 1) % (2**31)
        else:
            snapshot["entries"].append(entry)
            snapshot["retry"] = 0
            snapshot["cursor"] = 0
        _save(snapshot)
        return entry is not None
    finally:
        os.close(fd)


def sync():
    """One verified snapshot per idle tick. Never hold a journal lock during drive I/O."""
    import francis_nightly as nightly

    try:
        index = _read()
        if not index or not index["enabled"] or time.time() < index["retry"]:
            return False
        data = records.read()
        if not data or not data["enabled"] or not nightly._always(nightly.read()) or not nightly._permitted():
            return False
        pending = list(_pending(index, data))
        if not pending:
            return False
        # A damaged immutable target must not starve later comparisons.
        bundle = pending[index["cursor"] % len(pending)]
        topic = bundle["topic"]
        marker = "lesson.weights." + topic if topic != "timing" else None
        with calls.running(marker), calls.running("local.weight_store"):
            try:
                entry = _copy(index, bundle)
            except Exception:
                # A missing volume, authentication failure or absent crypto
                # backend must never block ordinary practice or replace a file.
                entry = None
        return _record(index, entry)
    except _ERRORS:
        return False


def replay(topic, day):
    """Consult only the most recent authenticated study set for this skill."""
    try:
        index = _read()
        if not index or not index["enabled"] or time.time() < index["retry"]:
            return ""
        entry = max((e for e in index["entries"] if e[0] < day and e[1] == topic), default=None)
        if not entry:
            return ""
        with calls.running("local.weight_replay"):
            previous = _recover(index, entry)
        source = entry[0]
        if _raw(previous["study"]) != _raw(cases.training(source, topic, previous["replay"])) or _read() != index:
            return ""
        # Only original study pairs actually seen on that date are eligible.
        seen = {q for q, _ in previous["study"]}
        fresh = {q for q, _ in cases.training(day, topic)}
        extra = {q for q, _ in cases.training(day, topic, source)} - fresh
        if extra and extra <= seen:
            return source
    except Exception:
        pass
    return ""
