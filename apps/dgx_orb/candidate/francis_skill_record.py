"""Validated private skill receipts shared by Reply and the map."""

import base64
from datetime import date
import hashlib
import json
import math
import re
import struct

import francis_practice as practice
import francis_skill_cases as cases

_NAME = "skills-v1.json"
_REASONS = {"feedback", "retry", "uncertain", "mismatch", "forecast", "practice"}


def checksum(data):
    raw = json.dumps({k: v for k, v in data.items() if k != "checksum"}, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _day(day):
    return date.fromisoformat(day).isoformat() == day


def won(scores):
    *controls, candidate = scores
    return candidate.count("1") >= 21 and all(
        candidate != old and practice._preserves(old, candidate) for old in controls
    )


def _plan_fields(row):
    if (
        type(row) is not dict
        or row.keys() != {"day", "source", "topic", "reason", "count", "total"}
        or not _day(row["day"])
        or not _day(row["source"])
        or (date.fromisoformat(row["day"]) - date.fromisoformat(row["source"])).days not in (0, 1)
        or row["topic"] not in cases.SKILLS
        or row["reason"] not in _REASONS
        or type(row["count"]) is not int
        or type(row["total"]) is not int
        or not 1 <= row["count"] <= 400
    ):
        raise ValueError
    if row["reason"] == "practice":
        if row["total"] not in (12, 24, 36, 48) or not 1 <= row["count"] <= row["total"]:
            raise ValueError
    elif row["total"] != 0 or (row["reason"] == "mismatch" and row["topic"] not in ("numbers", "constraints")):
        raise ValueError


def _proof(row):
    if (
        type(row) is not dict
        or type(row.get("morning", False)) is not bool
        or type(row.get("scores")) is not list
        or len(row["scores"]) not in (2, 3)
        or any(not re.fullmatch("[01]{24}", bits) for bits in row["scores"])
    ):
        raise ValueError
    _plan_fields({key: value for key, value in row.items() if key not in ("scores", "morning", "replay")})
    if "replay" in row and (not _day(row["replay"]) or row["replay"] >= row["day"]):
        raise ValueError


def _decode(item):
    vector = base64.b64decode(item["vector"], validate=True)
    if len(vector) != 16384:
        raise ValueError
    values = struct.unpack("<4096f", vector)
    if not 0 < math.sumprod(values, values) < 100:
        raise ValueError
    return vector


def _valid(data):
    if (
        type(data) is not dict
        or data.keys() != {"enabled", "id", "first", "retry", "history", "active", "pending", "checksum"}
        or type(data["enabled"]) is not bool
        or not re.fullmatch("[0-9a-f]{32}", data["id"])
        or not _day(data["first"])
        or type(data["retry"]) is not int
        or data["retry"] < 0
        or type(data["history"]) is not list
        or len(data["history"]) > 31
        or type(data["active"]) is not dict
        or not data["active"].keys() <= cases.SKILLS.keys()
        or data["checksum"] != checksum(data)
    ):
        raise ValueError
    if data["active"] and not data["history"]:
        raise ValueError
    if data["pending"] is not None:
        _plan_fields(data["pending"])
    last = ""
    for row in data["history"]:
        _proof(row)
        if row["day"] <= last or row["day"] < data["first"]:
            raise ValueError
        last = row["day"]
        if won(row["scores"]) and data["active"][row["topic"]]["proof"]["day"] < last:
            raise ValueError
    for topic, item in data["active"].items():
        if type(item) is not dict or item.keys() != {"proof", "vector"}:
            raise ValueError
        row = item["proof"]
        _proof(row)
        if (
            row["topic"] != topic
            or not won(row["scores"])
            or not data["first"] <= row["day"] <= last
            or (row["day"] >= data["history"][0]["day"] and row not in data["history"])
        ):
            raise ValueError
        _decode(item)


def read():
    return practice._read_private(_NAME, 196608, _valid)


def _save(data):
    data["checksum"] = checksum(data)
    _valid(data)
    practice._write_private(_NAME, data)
