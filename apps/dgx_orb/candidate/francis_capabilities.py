"""Short-lived capability IDs only. No tool arguments, results or user text."""

from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time

import francis_activity as activity

LOCAL = {
    "local.public_lookup": "Public lookup",
    "local.browser_open": "Open web page",
    "local.nightly": "Nightly practice",
    "local.daytime": "Daytime practice",
    "local.continuous": "Ongoing practice",
    "local.timing_load": "Prepare Bolt for timing",
    "local.timing_examples": "Study when to speak up",
    "local.timing_fit": "Train Bolt timing weights",
    "local.timing_test": "Test timing on new examples",
    "local.timing_choose": "Decide whether to speak up",
    "local.weight_load": "Prepare Bolt for skill training",
    "local.weight_examples": "Study synthetic requests",
    "local.weight_fit": "Train skill weights",
    "local.weight_test": "Test skill weights",
    "local.weight_store": "Save encrypted training record",
    "local.weight_replay": "Review prior study examples",
    "local.weight_apply": "Use learned check",
    "local.recall": "Recall conversation",
    "local.inference": "Local inference",
    "local.post_report": "Deliver report",
    "local.system_review": "System review",
    "local.orb_move": "Move Orb",
    "local.orb_list_desktop_apps": "List desktop apps",
    "local.orb_select_desktop_app": "Select app",
    "local.orb_observe_app": "Inspect app",
    "local.orb_app_controls": "Read app controls",
    "local.orb_open_browser": "Open browser",
    "local.orb_locate_browser": "Locate browser",
    "local.orb_observe_browser": "Inspect browser",
    "local.orb_browser_targets": "Read page controls",
    "local.orb_navigate": "Navigate browser",
    "local.orb_browser_type": "Type in browser",
    "local.orb_browser_drag": "Drag in browser",
    "local.orb_open_scratchpad": "Open scratchpad",
    "local.orb_post_message": "Post message",
    "local.orb_ask_owner": "Ask owner",
    "local.orb_app_desktop_key": "Press key",
    "local.orb_app_desktop_drag": "Drag on desktop",
    "local.orb_app_desktop_type": "Type on desktop",
    "local.orb_start_takeover": "Begin desktop control",
    "local.orb_end_takeover": "End desktop control",
    "local.orb_app_type": "Type in app",
    "local.orb_app_button": "Press app button",
    "local.orb_app_caret": "Place text cursor",
    "local.orb_app_slider": "Adjust slider",
    "local.orb_approach_app": "Approach app",
    "local.orb_visit_app": "Visit app",
    "local.orb_arrival": "Check arrival",
    "local.orb_explore_dgx": "Inspect Spark",
    "local.orb_click_chrome_icon": "Select Chrome",
}


def _extensions(path):
    """Optional display names only. The bridge independently enforces its tool policy."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1
                or info.st_size > 8192
            ):
                return {}
            names = json.loads(stream.read(8193))
        if type(names) is not list or len(names) > 96:
            return {}
        result = {}
        for name in names:
            if type(name) is not str or not re.fullmatch("orb_[a-z][a-z0-9_]{0,71}", name):
                return {}
            if "local." + name not in LOCAL:
                result["local." + name] = name[4:].replace("_", " ").capitalize()
        return result
    except activity._ERRORS:
        return {}


EXTENSIONS = _extensions(Path(__file__).with_name("francis_capability_tools.json"))
LOCAL.update(EXTENSIONS)
_CATALOG = re.compile(r"[a-z][a-z0-9_]*(?:[.][a-z][a-z0-9_-]*)+")
_FILE = re.compile(r"(cap-[0-9a-f]{32})[.]json")
_LIMIT = 32
_TTL = 150_000_000_000


def _valid(key):
    if type(key) is not str or len(key) > 100:
        return False
    return key in LOCAL if key.startswith("local.") else bool(_CATALOG.fullmatch(key))


def _discard(fd, name):
    try:
        os.unlink(name, dir_fd=fd)
    except activity._ERRORS:
        pass


def _active(fd):
    boot = activity._boot()
    rows = []
    with os.scandir(fd) as entries:
        for index, entry in enumerate(entries):
            if index >= 256:
                break
            match = _FILE.fullmatch(entry.name)
            if not match:
                continue
            try:
                record = activity._load(fd, match[1])
                if type(record) is not list:
                    continue
                saved, key, stamp, pid, start = record
                if (
                    not _valid(key)
                    or type(saved) is not str
                    or type(stamp) is not int
                    or stamp < 0
                    or type(pid) is not int
                    or not 0 < pid < 2**31
                    or type(start) is not int
                    or start < 0
                ):
                    continue
                age = time.clock_gettime_ns(time.CLOCK_BOOTTIME) - stamp
                if saved != boot or age >= _TTL or activity._started(pid) != start:
                    # A unique file per invocation prevents clearing an overlapping call.
                    _discard(fd, entry.name)
                elif age >= 0:
                    rows.append((stamp, key))
                    if len(rows) >= _LIMIT:
                        break
            except activity._ERRORS:
                continue
    return rows


@contextmanager
def running(key):
    """Best effort. Never keep the shared activity lock during the observed action."""
    with ExitStack() as handles:
        try:
            if _valid(key):
                pid = os.getpid()
                start = activity._started(pid)
                if start is not None:
                    try:
                        fd = activity._directory(handles)
                    except FileNotFoundError:
                        try:
                            with ExitStack() as create:
                                activity._directory(create, write=True)
                        except BlockingIOError:
                            pass  # A simultaneous writer created the directory first.
                        fd = activity._directory(handles)
                    if len(_active(fd)) < _LIMIT:
                        name = "cap-" + secrets.token_hex(16)
                        stamp = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                        handles.callback(_discard, fd, name + ".next")
                        handles.callback(_discard, fd, name + ".json")
                        activity._store(fd, name, [activity._boot(), key, stamp, pid, start])
        except activity._ERRORS:
            pass
        yield


def read():
    """Newest first, once per key. The map verifies catalog IDs against the current registry."""
    try:
        with ExitStack() as stack:
            rows = _active(activity._directory(stack))
            return tuple(dict.fromkeys(key for _, key in sorted(rows, reverse=True)))
    except activity._ERRORS:
        return ()
