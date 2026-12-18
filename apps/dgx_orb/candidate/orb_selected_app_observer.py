"""Bounded read-only AT-SPI snapshot of one explicitly selected window.

The caller must supply an X display and a D-Bus session explicitly. This
module never falls back to the current desktop. It does not click, type, read
editable/protected values or certify that a control is safe to operate.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

_DISPLAY = re.compile(r"^:[0-9]{1,5}(?:\.[0-9]{1,2})?$")
_BUS = re.compile(r"^unix:path=([^,;]+)(?:,guid=[0-9a-fA-F]+)?$")
_MAX_NODES = 512
_MAX_DEPTH = 14
_MAX_TEXT = 160
_REQUEST_LIMIT = 16384
_PIPE_CHILD = "--child-stdin-v1"
_SENSITIVE_ROLES = frozenset(
    ("password text", "text", "entry", "editable text", "terminal", "document text", "document web")
)


class ObservationError(RuntimeError):
    pass


_PROTECTED_DIALOG_SCRIPTS = frozenset(
    (
        "orb_gtk_approval.py",
        "orb_readiness_gui.py",
        "orb_message_surface.py",
        "francis_home.py",
        "francis_launcher.py",
        "francis_health.py",
    )
)
_PROTECTED_DIALOG_TITLES = frozenset(
    (
        "Francis Orb — approval required",
        "Francis owner readiness review — staging",
        "Francis Orb conversation",
        "Francis Orb reply",
        "Francis Home",
        "Francis on this DGX",
    )
)


def _reject_protected_dialog(pid, title):
    """Refuse Orb's own consent windows, including before observation.

    These known dialog launchers are stable entry points. Unreadable or empty
    process identity is refused. This is not authentication of human input or
    protection against other same-user X11 clients.
    """
    if title in _PROTECTED_DIALOG_TITLES:
        raise ValueError("Orb approval and readiness windows cannot be targets")
    try:
        raw = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    except OSError as exc:
        raise ValueError("Selected process identity is unavailable") from exc
    if not raw or len(raw) > 131072 or not raw.endswith(b"\0"):
        raise ValueError("Selected process identity is unavailable")
    args = raw.split(b"\0")[:-1]
    if any(os.fsdecode(arg).rsplit("/", 1)[-1] in _PROTECTED_DIALOG_SCRIPTS for arg in args):
        raise ValueError("Orb approval and readiness windows cannot be targets")


def _validate(pid, title, display, bus):
    if type(pid) is not int or pid <= 0:
        raise ValueError("An explicit positive selected process ID is required")
    if not isinstance(title, str) or not title or len(title) > 160:
        raise ValueError("An exact selected window title is required")
    _reject_protected_dialog(pid, title)
    _validate_session(display, bus)


def _validate_session(display, bus):
    """Validate a discovery session without inventing a target PID."""
    if not isinstance(display, str) or not _DISPLAY.fullmatch(display):
        raise ValueError("An explicit local X display is required")
    match = _BUS.fullmatch(bus) if isinstance(bus, str) else None
    if match is None or not Path(match.group(1)).is_absolute():
        raise ValueError("An explicit Unix D-Bus session address is required")
    try:
        socket = Path(match.group(1)).stat()
    except OSError as exc:
        raise ValueError("Selected D-Bus session is unavailable") from exc
    if not stat.S_ISSOCK(socket.st_mode) or socket.st_uid != os.getuid():
        raise ValueError("Selected D-Bus session must be a same-user Unix socket")


def _run_child(script, request, env, timeout):
    """Send a single bounded JSON object through a private pipe, never argv."""
    message = json.dumps(request, ensure_ascii=True)
    if len(message) > _REQUEST_LIMIT:  # ASCII: characters are bytes.
        raise ValueError("Selected-window request exceeds the input limit")
    return subprocess.run(
        [sys.executable, str(Path(script).resolve()), _PIPE_CHILD],
        input=message,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _child_request(refusal):
    if sys.argv[1:] == [_PIPE_CHILD]:
        raw = sys.stdin.buffer.read(_REQUEST_LIMIT + 1)
        if not raw or len(raw) > _REQUEST_LIMIT:
            raise refusal
        return json.loads(raw.decode("ascii"))
    # The previous resident worker can still launch an updated helper until
    # its next ordinary start. New callers never retry with the legacy form.
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        return json.loads(sys.argv[2])
    raise refusal


def observe_selected_window(*, pid, title, display, bus, timeout=4.0, identity=None):
    """Capture accessible names in one selected window via an explicit session.

    AT-SPI can be slow or unresponsive; a separate child is terminated after
    the bounded timeout. A result is a snapshot, not an action authorization.
    """
    _validate(pid, title, display, bus)
    if type(timeout) not in (int, float) or not 0.2 <= timeout <= 8:
        raise ValueError("Invalid observation timeout")
    env = dict(os.environ, DISPLAY=display, DBUS_SESSION_BUS_ADDRESS=bus, GDK_BACKEND="x11")
    for key in ("AT_SPI_BUS_ADDRESS", "WAYLAND_DISPLAY", "XAUTHORITY"):
        env.pop(key, None)
    from orb_desktop_env import apply_desktop_env

    apply_desktop_env(env, display=display, bus=bus)
    request_data = {"pid": pid, "title": title, "display": display, "bus": bus}
    if identity is not None:
        from orb_window_identity import identity_payload

        request_data["window_identity"] = identity_payload(
            identity, pid=pid, display=display, bus=bus, observation=True
        )
    try:
        child = _run_child(__file__, request_data, env, timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ObservationError("Selected window observation timed out or could not start") from exc
    if child.returncode or len(child.stdout.encode("utf-8")) > 65536:
        raise ObservationError("Selected window observation failed or identity was unavailable")
    try:
        result = json.loads(child.stdout)
    except ValueError as exc:
        raise ObservationError("Selected window returned an invalid snapshot") from exc
    if not isinstance(result, dict) or result.get("pid") != pid or result.get("title") != title:
        raise ObservationError("Selected window identity did not match")
    return result


def _snapshot(pid, title, *, window_identity=None, display=None, bus=None):
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    desktop = Atspi.get_desktop(0)
    matches = []
    # Cap enumeration separately from traversal and never walk other windows.
    app_count = max(0, desktop.get_child_count())
    if app_count > 128:
        raise ObservationError("Desktop enumeration is incomplete")
    for i in range(app_count):
        app = desktop.get_child_at_index(i)
        if not app:
            raise ObservationError("Desktop enumeration changed")
        if app.get_process_id() != pid:
            continue
        window_count = max(0, app.get_child_count())
        if window_count > 128:
            raise ObservationError("Window enumeration is incomplete")
        for j in range(window_count):
            window = app.get_child_at_index(j)
            if not window:
                raise ObservationError("Window enumeration changed")
            if window.get_process_id() == pid and window.get_name() == title:
                matches.append(window)
    if len(matches) != 1:
        raise ObservationError("Selected window is missing or ambiguous")
    selected = matches[0]
    roles_only = False
    if window_identity is not None:
        from orb_window_identity import assert_matching_window, valid_path

        roles_only = not valid_path(window_identity.get("object_path"))
        assert_matching_window(window_identity, pid=pid, display=display, bus=bus, window=selected, observation=True)
    # A missing or unusable component is reported, not guessed. Consumers may
    # still display the read-only names, but must not infer a screen target.
    bounds = None
    try:
        component = selected.get_component_iface()
        if component is not None:
            extents = component.get_extents(Atspi.CoordType.SCREEN)
            values = tuple(int(getattr(extents, key)) for key in ("x", "y", "width", "height"))
            if (
                -32768 <= values[0] <= 32768
                and -32768 <= values[1] <= 32768
                and 0 < values[2] <= 32768
                and 0 < values[3] <= 32768
            ):
                bounds = list(values)
    except Exception:
        pass
    if roles_only:
        from francis_front import screen_bounds

        bounds = screen_bounds(display, pid, title, window_identity["object_path"], bounds)
    rows, visited, omitted_sensitive, truncated, unknown_geometry = [], 0, 0, False, False

    def walk(node, depth):
        nonlocal visited, omitted_sensitive, truncated, unknown_geometry
        # Packaged GTK4 windows have deeper layout wrappers. A role-only
        # reading never fetches the label or geometry of a child control.
        if depth > (28 if roles_only else _MAX_DEPTH) or visited >= _MAX_NODES:
            truncated = True
            return
        visited += 1
        if node.get_process_id() != pid:
            raise ObservationError("Window owner changed")
        role = (node.get_role_name() or "")[:_MAX_TEXT]
        states = node.get_state_set()
        if states is None:
            truncated = True
            return
        if role.lower() in _SENSITIVE_ROLES or (states and states.contains(Atspi.StateType.EDITABLE)):
            omitted_sensitive += 1
            return
        # Hidden popup menus and duplicate toolbar layouts are not interactive
        # screen targets and can contain arbitrarily deep dormant subtrees.
        if not states.contains(Atspi.StateType.SHOWING):
            if not depth:
                raise ObservationError("Selected window is not showing")
            return
        name = "" if roles_only else (node.get_name() or "")[:_MAX_TEXT]
        row = {"role": role, "name": name, "depth": depth}
        # Expose geometry only for visible button targets; never inspect the
        # contents or bounds of the sensitive/editable branches above.
        if not roles_only and role == "push button":
            try:
                component = node.get_component_iface()
                extents = component.get_extents(Atspi.CoordType.SCREEN) if component else None
                values = tuple(int(getattr(extents, key)) for key in ("x", "y", "width", "height"))
                if (
                    -32768 <= values[0] <= 32768
                    and -32768 <= values[1] <= 32768
                    and 0 < values[2] <= 32768
                    and 0 < values[3] <= 32768
                ):
                    row["bounds"] = list(values)
            except Exception:
                pass
            if "bounds" not in row:
                unknown_geometry = True
        rows.append(row)
        if roles_only and role in ("push button", "slider", "scroll bar"):
            return
        count = node.get_child_count()
        if count < 0:
            truncated = True
            return
        if count > _MAX_NODES - visited:
            truncated = True
        for k in range(min(count, _MAX_NODES - visited)):
            item = node.get_child_at_index(k)
            if item:
                walk(item, depth + 1)
            if visited >= _MAX_NODES:
                if k + 1 < count:
                    truncated = True
                break

    walk(selected, 0)
    # Some toolkits report the same bogus screen rectangle for every button.
    # Do not offer coordinates when targets overlap or the snapshot is partial.
    buttons = [row for row in rows if "bounds" in row]
    bad = set()
    for i, left in enumerate(buttons):
        x, y, w, h = left["bounds"]
        for j in range(i + 1, len(buttons)):
            a, b, c, d = buttons[j]["bounds"]
            if x < a + c and a < x + w and y < b + d and b < y + h:
                bad.update((i, j))
    for i, row in enumerate(buttons):
        if truncated or unknown_geometry or i in bad:
            del row["bounds"]
    if selected.get_process_id() != pid or selected.get_name() != title:
        raise ObservationError("Selected window changed during observation")
    if window_identity is not None:
        assert_matching_window(window_identity, pid=pid, display=display, bus=bus, window=selected, observation=True)
    return {
        "pid": pid,
        "title": title,
        "bounds": bounds,
        "elements": rows,
        "visited": visited,
        "omitted_sensitive": omitted_sensitive,
        "truncated": truncated,
        "scope": "selected_window_roles" if roles_only else "selected_window_accessible_names",
        "read_only": True,
        "target_effect_performed": False,
    }


def _main():
    request = _child_request(ObservationError("The observer requires an explicit selected-window request"))
    _validate(request["pid"], request["title"], request["display"], request["bus"])
    if os.environ.get("DISPLAY") != request["display"] or os.environ.get("DBUS_SESSION_BUS_ADDRESS") != request["bus"]:
        raise ObservationError("Explicit display/session mismatch")
    print(
        json.dumps(
            _snapshot(
                request["pid"],
                request["title"],
                window_identity=request.get("window_identity"),
                display=request["display"],
                bus=request["bus"],
            ),
            ensure_ascii=True,
        )
    )


if __name__ == "__main__":
    try:
        _main()
    except Exception as exc:
        print(f"{type(exc).__name__}: selected-window observation refused", file=sys.stderr)
        sys.exit(2)
