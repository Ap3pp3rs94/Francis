"""Read-only metrics for this Spark. The sole external probe is a bounded NVIDIA status query."""

from itertools import islice
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import time

import francis_activity as activity
from orb_bubble_motion import read_live_status

_PROC = Path("/proc")
_SYS = Path("/sys/class")
_INSTALL = Path(__file__).resolve().parent
_STATUS = Path.home() / ".hermes/profiles/francis/artifacts/orb-artcraft/runtime/overlay-galaxy-status.json"
_MIB = 1 << 20
_LIMIT = 2**63 - 1
_ERRORS = (OSError, TypeError, KeyError, ValueError, IndexError, OverflowError, RecursionError, RuntimeError)
LIMITS = {
    "free_mib": _LIMIT,
    "total_mib": _LIMIT,
    "disk_free_mib": _LIMIT,
    "disk_total_mib": _LIMIT,
    "cpu_count": 65536,
    "load_1m_x100": _LIMIT,
    "cpu_temp_c": 150,
    "gpu_temp_c": 150,
    "gpu_percent": 100,
    "gpu_mw": 2_000_000,
    "failed_frame_count": _LIMIT,
    "committed_frame_count": _LIMIT,
    "refresh_count": _LIMIT,
    "refresh_age_ms": _LIMIT,
    "renderer_stale": 1,
    "reply_ms": 150000,
    "reply_age_ms": 86400000,
}


def _text(path, limit=128):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError
        return raw.decode("ascii").strip()


def _memory():
    # Match local model admission. MemAvailable includes reclaimable memory.
    fields = {}
    for line in _text(_PROC / "meminfo", 16384).splitlines():
        if match := re.fullmatch(r"(MemAvailable|MemTotal):\s+([0-9]{1,18})\s+kB", line):
            if match[1] in fields:
                return
            fields[match[1]] = int(match[2])
    if (total := fields.get("MemTotal", 0)) >= 1024:
        yield "total_mib", total // 1024
        if "MemAvailable" in fields and fields["MemAvailable"] <= total:
            yield "free_mib", fields["MemAvailable"] // 1024


def _disk():
    fs = os.statvfs(_INSTALL)
    # Blocks reserved for other users cannot be used by the assistant.
    if fs.f_frsize > 0 and fs.f_blocks * fs.f_frsize >= _MIB:
        yield "disk_total_mib", fs.f_blocks * fs.f_frsize // _MIB
        if 0 <= fs.f_bavail <= fs.f_blocks:
            yield "disk_free_mib", fs.f_bavail * fs.f_frsize // _MIB


def _load():
    if count := os.cpu_count():
        yield "cpu_count", count
    # A Linux load average counts runnable and uninterruptible tasks. It is not CPU utilization.
    if match := re.match(r"([0-9]{1,12})[.]([0-9]{2}) ", _text(_PROC / "loadavg")):
        yield "load_1m_x100", int(match[1]) * 100 + int(match[2])


def _entries(parent, pattern):
    try:
        with os.scandir(parent) as listing:
            for entry in islice(listing, 96):
                if re.fullmatch(pattern, entry.name):
                    yield parent / entry.name
    except OSError:
        return


def _sensors():
    for zone in _entries(_SYS / "thermal", r"thermal_zone[0-9]+"):
        yield zone / "type", zone / "temp"
    for chip in _entries(_SYS / "hwmon", r"hwmon[0-9]+"):
        for label in _entries(chip, r"temp[0-9]+_label"):
            yield label, label.with_name(label.name.removesuffix("_label") + "_input")


def _temperatures():
    # Only explicitly identified processor sensors. Skip generic SoC, board, VRAM and unlabeled channels.
    peaks = {}
    for label, source in _sensors():
        try:
            match = re.fullmatch(r"(cpu|gpu)(?:[-_ ](?:thermal|therm|package|core))?", _text(label).lower())
            if not match:
                continue
            raw = _text(source)
            if re.fullmatch("[0-9]{4,6}", raw) and 1000 <= (value := int(raw)) <= 150000:
                key = match[1] + "_temp_c"
                peaks[key] = max(peaks.get(key, 0), value // 1000)
        except _ERRORS:
            continue
    yield from peaks.items()


def _gpu():
    """Query one GPU without a shell or personal environment. Skip ambiguous and unsupported readings."""
    try:
        result = subprocess.run(
            [
                "/usr/bin/nvidia-smi",
                "--query-gpu=utilization.gpu,temperature.gpu,power.draw",
                "--format=csv,noheader,nounits",
            ],
            cwd="/",
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=1.5,
        )
    except (OSError, subprocess.SubprocessError):
        return
    if len(result.stdout) > 128:
        return
    lines = result.stdout.decode("ascii").splitlines()
    if len(lines) != 1:
        return
    usage, temp, power = (part.strip() for part in lines[0].split(","))
    if re.fullmatch("[0-9]{1,3}", usage):
        yield "gpu_percent", int(usage)
    if re.fullmatch("[0-9]{1,3}", temp) and int(temp) > 0:
        yield "gpu_temp_c", int(temp)
    if match := re.fullmatch(r"([0-9]{1,4})(?:\.([0-9]{1,3}))?", power):
        yield "gpu_mw", int(match[1]) * 1000 + int((match[2] or "").ljust(3, "0"))


def _renderer():
    data = read_live_status(_STATUS)
    if not data:
        return
    for key, name in (
        ("map_failed_frame_count", "failed_frame_count"),
        ("map_committed_frame_count", "committed_frame_count"),
        ("activity_refresh_count", "refresh_count"),
    ):
        yield name, data.get(key)
    stamp = data.get("activity_last_refresh_mono")
    if data.get("snapshot_error") is True or data.get("renderer_reload_error"):
        yield "renderer_stale", 1
    if type(stamp) in (float, int) and 0 < stamp <= (now := time.monotonic()):
        age = now - stamp
        yield "refresh_age_ms", round(age * 1000)
        if data.get("snapshot_error") is False and not data.get("renderer_reload_error"):
            yield "renderer_stale", int(age > 6)


def _reply():
    # The current verified trail can repeat across polls. Count one result per distinct completion.
    rows = activity.trail()
    if not rows or rows[0]["phase"] != "reading" or rows[-1]["phase"] != "complete":
        return
    if not any(r["phase"] == "answering" and r["engine"] in ("bolt", "flash", "qwen") for r in rows):
        return
    start, age = rows[0]["age"], rows[-1]["age"]
    if (
        all(type(n) in (int, float) and math.isfinite(n) for n in (start, age))
        and 0 <= age <= 86400
        and 0 <= start - age <= 150
    ):
        yield "reply_ms", round((start - age) * 1000)
        yield "reply_age_ms", round(age * 1000)


def sample():
    """Return nonnegative, bounded integers only. Missing readings stay absent."""
    result = {}
    for probe in (_memory, _disk, _load, _temperatures, _gpu, _renderer, _reply):
        try:
            for key, value in probe():
                if key in LIMITS and type(value) is int and 0 <= value <= LIMITS[key]:
                    result[key] = value
        except _ERRORS:
            continue
    return result
