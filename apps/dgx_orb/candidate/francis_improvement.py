"""Look for repeatable problems on this Spark during private practice.

The rolling window contains bounded counters, timings and readings only.
Historical model choices are reverified on demand and never copied into it.
"""

from datetime import datetime
import os
from statistics import median
import time

import francis_capabilities as capabilities
import francis_dgx_review as probes
import francis_life_state as state
import francis_nightly as nightly
import francis_practice as practice
import francis_private_model as pm
import francis_routes as routes

_NAME = "system-review.json"
_LIMITS = dict(probes.LIMITS, practice_ms=150000, unscored=1, comparisons=64, hints=64, replay=64)
_CODES = ("disk", "refresh", "frames", "load", "gpu", "memory", "latency", "practice", "stalled", "preload")
_BUSY_GPU = 90
_WINDOW = 360
_ERRORS = nightly._ERRORS


def _validate(data):
    if type(data) is not dict or set(data) != {"rows", "sent"}:
        raise ValueError
    rows, sent = data["rows"], data["sent"]
    if type(rows) is not list or not 1 <= len(rows) <= _WINDOW or type(sent) is not dict:
        raise ValueError
    previous = 0
    for stamp, row in rows:
        if type(stamp) is not int or not previous < stamp <= 2**32 or type(row) is not dict or not row:
            raise ValueError
        previous = stamp
        if any(key not in _LIMITS or type(v) is not int or not 0 <= v <= _LIMITS[key] for key, v in row.items()):
            raise ValueError
        if ("reply_ms" in row) != ("reply_age_ms" in row):
            raise ValueError
        if "unscored" in row and ("practice_ms" in row or row["unscored"] != 1):
            raise ValueError
        if (
            row.keys() & {"comparisons", "hints", "replay"}
            and not max(row["hints"], row["replay"]) <= row["comparisons"]
        ):
            raise ValueError
    if any(code not in _CODES or type(at) is not int or not 0 < at <= previous for code, at in sent.items()):
        raise ValueError


def _read():
    return practice._read_private(_NAME, 524288, _validate)


def _save(data):
    _validate(data)
    practice._write_private(_NAME, data)


def _replay():
    """Predict each next engine using only earlier outcomes for similar requests."""
    observed = {}
    trials = baseline = alternative = 0
    records = routes._read()
    if not records:
        return {}
    for row, actual in routes._pairs(routes._verified(records)):
        if actual not in routes._PAIR or row.engine not in routes._PAIR:
            continue
        history = observed.setdefault((row.engine, row.bucket), [])
        if row.hint and len(history) >= 3:
            prediction = max(routes._PAIR, key=history[-3:].count)
            trials += 1
            baseline += row.hint == actual
            alternative += prediction == actual
        history.append(actual)
    return dict(comparisons=trials, hints=baseline, replay=alternative)


def _slower(rows):
    # The activity trail repeats until another chat. A poll is never a new reply.
    times = []
    last = 0
    for when, row in rows:
        if "reply_ms" not in row or row["reply_age_ms"] > 300000:
            continue
        completed = when * 1000 - row["reply_age_ms"]
        if completed > last + 2000:
            times.append(row["reply_ms"])
            last = completed
    if len(times) >= 6 and rows[-1][0] * 1000 - last <= 900000:
        before, after = median(times[-6:-3]), median(times[-3:])
        if after >= max(before + 2000, before * 1.5):
            return before, after
    return None


def _stalled(rows):
    attempts = [r for stamp, r in rows if rows[-1][0] - stamp <= 900 and ("unscored" in r or "practice_ms" in r)]
    return len(attempts) >= 3 and all("unscored" in r for r in attempts[-3:])


