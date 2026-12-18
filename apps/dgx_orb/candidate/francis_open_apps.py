"""One owner-requested list of recognizable, managed X11 applications.

Window class and PID are client claims, not proof of visibility or access.
The visit path must independently discover and bind its target. No titles,
accessibility, document, input or process arguments are queried here.
"""

import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time

import francis_apps as apps
import francis_context as context
import francis_launcher as launcher
from francis_initiative import Initiative
from francis_resident import _stop
from orb_desktop_binding import DesktopBinding, verify_desktop
from orb_selected_app_observer import _PROTECTED_DIALOG_SCRIPTS

_BUDGET = 4.0
_LIMIT = 128
_HEADER = b"_NET_CLIENT_LIST(WINDOW): window id #"
_PROTECTED = {name.removesuffix(".py") for name in _PROTECTED_DIALOG_SCRIPTS}
_UNAVAILABLE = "I couldn’t verify the open apps. Check Francis and try again."


def _require(ok):
    if not ok:
        raise RuntimeError(_UNAVAILABLE)


def _check(cancel, deadline):
    _require(not cancel.is_set() and _stop() is False and time.monotonic() < deadline)


def _choices(memory):
    prefs = Initiative(launcher.BUBBLE.parent / "runtime/conversation")
    _require(not prefs.error and not prefs.prefs.muted and time.time() >= prefs.prefs.snoozed_until)
    cfg = memory.config()
    _require(cfg["mode"] in ("free", "purpose", "still") and type(cfg["apps"]) is dict)
    return cfg["mode"], frozenset(k for k, v in cfg["apps"].items() if v == "ignore")


def _query(env, deadline, *args):
    left = deadline - time.monotonic()
    _require(left > 0)
    out = subprocess.run(
        ["/usr/bin/xprop", "-display", env["DISPLAY"], *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        timeout=min(0.35, left),
        check=False,
    )
    _require(out.returncode == 0 and len(out.stdout) <= 2048)
    return out.stdout.removesuffix(b"\n")


def _clients(env, deadline):
    # Request more than 128 IDs so an oversized list cannot look complete.
    raw = _query(env, deadline, "-root", "-len", "4096", "_NET_CLIENT_LIST")
    _require(raw.startswith(_HEADER))
    values = raw[len(_HEADER) :].strip()
    fields = values.split(b", ") if values else []
    _require(len(fields) <= _LIMIT and all(re.fullmatch(rb"0x[0-9a-fA-F]{1,8}", v) for v in fields))
    ids = tuple(int(v, 16) for v in fields)
    _require(0 not in ids and len(set(ids)) == len(ids))
    return ids


def _owned(pid):
    if not 1 < pid <= 2147483647 or pid == os.getpid():
        return False
    try:
        proc = (Path("/proc") / str(pid)).lstat()
        return stat.S_ISDIR(proc.st_mode) and proc.st_uid == os.getuid()
    except OSError:
        return False


def _window(env, deadline, xid, inventory, excluded):
    raw = _query(env, deadline, "-id", hex(xid), "-len", "160", "_NET_WM_PID", "WM_CLASS")
    first, _, second = raw.partition(b"\n")
    pid = re.fullmatch(rb"_NET_WM_PID\(CARDINAL\) = ([1-9][0-9]{0,9})", first)
    match = context._WM.fullmatch(second)
    if not pid or not match:
        return None
    pair = tuple(field.decode("ascii").lower() for field in match.groups())
    if any(name.removesuffix(".py") in _PROTECTED for name in pair):
        return None
    app = apps.locate(inventory, pair)
    if app is not None and app.key not in excluded and _owned(int(pid[1])):
        return app.key


def opened(binding, inventory, memory, cancel) -> dict[str, int]:
    """Run on a worker thread. Return opaque keys only, or refuse the reading."""
    try:
        deadline = time.monotonic() + _BUDGET
        _require(isinstance(binding, DesktopBinding) and isinstance(cancel, threading.Event))
        _check(cancel, deadline)
        _require(type(inventory) in (tuple, list) and len(inventory) <= 4096)
        inventory = tuple(inventory)
        _require(
            all(isinstance(a, apps.App) and re.fullmatch("[0-9a-f]{32}", a.key) for a in inventory)
            and len({a.key for a in inventory}) == len(inventory)
        )
        policy = _choices(memory)
        _require(context.ready(binding) is True)
        verified = verify_desktop(binding)
        _require(
            verified.get("DISPLAY") == binding.display
            and verified.get("XAUTHORITY") == binding.xauthority
            and verified.get("DBUS_SESSION_BUS_ADDRESS") == binding.bus
        )
        env = dict(context._ENV, DISPLAY=binding.display, XAUTHORITY=binding.xauthority)
        _check(cancel, deadline)
        ids = _clients(env, deadline)
        counts = {}
        for xid in ids:
            _check(cancel, deadline)
            key = _window(env, deadline, xid, inventory, policy[1])
            if key:
                counts[key] = counts.get(key, 0) + 1
        _check(cancel, deadline)
        _require(ids == _clients(env, deadline))
        _require(context.ready(binding) is True and policy == _choices(memory))
        _check(cancel, deadline)
        return counts
    except Exception:
        # Do not expose raw properties, session details or partial results.
        raise RuntimeError(_UNAVAILABLE) from None
