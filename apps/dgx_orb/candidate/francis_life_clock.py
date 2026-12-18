"""Continuous 7× review time. Journal timestamps always use real local time."""

import time

_RATE = 7
_DAY = 24 * 60
_INTERVAL = 6 * 60


def _minutes(start, now):
    elapsed = max(0, now - start)
    minute = int(elapsed * _RATE / 60)
    # Float arithmetic can round to either side of a fractional boundary.
    # Compare the original timestamp to boundaries anchored to the origin.
    if minute and now < start + minute * 60 / _RATE:
        return minute - 1
    if now >= start + (minute + 1) * 60 / _RATE:
        minute += 1
    return minute


def slot(start, now):
    """Zero-based opportunity index, anchored to the origin to avoid drift."""
    return _minutes(start, now) // _INTERVAL


def _clock(minutes):
    hour, minute = divmod(minutes, 60)
    return f"{hour % 12 or 12}:{minute:02d} {'am' if hour < 12 else 'pm'}"


def _local(epoch_seconds, *, dated=False):
    local = time.localtime(epoch_seconds)
    day = f"{time.strftime('%b', local)} {local.tm_mday}" if dated else time.strftime("%a", local)
    return f"{day} · {_clock(local.tm_hour * 60 + local.tm_min)} {time.strftime('%Z', local)}"


def stamp(epoch_seconds):
    """Date and wall time of a real journal entry, including the local zone."""
    return _local(epoch_seconds, dated=True)


def describe(start, now, paused_at=0):
    """Pause only the review clock. The caller shifts the origin on resume."""
    minutes = _minutes(start, paused_at or now)
    day, within = divmod(minutes, _DAY)
    next_minute = (minutes // _INTERVAL + 1) * _INTERVAL
    return dict(
        local_time=_local(now),
        sim_day=day + 1,
        sim_time=_clock(within),
        next_local="" if paused_at else _local(start + next_minute * 60 / _RATE),
    )