def _find(rows):
    """Compare adjacent observations only across short gaps. Prefer actionable pressure."""
    now, r = rows[-1]
    recent = [row for stamp, row in rows[-3:] if now - stamp <= 360]
    if len(recent) == 3:
        if all(
            x.get("disk_total_mib") and "disk_free_mib" in x and 20 * x["disk_free_mib"] < x["disk_total_mib"]
            for x in recent
        ):
            return (
                "disk",
                f"Storage on my installation volume stayed below 5% free across three checks. {r['disk_free_mib'] / 1024:.1f} GiB was available at the last check. I’d compare growth in my caches and saved work before suggesting any cleanup.",
            )
        if all(x.get("renderer_stale") == 1 for x in recent):
            return (
                "refresh",
                "My display failed three consecutive freshness checks. I’d compare the Orb heartbeat with the map snapshot time and verify three fresh updates before calling it fixed.",
            )
        if all("failed_frame_count" in x and "committed_frame_count" in x for x in recent) and all(
            a["failed_frame_count"] < b["failed_frame_count"]
            and a["committed_frame_count"] <= b["committed_frame_count"]
            for a, b in zip(recent, recent[1:])
        ):
            count = r["failed_frame_count"] - recent[0]["failed_frame_count"]
            return (
                "frames",
                f"The map recorded {count} failed frames over two consecutive intervals. I’d compare redraws during practice and while idle, looking for zero new failures in both.",
            )
        if all(x.get("gpu_percent", 0) >= _BUSY_GPU for x in recent):
            return (
                "gpu",
                f"GPU usage was at least {_BUSY_GPU}% before practice on three checks. I’m leaving room for other work and will retry extra rounds when the next reading is below {_BUSY_GPU}%. High usage alone doesn’t tell me which task is responsible.",
            )
        if all(x.get("cpu_count") and x.get("load_1m_x100", 0) > 100 * x["cpu_count"] for x in recent):
            return (
                "load",
                f"The one-minute load exceeded the logical CPU count on three checks. The latest load was {r['load_1m_x100'] / 100:.2f} across {r['cpu_count']} CPUs. I’ll hold extra practice and check whether load falls below that count.",
            )
        if all(x.get("free_mib", 2**63) < pm.MIN_MIB["bolt"] + 16384 for x in recent):
            return (
                "memory",
                f"Available memory stayed below my Bolt practice allowance for three checks. I last measured {r['free_mib'] / 1024:.1f} GiB. I’ll check each model’s headroom before every round and retry Bolt when it fits.",
            )
    if _stalled(rows):
        return (
            "stalled",
            "My last three extra practice attempts ended without a score. I’ll wait for a fresh window before retrying the same round. I’d check model startup and answer format separately if it still fails.",
        )
    if change := _slower(rows):
        before, after = change
        return (
            "latency",
            f"Across six distinct sampled replies, median time rose from {before / 1000:.1f} to {after / 1000:.1f} seconds between groups of three. I’d compare model preparation time with total reply time on the next three similar requests before changing preloading.",
        )
    durations = [row["practice_ms"] for stamp, row in rows if "practice_ms" in row and now - stamp <= 900]
    if len(durations) >= 3 and min(durations[-3:]) >= 90000:
        return (
            "practice",
            "My last three saved practice rounds each took at least 90 seconds against a 110-second budget. I’d time model startup separately and check whether a smaller batch finishes with the same scores.",
        )
    if r.get("comparisons", 0) >= 6 and r["replay"] >= r["hints"] + 2:
        return (
            "preload",
            f"On {r['comparisons']} verified model transitions, using the last three similar outcomes predicted {r['replay']} next models correctly. My actual preload hints matched {r['hints']}. I’d check the next six transitions before changing the rule. This comparison doesn’t measure time saved.",
        )
    return "", ""


def _enabled():
    return (
        nightly._always(nightly.read())
        and nightly._permitted()
        and state.watching()
        and bool(probes.read_live_status(probes._STATUS))
    )


def _title(stamp):
    return "Francis and the DGX · " + datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")


