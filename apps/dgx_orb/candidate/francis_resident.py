"""Read-only, value-free Francis desktop health. No launch, activation or repair.

A files verdict compares file mtimes to the start of a specific process. It
cannot prove which Python modules are loaded. Service memory and RSS are
different measurements. Only inspect_pair returns identities, to its local
caller while holding the launcher lock; never serialize its result.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import stat
import threading
import time

import francis_launcher as launcher
from orb_bubble_motion import read_live_status, _read_json

_PROC = Path("/proc")
_BUSY = threading.Lock()
_TIMEOUT = 5.0
_UNKNOWN = object()


def _component():
    return dict(
        state="unverified", files="unknown", age_s=None, process_rss_kib=None, memory_bytes=None, limit_bytes=None
    )


def _report():
    return dict(
        state="unverified",
        orb=_component(),
        reply=_component(),
        workers=dict(count=None, files="unknown", process_rss_kib=None),
        status="unverified",
        registered=None,
        stop=None,
        autostart=False,
        desktop=False,
        menu=False,
    )


def _require(value):
    if not value:
        raise RuntimeError("Francis desktop identity is uncertain.")


def _bounded(fn):
    # Keep a stalled local bus or manager off the UI thread. Repeated requests
    # cannot queue more work behind a stalled read. The worker only observes.
    _require(_BUSY.acquire(blocking=False))
    result = []
    done = threading.Event()

    def run():
        try:
            result.append(fn())
        except Exception:
            pass  # Do not relay arbitrary backend text, paths or process data.
        finally:
            _BUSY.release()
            done.set()

    try:
        threading.Thread(target=run, name="francis-health", daemon=True).start()
    except Exception:
        _BUSY.release()
        raise
    _require(done.wait(_TIMEOUT) and result)
    return result[0]


def _entry(path, *, login=False):
    """Only the main Desktop Entry matters. Ignore other launch actions."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o022
                or not 0 < info.st_size <= 16384
            ):
                return False
            data = stream.read(16385)
        if len(data) != info.st_size or b"\0" in data:
            return False
        section = None
        fields = {}
        for raw in data.decode("utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("["):
                if section is None and line != "[Desktop Entry]":
                    return False
                if section is not None and line == "[Desktop Entry]":
                    return False
                section = line
            elif section == "[Desktop Entry]":
                key, sep, value = line.partition("=")
                if not sep or key in fields:
                    return False
                fields[key] = value
        expected = launcher.PYTHON + " -IB " + str(launcher.BUBBLE.with_name("francis_launcher.py"))
        if login:
            expected += " --login"
        return (
            fields.get("Type") == "Application"
            and fields.get("Exec") == expected
            and fields.get("Hidden", "false") == "false"
            and fields.get("DBusActivatable", "false") == "false"
            and (not login or fields.get("X-GNOME-Autostart-enabled") == "true")
        )
    except (OSError, UnicodeError):
        return False


def _stop():
    try:
        (launcher.ORB.parent / "runtime/commands/STOP").lstat()
        return True  # Never follow, read, delete or bypass a STOP marker.
    except FileNotFoundError:
        return False
    except OSError:
        return None


def _status(orb):
    path = launcher.ORB.parent / "runtime/overlay-galaxy-status.json"
    data = read_live_status(path)
    if data is not None:
        if orb and orb is not _UNKNOWN and type(data.get("pid")) is int and data["pid"] == orb[0]:
            return "fresh"
        return "unverified"
    try:
        raw = _read_json(path)
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(raw["updated_at"])).total_seconds()
        if raw.get("kind") == "francis.linux_orb_adapter.status.v1" and raw.get("status") == "ready" and age > 3.0:
            return "stale"
    except FileNotFoundError:
        return "missing"
    except (OSError, TypeError, KeyError, ValueError, OverflowError):
        pass
    return "unverified"


# Only the detailed, explicitly requested desktop check may read these
# disabled state descriptors. Nothing here invokes an action on the controller.
_FLAGS = {"listen": "local-reply-listen", "intro": "local-reply-introduction", "workspace": "local-workspace-chat"}
_ACTIVITY = {
    "layout": "local-presence-health",
    "context": "local-context-ready",
    "review": "local-review-health",
    "bolt": "local-bolt-checks",
}
_LAYOUT = frozenset(("off", "starting", "ready", "waiting", "paused", "error", "stale"))
_REVIEWS = frozenset(("waiting", "checking", "checked", "clear", "paused", "deferred", "stopped"))


def _blank_activity():
    return dict(layout="unknown", context="unknown", review="unknown", checks=None, reused=None, items=None, bolt=None)


def _features(bus, owner, activity=None):
    route = (owner, "/" + launcher.APP_ID.replace(".", "/"), "org.gtk.Actions")
    (listed,) = launcher._bus_call(bus, *route, "List", "()", (), "(as)")
    _require(
        isinstance(listed, (list, tuple))
        and len(listed) <= 256
        and all(type(n) is str for n in listed)
        and len(set(listed)) == len(listed)
    )

    def read(name):
        (descriptor,) = launcher._bus_call(bus, *route, "Describe", "(s)", (name,), "((bgav))")
        enabled, argument, state = descriptor
        _require(enabled is False and argument == "" and isinstance(state, (tuple, list)) and len(state) == 1)
        return state[0]

    if activity is not None:

        def one(key):
            name = _ACTIVITY[key]
            if name not in listed:
                return None
            try:
                return read(name)
            except Exception:
                return None

        for key in ("layout", "context", "review"):
            if _ACTIVITY[key] not in listed:
                activity[key] = "absent"
        layout = one("layout")
        if type(layout) is str and layout in _LAYOUT:
            activity["layout"] = layout
        ready = one("context")
        if type(ready) is bool:
            activity["context"] = "current" if ready else "unavailable"
        review = one("review")

        def valid(row):
            return (
                type(row) in (tuple, list)
                and len(row) == 4
                and type(row[0]) is str
                and row[0] in _REVIEWS
                and all(type(n) is int and 0 <= n < 2**32 for n in row[1:])
                and row[3] <= 256
            )

        if valid(review):
            # The model count is for the current group. Do not combine a
            # new group with the old count if the controller just refreshed.
            count = one("bolt")
            confirm = one("review")
            if valid(confirm) and tuple(review) == tuple(confirm):
                activity.update(review=review[0], checks=review[1], reused=review[2], items=review[3])
                if type(count) is int and 0 <= count <= review[3]:
                    activity["bolt"] = count

    result = {}
    for key, name in _FLAGS.items():
        if name not in listed:
            result[key] = "absent"
            continue
        state = read(name)
        _require(type(state) is bool)
        result[key] = "loaded" if state else "unavailable"
    return result


def _registered(binding, reply, capabilities=None, activity=None):
    # Resolve the unique owner on the selected bus, without autostart,
    # activating it or asking for work or conversation state. No GTK main loop.
    bus = launcher._open_bus(binding.bus)
    manager = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")

    def ask(method, arg, signature):
        (value,) = launcher._bus_call(bus, *manager, method, "(s)", (arg,), signature)
        return value

    try:
        if not ask("NameHasOwner", launcher.APP_ID, "(b)"):
            return False
        owner = ask("GetNameOwner", launcher.APP_ID, "(s)")
        pid = ask("GetConnectionUnixProcessID", owner, "(u)")
        _require(reply and reply is not _UNKNOWN and owner.startswith(":") and pid == reply[0])
        flags = None
        observed = _blank_activity() if activity is not None else None
        if capabilities is not None:
            try:
                flags = _features(bus, owner, observed)
            except Exception:
                pass  # Feature availability stays unknown. Do not infer support.
        _require(ask("GetNameOwner", launcher.APP_ID, "(s)") == owner)
        if activity is not None:
            activity.update(observed)
        if flags is not None:
            capabilities.update(flags)
        return True
    finally:
        bus.close_sync(None)


def _identity(helper, env, name, script, args):
    """Require the exact transient service or positive absence, never guess."""
    try:
        unit = helper._unit(name, env)
        pids = helper._owned_processes(script, env)
        if unit == dict(LoadState="not-found", ActiveState="inactive", SubState="dead", MainPID="0"):
            _require(not pids)
            return None
        pid, token = launcher._unit(env, name)
        _require(
            unit == dict(LoadState="loaded", ActiveState="active", SubState="running", MainPID=str(pid))
            and pids == [pid]
        )
        return pid, token, launcher._process(pid, script, args, env)
    except Exception:
        return _UNKNOWN


def _pair(helper, env):
    orb = _identity(helper, env, launcher.ORB_UNIT, launcher.ORB, ["serve"])
    reply = _identity(helper, env, launcher.BUBBLE_UNIT, launcher.BUBBLE, launcher._bubble_args(env))
    if orb and reply and _UNKNOWN not in (orb, reply) and orb[0] == reply[0]:
        return _UNKNOWN, _UNKNOWN
    return orb, reply


def _small(path, limit=4096):
    with path.open("rb") as stream:
        value = stream.read(limit + 1)
    _require(len(value) <= limit)
    return value


def _lifetime(proc):
    _require(proc.stat().st_uid == os.getuid())
    fields = _small(proc / "stat").rsplit(b")", 1)[1].split()
    _require(fields[19].isdigit() and fields[1].isdigit())
    return fields[19].decode("ascii"), fields[1].decode("ascii")


def _numbers(proc, start, paths):
    _require(_lifetime(proc)[0] == start)
    rate = os.sysconf("SC_CLK_TCK")
    age = time.clock_gettime(time.CLOCK_BOOTTIME) - int(start) / rate
    _require(age >= 0)
    data = dict(age_s=int(age), files="unknown", process_rss_kib=None)
    try:
        newest = max(p.stat().st_mtime for p in paths)
        delta = time.time() - age - newest
        if abs(delta) > 1 / rate:
            data["files"] = "older" if delta < 0 else "installed"
    except (OSError, ValueError):
        pass
    try:
        (row,) = [line.split() for line in _small(proc / "status", 16384).splitlines() if line.startswith(b"VmRSS:")]
        if len(row) == 3 and row[1].isdigit() and row[2] == b"kB":
            data["process_rss_kib"] = int(row[1])
    except (OSError, ValueError, RuntimeError):
        pass
    _require(_lifetime(proc)[0] == start)
    return data


def _service(env, unit):
    result = launcher._control(env, "show", unit, "--property=MemoryCurrent,MemoryMax", "--no-pager")
    _require(result.returncode == 0 and len(result.stdout) < 256)
    rows = result.stdout.splitlines()
    fields = dict(line.split("=", 1) for line in rows)
    _require(len(rows) == 2 and set(fields) == {"MemoryCurrent", "MemoryMax"})

    def number(value):
        if value.isascii() and value.isdigit() and int(value) < 2**64 - 1:
            return int(value)
        return None

    return dict(memory_bytes=number(fields["MemoryCurrent"]), limit_bytes=number(fields["MemoryMax"]))


def _workers():
    # Only own Python processes whose exact entry is the installed desktop
    # bridge and whose parent is Hermes. Never return args, PIDs or paths.
    base = launcher.BUBBLE.parent
    scripts = [
        base / p
        for p in ("orb_agent_mcp.py", "orb_exploration_hub.py", "orb_selected_exploration.py", "orb_message_store.py")
    ]
    prefix = os.fsencode(launcher.PYTHON) + b"\0" + os.fsencode(scripts[0]) + b"\0"
    found = []
    for index, proc in enumerate(_PROC.iterdir()):
        _require(index < 32768)
        if not proc.name.isdecimal():
            continue
        try:
            if proc.stat().st_uid != os.getuid() or _small(proc / "comm", 64).strip() != b"python3":
                continue
            if not (proc / "exe").samefile(launcher.PYTHON):
                continue
            with (proc / "cmdline").open("rb", buffering=0) as stream:
                if stream.read(len(prefix)) != prefix:
                    continue
                raw = stream.read(4097)
            if not raw:
                continue
            _require(len(raw) <= 4096 and raw.endswith(b"\0"))
            if b"--message-bubble" not in raw.split(b"\0"):
                continue
            start, ppid = _lifetime(proc)
            parent = _PROC / ppid
            if parent.stat().st_uid != os.getuid() or _small(parent / "comm", 64).strip() != b"hermes":
                continue
            info = _numbers(proc, start, scripts)
            _require(_lifetime(proc) == (start, ppid))
            found.append(info)
            _require(len(found) <= 64)
        except (FileNotFoundError, ProcessLookupError):
            continue
    versions = {info["files"] for info in found}
    sizes = [info["process_rss_kib"] for info in found]
    return dict(
        count=len(found),
        files="older" if "older" in versions else "installed" if versions == {"installed"} else "unknown",
        process_rss_kib=sum(sizes) if None not in sizes else None,
    )


# Include local imports (also the lazy ones) in the timestamp comparison.
# Static names only. Do not scan the profile, imports of plugins or user files.
_ORB_MODULES = """
activity_field field_reload field_state francis_console francis_glide francis_presence
hive_view linux_orb_galaxy map_briefing map_decision map_history map_paths map_review
map_signals map_story map_work orb_connections orb_gestures orb_gpu_graph orb_growth
orb_hive orb_window_vision
""".split()
_REPLY_MODULES = """
francis_advice_check francis_apps francis_attention francis_autonomy francis_awareness francis_baseline
francis_baseline_store francis_baseline_view francis_bolt francis_bolt_chat
francis_bolt_tools francis_briefing francis_card_channel francis_center francis_companion francis_context
francis_council francis_counsel francis_counsel_view francis_countercheck francis_coverage
francis_coverage_view francis_decision_link francis_decisions francis_discussion francis_evidence
francis_followthrough francis_front francis_guidance francis_handoff_view francis_handoffs francis_history francis_hive_advice
francis_hive_card francis_hive_review francis_home_view francis_horizon francis_initiative
francis_launcher francis_link_review francis_listen francis_local_reply francis_memory_view
francis_moment_view francis_moments francis_now_view francis_outcomes francis_open_apps francis_open_view
francis_pair_context francis_patterns francis_perspective francis_perspective_view francis_placement
francis_plan_review francis_priority francis_recall francis_recap francis_recap_view francis_highlights francis_catch
francis_reading francis_reconsider francis_rehearsal francis_reply_stream francis_resident francis_respite
francis_restore francis_retire francis_retrospective francis_return_links francis_review_view francis_room francis_room_view
francis_run_review francis_run_trail francis_run_view francis_scenario_check francis_scenario_store francis_scenario_view francis_second_reading
francis_selected_window francis_shadow francis_since francis_since_view francis_source_view francis_still
francis_surroundings francis_timing francis_together francis_visit francis_visit_client
francis_unlock francis_unlock_view francis_visit_receipt francis_visit_view francis_voice francis_workspace orb_bubble_motion
orb_chat_widgets orb_desktop_binding orb_desktop_env orb_francis_chat orb_message_bubble
orb_message_store orb_message_surface orb_selected_app_observer orb_window_identity
orb_x11_window_binding
""".split()


def _programs(root, base, modules, full):
    # A partial/legacy installation may not ship optional modules. The full
    # health window reports the version unknown if any expected file is absent.
    paths = set(base)
    for name in modules:
        path = root / (name + ".py")
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                return ()
        except FileNotFoundError:
            if not full:
                continue
        except OSError:
            return ()
        paths.add(path)
    return tuple(paths)


def _measure(report, env, pair, full=False):
    base = launcher.BUBBLE.parent
    reply = [
        base / name
        for name in (
            "orb_message_surface.py",
            "orb_message_bubble.py",
            "francis_reply_stream.py",
            "francis_companion.py",
            "francis_center.py",
            "francis_home_view.py",
        )
    ]
    orb = _programs(launcher.ORB.parent, [launcher.ORB], _ORB_MODULES, full)
    reply = _programs(base, reply, _REPLY_MODULES, full)
    for key, identity, unit, paths in (
        ("orb", pair[0], launcher.ORB_UNIT, orb),
        ("reply", pair[1], launcher.BUBBLE_UNIT, reply),
    ):
        if identity is None or identity is _UNKNOWN:
            continue
        for fn, args in ((_numbers, (_PROC / str(identity[0]), identity[2], paths)), (_service, (env, unit))):
            try:
                report[key].update(fn(*args))
            except Exception:
                pass
    try:
        report["workers"] = _workers()
    except Exception:
        pass


def _collect(binding, env=None, *, detailed=False):
    report = _report()
    verified = launcher._environment(binding)
    details = env is None
    if not details:
        _require(env == verified)
    env = verified
    helper = launcher._helper()
    before = _pair(helper, env)
    previous_stop = _stop()
    if details:
        name = launcher.APP_ID + ".desktop"
        report["autostart"] = _entry(launcher.HOME / ".config/autostart" / name, login=True)
        report["desktop"] = _entry(launcher.HOME / "Desktop" / name)
        report["menu"] = _entry(launcher.HOME / ".local/share/applications" / name)
        _measure(report, env, before, full=detailed)
    flags = dict.fromkeys(_FLAGS, "unknown") if detailed else None
    activity = _blank_activity() if detailed and previous_stop is False and all(before) else None
    try:
        report["registered"] = _registered(binding, before[1], flags, activity)
    except Exception:
        pass
    _require(launcher._environment(binding) == env and _pair(helper, env) == before)
    report["status"] = _status(before[0])
    report["stop"] = _stop()
    _require(previous_stop == report["stop"])
    for key, identity in zip(("orb", "reply"), before):
        report[key]["state"] = (
            "unverified" if identity is _UNKNOWN else "running" if identity is not None else "missing"
        )
    if report["stop"] is True:
        report["state"] = "stopped"
    elif (
        report["stop"] is False
        and _UNKNOWN not in before
        and report["registered"] is (before[1] is not None)
        and (report["status"] == "fresh" if before[0] else report["status"] in ("missing", "stale"))
    ):
        report["state"] = "ready" if all(before) else "partial" if any(before) else "missing"
    if detailed:
        report["activity"] = activity if report["state"] == "ready" and activity else _blank_activity()
        report["features"] = flags if report["state"] == "ready" else dict.fromkeys(_FLAGS, "unknown")
    return report, before


def desktop_report(binding):
    """Opt-in health window and CLI. No calling actions or changing access."""
    try:
        return _bounded(lambda: _collect(binding, detailed=True))[0]
    except Exception:
        return dict(_report(), features=dict.fromkeys(_FLAGS, "unknown"), activity=_blank_activity())


def probe(binding):
    """Public, bounded health snapshot. Never authorizes any action."""
    try:
        return _bounded(lambda: _collect(binding))[0]
    except Exception:
        return _report()


def inspect_pair(binding, env):
    """Call under the launcher's lock immediately before a user-directed start."""
    try:
        _require(env is not None)
        report, pair = _bounded(lambda: _collect(binding, env))
        _require(report["state"] in ("ready", "partial", "missing"))
        return pair
    except Exception:
        raise RuntimeError("The Francis desktop pair could not be verified safely.") from None
