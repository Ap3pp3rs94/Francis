"""Explicit binding to one local active Xorg desktop; no ambient fallback.

This module reads only session and process metadata. It does not create input
devices, change focus, connect to an application, or read Xauthority bytes.
Callers must independently verify their own XI2 master/slave and selected
window/control at dispatch time. Checks are sequential, not an atomic lease.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess

_DISPLAY = re.compile(r"^:([0-9]{1,5})$")
_BUS = re.compile(r"^unix:path=([^,;]+)(?:,guid=[0-9a-fA-F]+)?$")
_SESSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class DesktopBindingError(RuntimeError):
    pass


@dataclass(frozen=True)
class DesktopBinding:
    display: str
    bus: str
    xauthority: str
    display_server_pid: int
    session_id: str
    server_start_time: str
    bus_device: int
    bus_inode: int
    auth_device: int
    auth_inode: int
    auth_mtime_ns: int
    auth_size: int


def _session(session_id):
    try:
        result = subprocess.run(
            [
                "/usr/bin/loginctl",
                "show-session",
                session_id,
                "--property=Id",
                "--property=User",
                "--property=Active",
                "--property=Type",
                "--property=Remote",
                "--property=Seat",
                "--property=Class",
            ],
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DesktopBindingError("Desktop session status is unavailable") from exc
    if result.returncode or len(result.stdout) > 4096:
        raise DesktopBindingError("Desktop session status is unavailable")
    values = {}
    for line in result.stdout.splitlines():
        key, sep, value = line.partition("=")
        if not sep or key in values:
            raise DesktopBindingError("Desktop session status is ambiguous")
        values[key] = value
    expected = {
        "Id": session_id,
        "User": str(os.getuid()),
        "Active": "yes",
        "Type": "x11",
        "Remote": "no",
        "Class": "user",
    }
    if any(values.get(key) != value for key, value in expected.items()) or not values.get("Seat"):
        raise DesktopBindingError("Selected desktop is not the active local X11 user session")


def _server(pid, session_id, xauthority):
    if type(pid) is not int or pid <= 0:
        raise ValueError("Explicit Xorg server PID required")
    try:
        proc = Path("/proc") / str(pid)
        if proc.stat().st_uid != os.getuid() or (proc / "exe").resolve(strict=True).name != "Xorg":
            raise DesktopBindingError("Selected display server is not user-owned Xorg")
        if (proc / "sessionid").read_text().strip() != session_id:
            raise DesktopBindingError("Display server belongs to a different login session")
        args = [p.decode("utf-8") for p in (proc / "cmdline").read_bytes().split(b"\0") if p]
        positions = [i for i, arg in enumerate(args) if arg == "-auth"]
        if len(positions) != 1 or positions[0] + 1 >= len(args) or args[positions[0] + 1] != xauthority:
            raise DesktopBindingError("Display server authorization path did not match")
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        if len(fields) < 20 or not fields[19].isdigit():
            raise DesktopBindingError("Display server process identity is unavailable")
        return fields[19]
    except DesktopBindingError:
        raise
    except (OSError, ValueError, IndexError, UnicodeError) as exc:
        raise DesktopBindingError("Display server identity is unavailable") from exc


def _peer(display, pid):
    match = _DISPLAY.fullmatch(display) if isinstance(display, str) else None
    if match is None:
        raise ValueError("Explicit local X11 display required")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.0)
            sock.connect("\0/tmp/.X11-unix/X" + match.group(1))
            peer_pid, peer_uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    except OSError as exc:
        raise DesktopBindingError("Selected local X11 socket is unavailable") from exc
    if peer_pid != pid or peer_uid != os.getuid():
        raise DesktopBindingError("Selected X11 socket owner did not match the server")


def _bus_identity(bus):
    match = _BUS.fullmatch(bus) if isinstance(bus, str) else None
    if match is None or not Path(match.group(1)).is_absolute():
        raise ValueError("Explicit local session bus required")
    try:
        info = Path(match.group(1)).stat()
    except OSError as exc:
        raise DesktopBindingError("Selected session bus is unavailable") from exc
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise DesktopBindingError("Selected session bus owner did not match")
    return info.st_dev, info.st_ino


def _auth_identity(xauthority):
    if not isinstance(xauthority, str) or not Path(xauthority).is_absolute():
        raise ValueError("Explicit Xauthority path required")
    try:
        fd = os.open(xauthority, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        raise DesktopBindingError("Selected Xauthority is unavailable") from exc
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or not info.st_mode & stat.S_IRUSR
        or info.st_mode & 0o077
    ):
        raise DesktopBindingError("Selected Xauthority is not a private user-owned file")
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


def bind_desktop(*, display, bus, xauthority, display_server_pid, session_id):
    """Bind an explicitly selected active local Xorg session and its inputs."""
    if not isinstance(session_id, str) or not _SESSION.fullmatch(session_id):
        raise ValueError("Explicit local login session required")
    _session(session_id)
    start = _server(display_server_pid, session_id, xauthority)
    _peer(display, display_server_pid)
    bus_identity = _bus_identity(bus)
    auth_identity = _auth_identity(xauthority)
    if _server(display_server_pid, session_id, xauthority) != start:
        raise DesktopBindingError("Selected display server changed during binding")
    _session(session_id)
    return DesktopBinding(
        display, bus, xauthority, display_server_pid, session_id, start, *bus_identity, *auth_identity
    )


def verify_cleanup_target(binding):
    """Identify the same X server for cleanup, even after seat/auth changes.

    This is only for removing an already-owned random-named XI2 master. It is
    not permission to start or continue input. The X server's process identity,
    login session, auth path, and socket peer must still match.
    """
    if not isinstance(binding, DesktopBinding):
        raise ValueError("A frozen explicit desktop binding is required")
    if _server(binding.display_server_pid, binding.session_id, binding.xauthority) != binding.server_start_time:
        raise DesktopBindingError("Selected display server was replaced")
    _peer(binding.display, binding.display_server_pid)
    return True


def verify_server_identity(binding):
    """Recheck server, bus and auth identities, independently of seat status."""
    verify_cleanup_target(binding)
    if _bus_identity(binding.bus) != (binding.bus_device, binding.bus_inode):
        raise DesktopBindingError("Selected session bus changed")
    if _auth_identity(binding.xauthority) != (
        binding.auth_device,
        binding.auth_inode,
        binding.auth_mtime_ns,
        binding.auth_size,
    ):
        raise DesktopBindingError("Selected Xauthority changed")
    return True


def verify_desktop(binding):
    """Recheck the frozen desktop identity and return explicit child variables."""
    if not isinstance(binding, DesktopBinding):
        raise ValueError("A frozen explicit desktop binding is required")
    _session(binding.session_id)
    verify_server_identity(binding)
    return {
        "DISPLAY": binding.display,
        "DBUS_SESSION_BUS_ADDRESS": binding.bus,
        "XAUTHORITY": binding.xauthority,
        "GDK_BACKEND": "x11",
        "XDG_SESSION_TYPE": "x11",
    }