def review(deliver):
    """Return whether to defer optional inference. Never change host configuration."""
    if not _enabled():
        return False
    with capabilities.running("local.system_review"):
        now = int(time.time())
        previous = _read()
        if previous and now - previous["rows"][-1][0] < 10:
            return True
        # Neither the hardware query nor the routing replay should hold the lock
        # that Reply needs when recording a correction or changing permissions.
        current = probes.sample()
        if not current:
            return False
        try:
            current.update(_replay())
        except _ERRORS:
            pass
        fd = state.lock("practice.lock", create=False)
        try:
            if _read() != previous or not _enabled():
                return True
            data = previous or dict(rows=[], sent={})
            rows = data["rows"]
            rows.append([now, current])
            del rows[:-_WINDOW]
            _validate(data)
            code, proposal = _find(rows)
            _save(data)
            if code and now - data["sent"].get(code, 0) >= 86400 and deliver(_title(now) + "\n" + proposal):
                data["sent"][code] = now
                _save(data)
            return (
                current.get("gpu_percent", 0) >= _BUSY_GPU
                or code in ("load", "disk", "frames", "refresh")
                or _stalled(rows)
            )
        finally:
            os.close(fd)


def round_time(seconds):
    """Under practice.lock, annotate just this check. An unscored attempt has no duration."""
    data = _read()
    if data and 0 <= time.time() - data["rows"][-1][0] < 150 and _enabled():
        row = data["rows"][-1][1]
        if "practice_ms" in row or "unscored" in row:
            return
        if seconds is None:
            row["unscored"] = 1
        else:
            row["practice_ms"] = round(1000 * seconds)
        _save(data)


def snapshot():
    try:
        if (data := _read()) and (rows := data["rows"]) and rows[-1][0] <= time.time():
            stamp, r = rows[-1]
            fields = [stamp, len(rows), r.get("free_mib"), r.get("disk_free_mib"), _find(rows)[0]]
            if "gpu_percent" in r:
                fields.extend([r["gpu_percent"], r.get("gpu_temp_c")])
            return fields
    except _ERRORS:
        pass
    return None


def summary():
    try:
        if not nightly._always(nightly.read()) or not nightly._permitted():
            return "Ongoing checks are paused. Use /life learning always with private work and chat context enabled to allow them."
        data = _read()
        if not data or data["rows"][-1][0] > time.time():
            return "I haven’t verified a system check yet."
        rows = data["rows"]
        stamp, r = rows[-1]
        lines = [_title(stamp)]
        if time.time() - stamp > 300:
            lines.append("This is an older reading. I can’t confirm the current state.")
        for key, label in (
            ("free_mib", "Available memory"),
            ("disk_free_mib", "Available storage on my installation volume"),
        ):
            if key in r:
                lines.append(f"{label} · {r[key] / 1024:.1f} GiB")
        if "load_1m_x100" in r and "cpu_count" in r:
            lines.append(f"One-minute load · {r['load_1m_x100'] / 100:.2f} on {r['cpu_count']} logical CPUs")
        if "gpu_percent" in r:
            lines.append(f"GPU usage before practice · {r['gpu_percent']}%")
        if "gpu_temp_c" in r:
            lines.append(f"GPU temperature · {r['gpu_temp_c']} °C")
        if "gpu_mw" in r:
            lines.append(f"GPU power draw · {r['gpu_mw'] / 1000:.2f} W")
        if "cpu_temp_c" in r:
            lines.append(f"CPU temperature · {r['cpu_temp_c']} °C")
        if "refresh_age_ms" in r:
            lines.append(f"The last Orb refresh was {r['refresh_age_ms'] / 1000:.1f} seconds old when I checked.")
        if "practice_ms" in r:
            lines.append(f"My practice round took {r['practice_ms'] / 1000:.1f} seconds.")
        code, proposal = _find(rows)
        if code != "preload" and r.get("comparisons"):
            lines.append(
                f"I replayed {r['comparisons']} verified model transitions. My preload hints matched {r['hints']}, and a rule using the last three similar outcomes matched {r['replay']}."
            )
        lines.append(
            proposal
            or f"I’ve kept {len(rows)} recent checks. I haven’t confirmed a recurring issue in the available readings. I’m comparing reply times, model choices and map updates as new evidence arrives."
        )
        return "\n".join(lines)
    except _ERRORS:
        return "I couldn’t verify the local system readings."
