"""Propagate only a verified, explicitly selected Xorg session to helpers."""

from __future__ import annotations

_binding = None


def bind_explicit_desktop(*, display, bus, xauthority):
    """Identify the server on an explicitly configured display and bind it."""
    import os
    from pathlib import Path
    import re
    import socket
    import struct
    from orb_desktop_binding import bind_desktop

    match = re.fullmatch(r":([0-9]{1,5})", display) if isinstance(display, str) else None
    if match is None:
        raise ValueError("An explicit local X11 display is required")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        sock.connect("\0/tmp/.X11-unix/X" + match.group(1))
        pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != os.getuid() or pid <= 0:
        raise RuntimeError("The selected X11 server is not owned by this user")
    session = (Path("/proc") / str(pid) / "sessionid").read_text().strip()
    return bind_desktop(display=display, bus=bus, xauthority=xauthority, display_server_pid=pid, session_id=session)


def configure_desktop(binding):
    from orb_desktop_binding import DesktopBinding, verify_desktop

    if binding is not None:
        if not isinstance(binding, DesktopBinding):
            raise ValueError("A verified desktop binding is required")
        verify_desktop(binding)
    global _binding
    _binding = binding


def apply_desktop_env(env, *, display, bus):
    """Apply Xauthority only after rechecking the current frozen binding."""
    if _binding is None:
        return env
    from orb_desktop_binding import verify_desktop

    if _binding.display != display or _binding.bus != bus:
        raise RuntimeError("Helper target differs from the selected desktop")
    env.update(verify_desktop(_binding))
    return env
