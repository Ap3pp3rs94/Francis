"""Read the visible Orb's geometry and derive bounded movement coordinates."""

from __future__ import annotations

from datetime import UTC, datetime
import json
import os
import stat

_POSITIONS = {
    "top": ("keep", "start"),
    "bottom": ("keep", "end"),
    "left": ("start", "keep"),
    "right": ("end", "keep"),
    "top left": ("start", "start"),
    "top right": ("end", "start"),
    "bottom left": ("start", "end"),
    "bottom right": ("end", "end"),
    "center": ("middle", "middle"),
}
_HALF_ORB = 54
_NUDGES = {"up": (0, -160), "down": (0, 160), "left": (-160, 0), "right": (160, 0)}


class MotionUnavailable(RuntimeError):
    pass


def _read_json(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or not 0 <= info.st_size <= 65536:
            raise ValueError("Invalid Orb status source")
        result = json.loads(stream.read(65537))
    if not isinstance(result, dict):
        raise ValueError("Invalid Orb status")
    return result


def read_live_status(path):
    try:
        status = _read_json(path)
        if status.get("status") != "ready" or status.get("kind") != "francis.linux_orb_adapter.status.v1":
            return None
        timestamp = datetime.fromisoformat(status["updated_at"])
        if not -0.25 <= (datetime.now(UTC) - timestamp).total_seconds() <= 3.0:
            return None
        screen, marker, offset = (status[key] for key in ("screen", "orb_center", "tool_tip_offset"))
        if (
            any(
                type(pair) is not list or len(pair) != 2 or any(type(value) is not int for value in pair)
                for pair in (screen, marker, offset)
            )
            or any(not 200 <= value <= 16384 for value in screen)
            or any(not 0 <= value <= 256 for value in offset)
            or any(not 0 <= value < extent for value, extent in zip(marker, screen))
        ):
            return None
        return status
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def shown_center(status, marker=None):
    # The independent presentation position never fakes a pointer receipt.
    flight = status.get("glide")
    if not marker and isinstance(flight, dict) and flight.get("version") == 1:
        center = flight.get("center")
        if (
            isinstance(center, list)
            and len(center) == 2
            and all(type(n) is int and _HALF_ORB <= n <= size - _HALF_ORB for n, size in zip(center, status["screen"]))
        ):
            return tuple(center)
    return tuple(
        max(_HALF_ORB, min(size - _HALF_ORB, point + delta))
        for size, point, delta in zip(status["screen"], marker or status["orb_center"], status["tool_tip_offset"])
    )


def _viewport(viewport, screen):
    left, top, width, height = viewport
    if min(left, top) < 0 or min(width, height) < _HALF_ORB * 2 or left + width > screen[0] or top + height > screen[1]:
        raise MotionUnavailable("I couldn’t verify the desktop area for that move.")
    return (left, top), (width, height)


def _to_marker(points, status, viewport):
    starts, spans = _viewport(viewport, status["screen"])
    planned = []
    for target, start, span, extent, offset in zip(points, starts, spans, status["screen"], status["tool_tip_offset"]):
        target = max(start + _HALF_ORB, min(start + span - _HALF_ORB, target))
        planned.append(max(0, min(extent - 1, target - offset)))
    return tuple(planned)


def plan_move(direction, status, viewport):
    starts, spans = _viewport(viewport, status["screen"])
    center = shown_center(status)
    if direction.startswith("nudge ") and direction[6:] in _NUDGES:
        return _to_marker(tuple(p + d for p, d in zip(center, _NUDGES[direction[6:]])), status, viewport)
    if direction not in _POSITIONS:
        raise MotionUnavailable("I didn’t recognize that Orb position.")
    points = tuple(
        {"start": start + _HALF_ORB, "end": start + span - _HALF_ORB, "middle": start + span // 2, "keep": previous}[
            where
        ]
        for where, start, span, previous in zip(_POSITIONS[direction], starts, spans, center)
    )
    return _to_marker(points, status, viewport)


def plan_route(direction, status, viewport):
    if direction != "roam":
        return [plan_move(direction, status, viewport)]
    (left, top), (width, height) = _viewport(viewport, status["screen"])
    # A finite sweep across clear areas of the desktop, ending near the middle.
    waypoints = [
        (left + round(width * 2 / 3), top + round(height / 3)),
        (left + round(width / 3), top + round(height * 2 / 3)),
        (left + width // 2, top + height // 2),
    ]
    return [_to_marker(point, status, viewport) for point in waypoints]


def movement_geometry(status_path, config_path):
    status = read_live_status(status_path)
    if not status or status.get("galaxy_open") is not False:
        return None
    if (status_path.parent / "commands" / "STOP").exists():
        return None
    try:
        viewport = _read_json(config_path).get("viewport")
        if not isinstance(viewport, list) or len(viewport) != 4 or any(type(v) is not int for v in viewport):
            return None
        points = {position: plan_move(position, status, viewport) for position in _POSITIONS}
        points.update(
            {f"nudge {direction}": plan_move(f"nudge {direction}", status, viewport) for direction in _NUDGES}
        )
        return {
            "workarea": viewport,
            "current_marker": status["orb_center"],
            "markers": points,
            "roam": plan_route("roam", status, viewport),
        }
    except (MotionUnavailable, OSError, ValueError):
        return None
