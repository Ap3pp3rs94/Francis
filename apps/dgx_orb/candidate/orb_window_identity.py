"""Bind a selected AT-SPI window across title changes, with explicit scope.

The frozen identity contains the selected PID, Linux process start time, the
AT-SPI object path, and the explicit display and bus socket identity. Checks
are sequential rather than an atomic cross-process capability; a dispatch
backend must independently recheck the same object path immediately before
acting. Do not infer an identity from a title or PID after selection.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import stat
import re
import subprocess
import sys

import orb_selected_app_observer as observer


class WindowIdentityError(RuntimeError):
    pass


@dataclass(frozen=True)
class WindowIdentity:
    pid: int
    start_time: str
    object_path: str
    display: str
    bus: str
    bus_device: int
    bus_inode: int


def _process_start(pid):
    process = Path("/proc") / str(pid)
    if process.stat().st_uid != os.getuid():
        raise WindowIdentityError("Selected process owner changed")
    fields = (process / "stat").read_text().rsplit(")", 1)[1].split()
    if len(fields) < 20 or not fields[19].isdigit():
        raise WindowIdentityError("Selected process identity unavailable")
    return fields[19]


def _bus_identity(bus):
    match = observer._BUS.fullmatch(bus)
    if match is None:
        raise WindowIdentityError("Explicit D-Bus identity required")
    info = Path(match.group(1)).stat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise WindowIdentityError("Selected D-Bus session changed")
    return (info.st_dev, info.st_ino)


def _call(req, timeout):
    if type(timeout) not in (float, int) or not 0.2 <= timeout <= 8:
        raise ValueError("A bounded identity timeout is required")
    env = dict(os.environ, DISPLAY=req["display"], DBUS_SESSION_BUS_ADDRESS=req["bus"], GDK_BACKEND="x11")
    for key in ("AT_SPI_BUS_ADDRESS", "WAYLAND_DISPLAY", "XAUTHORITY"):
        env.pop(key, None)
    from orb_desktop_env import apply_desktop_env

    apply_desktop_env(env, display=req["display"], bus=req["bus"])
    try:
        child = observer._run_child(__file__, req, env, timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WindowIdentityError("Selected window identity unavailable") from exc
    if child.returncode or len(child.stdout) > 4096:
        raise WindowIdentityError("Selected window identity refused")
    try:
        out = json.loads(child.stdout)
    except ValueError as exc:
        raise WindowIdentityError("Selected window identity invalid") from exc
    if type(out) is not dict or type(out.get("title")) is not str or not 1 <= len(out["title"]) <= 160:
        raise WindowIdentityError("Selected window title unavailable")
    return out


_NATIVE = re.compile(r"/org/a11y/atspi/accessible(?:/[a-zA-Z_0-9]+)+")
_GTK4 = re.compile(r"/org/gnome/(?:Calculator|TextEditor)/a11y/[0-9a-f]{8}(?:_[0-9a-f]{4}){3}_[0-9a-f]{12}")


def valid_path(path, *, observation=False):
    # The GTK4 format is confirmed for two packaged applications. It must
    # never confer eligibility for a desktop action or an editable target.
    return (
        type(path) is str
        and len(path) <= 512
        and bool(_NATIVE.fullmatch(path) or observation is True and _GTK4.fullmatch(path))
    )


def bind_selected_window(*, pid, title, display, bus, timeout=4.0, observation=False):
    """Capture identity for exactly one currently selected visible window."""
    observer._validate(pid, title, display, bus)
    try:
        before = _process_start(pid)
        bus_before = _bus_identity(bus)
        result = _call({"pid": pid, "title": title, "display": display, "bus": bus, "object_path": None}, timeout)
        if _process_start(pid) != before or _bus_identity(bus) != bus_before:
            raise WindowIdentityError("Process or bus changed during selection")
        path = result.get("object_path")
        if result["title"] != title or not valid_path(path, observation=observation):
            raise WindowIdentityError("Selected window identity invalid")
        return WindowIdentity(pid, before, path, display, bus, *bus_before)
    except (OSError, ValueError, IndexError) as exc:
        raise WindowIdentityError("Selected window process unavailable") from exc


def current_window_title(identity, *, timeout=4.0):
    """Read a changed title only while the originally bound identity matches."""
    if not isinstance(identity, WindowIdentity):
        raise ValueError("A frozen selected-window identity is required")
    try:
        if _process_start(identity.pid) != identity.start_time or _bus_identity(identity.bus) != (
            identity.bus_device,
            identity.bus_inode,
        ):
            raise WindowIdentityError("Selected process or bus changed")
        req = {
            "pid": identity.pid,
            "title": None,
            "display": identity.display,
            "bus": identity.bus,
            "object_path": identity.object_path,
        }
        result = _call(req, timeout)
        if (
            result.get("object_path") != identity.object_path
            or _process_start(identity.pid) != identity.start_time
            or _bus_identity(identity.bus) != (identity.bus_device, identity.bus_inode)
        ):
            raise WindowIdentityError("Selected window changed during identity check")
        return result["title"]
    except (OSError, ValueError, IndexError) as exc:
        raise WindowIdentityError("Selected window identity unavailable") from exc


def identity_payload(identity, *, pid, display, bus, observation=False):
    """Build a bounded child request after checking frozen session identity."""
    if (
        not isinstance(identity, WindowIdentity)
        or identity.pid != pid
        or identity.display != display
        or identity.bus != bus
        or not valid_path(identity.object_path, observation=observation)
    ):
        raise WindowIdentityError("Selected window binding does not match the request")
    try:
        if _process_start(pid) != identity.start_time or _bus_identity(bus) != (
            identity.bus_device,
            identity.bus_inode,
        ):
            raise WindowIdentityError("Selected process or bus changed")
    except (OSError, ValueError, IndexError) as exc:
        raise WindowIdentityError("Selected process or bus unavailable") from exc
    return asdict(identity)


def assert_matching_window(payload, *, pid, display, bus, window, observation=False):
    """Recheck the selected process, bus and AT-SPI object in the child."""
    fields = {"pid", "start_time", "object_path", "display", "bus", "bus_device", "bus_inode"}
    if type(payload) is not dict or set(payload) != fields:
        raise WindowIdentityError("Selected window binding is invalid")
    try:
        bound = WindowIdentity(**payload)
        identity_payload(bound, pid=pid, display=display, bus=bus, observation=observation)
        if (
            window.get_process_id() != pid
            or getattr(window, "path", None) != bound.object_path
            or not valid_path(bound.object_path, observation=observation)
        ):
            raise WindowIdentityError("Selected AT-SPI window changed")
    except (TypeError, AttributeError) as exc:
        raise WindowIdentityError("Selected window binding is invalid") from exc


def _resolve(req):
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    pid, title, path = req["pid"], req["title"], req["object_path"]
    if type(pid) is not int or pid <= 0 or ((title is None) == (path is None)):
        raise WindowIdentityError("Exact title or bound object path required")
    desktop = Atspi.get_desktop(0)
    count = desktop.get_child_count()
    if not 0 <= count <= 128:
        raise WindowIdentityError("Desktop enumeration incomplete")
    matches = []
    for i in range(count):
        app = desktop.get_child_at_index(i)
        if not app:
            raise WindowIdentityError("Desktop enumeration changed")
        if app.get_process_id() != pid:
            continue
        n = app.get_child_count()
        if not 0 <= n <= 128:
            raise WindowIdentityError("Window enumeration incomplete")
        for j in range(n):
            window = app.get_child_at_index(j)
            if not window:
                raise WindowIdentityError("Window enumeration changed")
            if window.get_process_id() != pid:
                continue
            candidate = getattr(window, "path", None)
            if (path is None and window.get_name() == title) or (path is not None and candidate == path):
                matches.append(window)
    if len(matches) != 1:
        raise WindowIdentityError("Selected window identity missing or ambiguous")
    window = matches[0]
    state = window.get_state_set()
    name = window.get_name()
    if (
        state is None
        or not state.contains(Atspi.StateType.SHOWING)
        or type(name) is not str
        or not 1 <= len(name) <= 160
        or window.get_process_id() != pid
    ):
        raise WindowIdentityError("Selected window is hidden or unavailable")
    return {"title": name, "object_path": getattr(window, "path", None)}


def _main():
    req = observer._child_request(WindowIdentityError("Explicit request required"))
    if os.environ.get("DISPLAY") != req["display"] or os.environ.get("DBUS_SESSION_BUS_ADDRESS") != req["bus"]:
        raise WindowIdentityError("Explicit display or session changed")
    print(json.dumps(_resolve(req), ensure_ascii=True))


if __name__ == "__main__":
    try:
        _main()
    except Exception:
        print("Window identity refused", file=sys.stderr)
        sys.exit(2)
