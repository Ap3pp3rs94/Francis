"""One deliberate, local, read-only visit from Presence. No AI or action authority.

A catalog match only chooses a candidate. The desktop bridge performs its
own live selection and identity checks. This module never returns a window
title, a control label, a value or a location to the view.
"""

from collections import Counter
from dataclasses import dataclass
import re
import time

import francis_apps as apps
import francis_context as context
import francis_launcher as launcher
from francis_initiative import Initiative
from francis_visit_client import client

_TARGET = "presence"
_ROLES = {
    "push button": "button",
    "tool bar": "toolbar",
    "menu bar": "menu bar",
    "page tab": "tab",
    "list": "list",
    "tree": "tree",
    "scroll bar": "scroll bar",
    "slider": "slider",
    "table": "table",
}
_PAUSED = "Francis is paused or this app is excluded."
_CHANGED = "The window changed. Choose the app again."
_NO_WINDOW = "Open one recognizable window, or choose “I’ll bring it forward” and switch to it."
_UNCERTAIN = "I couldn’t verify the visit. Check the compact Orb and the app, then try again."


class Unavailable(RuntimeError):
    pass


def require(ok, message=_UNCERTAIN):
    if not ok:
        raise Unavailable(message)


def allowed(cfg, key):
    return cfg["mode"] in ("free", "purpose", "still") and cfg["apps"].get(key) != "ignore"


def _verify(binding, memory, key, cancelled):
    require(not cancelled.is_set())
    from francis_resident import _stop

    require(_stop() is False, _PAUSED)
    prefs = Initiative(launcher.BUBBLE.parent / "runtime/conversation")
    require(
        not prefs.error
        and not prefs.prefs.muted
        and time.time() >= prefs.prefs.snoozed_until
        and allowed(memory.config(), key),
        _PAUSED,
    )
    require(context.ready(binding), "I need an active, unlocked DGX desktop.")
    require(not cancelled.is_set())


def _identity(binding, row, deadline):
    """An XID is only accepted together with its current process and class."""
    xid = row.get("window_id")
    if type(xid) is not int or not 0 < xid < 2**32:
        return None
    env = dict(context._ENV, DISPLAY=binding.display, XAUTHORITY=binding.xauthority)
    raw = context._read(
        ["/usr/bin/xprop", "-display", binding.display, "-id", hex(xid), "-len", "160", "_NET_WM_PID", "WM_CLASS"],
        deadline,
        env,
    )
    first, _, second = raw.partition(b"\n")
    pid = re.fullmatch(rb"_NET_WM_PID\(CARDINAL\) = ([0-9]{1,10})", first)
    pair = context._WM.fullmatch(second)
    if pid and int(pid[1]) == row["pid"] and pair:
        return tuple(s.decode("ascii").lower() for s in pair.groups())


def _choose(binding, rows, inventory, app, cancelled):
    require(type(rows) is list and len(rows) <= 128 and app in inventory, _NO_WINDOW)
    require(
        sum(a.name.casefold() == app.name.casefold() for a in inventory) == 1,
        "There are two launchers with the same name. Choose another app.",
    )
    deadline = time.monotonic() + 1.5
    found = []
    for row in rows:
        require(not cancelled.is_set() and type(row) is dict)
        pair = _identity(binding, row, deadline)
        if apps.locate(inventory, pair) == app:
            found.append(row)
    require(len(found) == 1, _NO_WINDOW)
    row = found[0]
    pid, title, bounds = row.get("pid"), row.get("title"), row.get("bounds")
    require(
        row.get("selectable") is True
        and type(pid) is int
        and pid > 1
        and sum(r.get("pid") == pid for r in rows) == 1
        and type(title) is str
        and 0 < len(title) <= 160
        and title.isprintable()
        and type(bounds) is list
        and len(bounds) == 4
        and all(type(x) is int for x in bounds)
        and min(bounds[2:]) > 0,
        _NO_WINDOW,
    )
    return row


