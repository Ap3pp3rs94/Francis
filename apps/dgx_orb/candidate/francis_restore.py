"""Local start of a missing UI component after an explicit choice in Check Francis.

No signal, replacement, profile change, restart, removal or approval response.
Only the existing desktop launcher can create the verified transient units.
"""

from pathlib import Path
import subprocess
import time
import francis_launcher as entry
import francis_resident as resident


class Changed(RuntimeError):
    pass


def state(pair):
    return tuple("running" if part is not None else "missing" for part in pair)


def resume(binding, expected):
    if expected not in (("missing", "missing"), ("running", "missing"), ("missing", "running")):
        raise Changed("No known missing component.")
    env = entry._environment(binding)
    with entry._lock(env):
        helper = entry._helper()
        before = resident.inspect_pair(binding, env)
        if state(before) != expected:
            raise Changed("Francis changed. Refresh to check again.")
        entry.verify_desktop(binding)
        if resident.inspect_pair(binding, env) != before:
            raise Changed("The desktop session changed.")
        if resident._stop() is not False:
            raise Changed("Francis is paused.")
        if before[0] is None:
            if helper._ensure(entry.ORB_UNIT, entry.ORB, ["serve"], env) != "started":
                raise Changed("The Orb could not be started cleanly.")
        if before[1] is None:
            # Follow the normal start order. Recheck identity and STOP
            # before starting Reply, without touching a possible survivor.
            entry.verify_desktop(binding)
            if resident._stop() is not False:
                raise Changed("Francis is paused.")
            if before[0] is not None and resident.inspect_pair(binding, env) != before:
                raise Changed("Orb identity changed.")
            if (
                helper._ensure(entry.BUBBLE_UNIT, entry.BUBBLE, entry._bubble_args(env), env, after=entry.ORB_UNIT)
                != "started"
            ):
                raise Changed("Reply could not be started cleanly.")
        if not helper._wait_ready(env, timeout=15):
            raise Changed("Startup is still unconfirmed.")
        # Registration can trail readiness. Only check registration, never
        # activate a different window as part of the recovery action.
        until = time.monotonic() + 3
        while True:
            try:
                after = resident.inspect_pair(binding, env)
            except RuntimeError:
                if time.monotonic() >= until:
                    raise
                time.sleep(0.12)
                continue
            break
        if None in after or any(a is not None and a != b for a, b in zip(before, after)):
            raise Changed("Francis changed during startup.")
        if after != resident.inspect_pair(binding, env):
            raise Changed("Francis did not remain ready.")
        return "Francis is running. Your other apps were left open."


def open_controls(binding):
    env = entry._environment(binding)
    pair = resident.inspect_pair(binding, env)
    if None in pair:
        raise Changed("Open Francis first.")
    entry._application(binding, pair[1][0], activate=True)
    return "Opened Francis controls."


def open_page(name):
    if name not in ("--health", "--current"):
        raise ValueError
    # Keep a single independent application. A window started from within
    # the UI service may still exit if the operator quits that entire unit.
    from threading import Thread

    script = Path(__file__).resolve().with_name("francis_home.py")
    process = subprocess.Popen(
        [entry.PYTHON, "-IB", str(script), name],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
    )
    Thread(target=process.wait, daemon=True, name="francis-check-window").start()
