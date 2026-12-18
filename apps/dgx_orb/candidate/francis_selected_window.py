"""One foreground choice, made by the person using Presence.

Only a read-only visit uses this matcher. Nothing here brings an app to the
front or makes a window eligible for a keyboard, drag or click operation.
"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))


def _hash(title):
    return hashlib.sha256(title.encode("utf-8")).hexdigest()


def _active_accessible(pid, title):
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    desktop = Atspi.get_desktop(0)
    apps = desktop.get_child_count()
    if not 0 <= apps <= 128:
        raise ValueError
    named, active = [], []
    for i in range(apps):
        app = desktop.get_child_at_index(i)
        if not app:
            raise ValueError
        if app.get_process_id() != pid:
            continue
        size = app.get_child_count()
        if not 0 <= size <= 128:
            raise ValueError
        for j in range(size):
            window = app.get_child_at_index(j)
            if not window or window.get_process_id() != pid:
                raise ValueError
            if window.get_name() == title:
                named.append(window)
            states = window.get_state_set()
            if not states:
                raise ValueError
            if states.contains(Atspi.StateType.ACTIVE):
                if not states.contains(Atspi.StateType.SHOWING) or states.contains(Atspi.StateType.ICONIFIED):
                    raise ValueError
                active.append(window)
    if len(named) != 1 or len(active) != 1 or active[0] is not named[0]:
        raise ValueError
    w = named[0]
    rect = w.get_component_iface().get_extents(Atspi.CoordType.SCREEN)
    states = w.get_state_set()
    if (
        w.get_process_id() != pid
        or w.get_name() != title
        or not states
        or not states.contains(Atspi.StateType.ACTIVE)
        or not states.contains(Atspi.StateType.SHOWING)
        or states.contains(Atspi.StateType.ICONIFIED)
    ):
        raise ValueError
    return dict(path=w.path, bounds=[rect.x, rect.y, rect.width, rect.height])


def _child():
    if sys.argv[1:] != ["--active-stdin"]:
        raise ValueError
    raw = sys.stdin.buffer.read(8193)
    if not 0 < len(raw) <= 8192:
        raise ValueError
    req = json.loads(raw.decode("ascii"))
    if req["display"] != os.environ["DISPLAY"] or req["bus"] != os.environ["DBUS_SESSION_BUS_ADDRESS"]:
        raise ValueError
    import orb_selected_app_observer as observer

    observer._validate(req["pid"], req["title"], req["display"], req["bus"])
    answer = _active_accessible(req["pid"], req["title"])
    from orb_window_identity import valid_path

    if valid_path(answer["path"], observation=True) and not valid_path(answer["path"]):
        from francis_front import screen_bounds

        answer["bounds"] = screen_bounds(req["display"], req["pid"], req["title"], answer["path"], answer["bounds"])
    print(json.dumps(answer))


if __name__ == "__main__":
    try:
        _child()
    except Exception:
        sys.exit(2)
    sys.exit(0)


from francis_apps import locate  # noqa: E402
from francis_front import front  # noqa: E402
from francis_visit import require  # noqa: E402
from orb_x11_window_binding import frame_geometry_matches  # noqa: E402
from orb_window_identity import _process_start, valid_path  # noqa: E402

_LOST = "The chosen window changed or lost focus. Bring it forward and try again."
_NO_MATCH = "I couldn’t match one visible window. Use a window with a distinct title."
_WAIT = 15.0


def _path(binding, row):
    env = dict(
        PATH="/usr/bin:/bin",
        LANG="C.UTF-8",
        GDK_BACKEND="x11",
        DISPLAY=binding.display,
        DBUS_SESSION_BUS_ADDRESS=binding.bus,
        XAUTHORITY=binding.xauthority,
        HOME=str(Path.home()),
        XDG_RUNTIME_DIR=os.environ.get("XDG_RUNTIME_DIR", ""),
    )
    request = dict(pid=row["pid"], title=row["title"], display=binding.display, bus=binding.bus)
    try:
        child = subprocess.run(
            ["/usr/bin/python3", "-IB", str(Path(__file__).resolve()), "--active-stdin"],
            input=json.dumps(request, ensure_ascii=True),
            env=env,
            capture_output=True,
            timeout=1.4,
            text=True,
            check=False,
        )
        if child.returncode or len(child.stdout) > 2048:
            return None
        answer = json.loads(child.stdout)
        if (
            type(answer) is dict
            and answer.get("bounds") == row["bounds"]
            and type(answer["bounds"]) is list
            and len(answer["bounds"]) == 4
            and all(type(v) is int for v in answer["bounds"])
            and type(answer.get("path")) is str
            and len(answer["path"]) <= 512
            and valid_path(answer["path"], observation=True)
        ):
            return answer["path"]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def wait_for_window(binding, app, inventory, check, cancel, progress):
    """The user switches windows. Do not read AT-SPI until the selected app settles."""
    from francis_context import sample

    require(
        app in inventory and sum(a.name.casefold() == app.name.casefold() for a in inventory) == 1,
        "There are two launchers with the same name. Choose another app.",
    )
    deadline = time.monotonic() + _WAIT
    progress("Bring the " + app.name + " window you want to the front within 15 seconds.")
    while time.monotonic() < deadline:
        check()
        hits = []
        sample(enabled=True, binding=binding, local=lambda pair, xid: hits.append((pair, xid)))
        if len(hits) == 1 and locate(inventory, hits[0][0]) == app:
            point = front(binding)
            if (
                point
                and point.xid == hits[0][1]
                and point.wm_class == hits[0][0]
                and not cancel.wait(0.30)
                and front(binding) == point
            ):
                check()
                require(time.monotonic() < deadline and not cancel.is_set(), _LOST)
                progress("Checking the window you brought forward…")
                return point
        if cancel.wait(0.22):
            break
    require(False, "No window was selected. Start again when you’re ready.")


def match(point, rows):
    require(type(rows) is list and len(rows) <= 128 and all(type(r) is dict for r in rows), _NO_MATCH)
    matching = [
        r
        for r in rows
        if type(r.get("pid")) is int
        and r["pid"] == point.pid
        and type(r.get("title")) is str
        and 0 < len(r["title"]) <= 160
        and r["title"].isprintable()
        and _hash(r["title"]) == point.title_hash
    ]
    require(len(matching) == 1, _NO_MATCH)
    row = matching[0]
    require(
        row.get("selectable") is True
        and type(row.get("window_id", point.xid)) is int
        and row.get("window_id", point.xid) == point.xid
        and type(row.get("bounds")) is list
        and frame_geometry_matches(point.bounds, tuple(row["bounds"]), point.frame),
        _NO_MATCH,
    )
    return row


def bound(binding, point, rows, check):
    row = match(point, rows)
    check()
    require(front(binding) == point and _process_start(point.pid) == point.start, _LOST)
    path = _path(binding, row)
    require(path and front(binding) == point, _NO_MATCH)
    check()

    def verify():
        check()
        require(
            front(binding) == point
            and _process_start(point.pid) == point.start
            and _path(binding, row) == path
            and front(binding) == point,
            _LOST,
        )
        check()

    return row, verify