def _counts(roles):
    require(type(roles) is dict and set(roles) <= _ROLES.keys())
    require(all(type(n) is int and 0 < n <= 4096 for n in roles.values()))
    return tuple((r, roles[r]) for r in _ROLES if r in roles)


def describe(counts):
    return "   ·   ".join(f"{n} {_ROLES[r]}" + ("s" if n != 1 else "") for r, n in counts)


def _plan(counts):
    # A preview only selects a question to check against the final snapshot.
    seen = dict(counts)
    for group, subject in (
        (("page tab", "list", "tree", "table"), "navigation"),
        (("tool bar", "menu bar"), "menus and toolbars"),
        (("push button", "slider"), "available controls"),
    ):
        if any(r in seen for r in group):
            return "Checking " + subject + " against the first reading…"
    return "Checking what the app exposes…"


@dataclass(frozen=True)
class Report:
    counts: tuple
    partial: bool
    different: bool
    sampled_in_motion: bool


def inspect(call, row, verify, progress, on_preview=None):
    """Selection → preview → local planning while travelling → fresh observation."""
    pid, title = row["pid"], row["title"]
    verify()
    picked = call("orb_select_desktop_app", target=_TARGET, pid=pid, title=title)
    require(
        picked.get("read_only") is True
        and picked.get("target") == _TARGET
        and picked.get("pid") == pid
        and picked.get("title") == title,
        _CHANGED,
    )
    verify()
    progress("Requesting a glide and a first reading…")
    first = call("orb_approach_app", target=_TARGET)
    require(
        first.get("status") == "approaching"
        and first.get("target") == _TARGET
        and first.get("arrival_confirmed") is False
        and first.get("execution_authorized") is False
        and first.get("target_effect_performed") is False
    )
    preview = first["preview"]
    before = _counts(preview["roles"])
    verify()
    progress(_plan(before))
    if on_preview is not None:
        on_preview()
    result = call("orb_arrival", target=_TARGET)
    require(
        result.get("target") == _TARGET
        and result.get("status") == "observed"
        and result.get("arrival_confirmed") is True
        and result.get("execution_authorized") is False
        and result.get("target_effect_performed") is False
    )
    last = result["snapshot"]
    x, y, width, height = row["bounds"]
    require(
        last.get("pid") == pid
        and last.get("title") == title
        and last.get("bounds") == row["bounds"]
        and result.get("marker_target") == [x + width // 2, y + height // 2]
        and last.get("read_only") is True
        and last.get("target_effect_performed") is False,
        _CHANGED,
    )
    verify()
    after = _counts(dict(Counter(item["role"] for item in last["elements"] if item["role"] in _ROLES)))
    extra = result.get("during_approach") or {}
    sampled = (
        extra.get("read_only") is True
        and extra.get("state") == "sampled"
        and extra.get("renderer_phase") == "moving"
        and type(extra.get("controls")) is dict
        and extra.get("recheck_required") is True
    )
    return Report(
        after,
        preview.get("partial") is not False or last.get("truncated") is not False or last.get("omitted_sensitive") != 0,
        before != after,
        sampled,
    )


def visit(app, memory, orb_pid, cancel, progress, *, on_preview=None, follow=False):
    binding = launcher._bind(False)

    def check():
        _verify(binding, memory, app.key, cancel)

    check()
    inventory = apps.catalog()
    require(app in inventory, _CHANGED)
    if follow:
        from francis_selected_window import wait_for_window, bound

        point = wait_for_window(binding, app, inventory, check, cancel, progress)
    with client(cancel, orb_pid) as call:
        check()
        windows = call("orb_list_desktop_apps")
        if follow:
            row, verify = bound(binding, point, windows, check)
            return inspect(call, row, verify, progress, on_preview)
        row = _choose(binding, windows, inventory, app, cancel)

        def verify():
            check()
            pair = _identity(binding, row, time.monotonic() + 0.5)
            require(apps.locate(inventory, pair) == app, _CHANGED)

        return inspect(call, row, verify, progress, on_preview)
