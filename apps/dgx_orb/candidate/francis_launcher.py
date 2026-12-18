#!/usr/bin/python3
"""Launch Francis on the explicit local Xorg session, or inspect its UI pair."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import importlib.util
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import threading
import time


# Bind host tools to the login account even when tests isolate preferences via HOME.
ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from orb_desktop_binding import verify_desktop  # noqa: E402
from orb_desktop_env import bind_explicit_desktop  # noqa: E402
from orb_bubble_motion import read_live_status  # noqa: E402

HOME = ACCOUNT_HOME
BRIDGE = HOME / ".local/share/francis/orb-desktop-bridge"
HELPER = BRIDGE / "signin/orb-signin-start.py"
ORB = HOME / ".hermes/profiles/francis/artifacts/orb-artcraft/linux_orb_galaxy.py"
BUBBLE = BRIDGE / "candidate/orb_message_surface.py"
ORB_UNIT = "francis-orb-observatory.service"
BUBBLE_UNIT = "francis-orb-message-bubble.service"
APP_ID = "org.francis.OrbCenter"
SYSTEMCTL = "/usr/bin/systemctl"
PYTHON = "/usr/bin/python3"


class LaunchError(RuntimeError):
    pass


class _Pending(LaunchError):
    """The controller may not yet have registered on the selected bus."""


def _helper():
    info = HELPER.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise LaunchError("The Francis start helper is not an owned, trusted file.")
    spec = importlib.util.spec_from_file_location("francis_ui_start", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if (module.ORIGINAL, module.BUBBLE, module.ORB_UNIT, module.BUBBLE_UNIT) != (ORB, BUBBLE, ORB_UNIT, BUBBLE_UNIT):
        raise LaunchError("The Francis start helper targets another installation.")
    return module


def _bind(login):
    display, bus, auth = (os.environ.get(k) for k in ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY"))
    if not display or not bus or not auth:
        raise LaunchError("Open Francis from your local Ubuntu on Xorg desktop.")
    for attempt in range(10 if login else 1):
        try:
            return bind_explicit_desktop(display=display, bus=bus, xauthority=auth)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
            if attempt == 9 or not login:
                raise LaunchError("Could not verify the active local Xorg desktop.") from None
            time.sleep(1)


def _environment(binding):
    uid = os.getuid()
    runtime = Path("/run/user") / str(uid)
    if HOME.stat().st_uid != uid or os.environ.get("XDG_RUNTIME_DIR") != str(runtime):
        raise LaunchError("Francis requires the original desktop user and runtime directory.")
    info = runtime.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
        raise LaunchError("The desktop runtime directory is not private.")
    return {
        "HOME": str(HOME),
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "XDG_RUNTIME_DIR": str(runtime),
        **verify_desktop(binding),
    }


@contextmanager
def _lock(env):
    path = Path(env["XDG_RUNTIME_DIR"]) / "francis-orb-signin.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077:
            raise LaunchError("The Francis startup lock is not private.")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LaunchError("Francis is already starting or closing. Please try again shortly.") from None
        yield
    finally:
        os.close(fd)


def _bubble_args(env):
    return ["--display", env["DISPLAY"], "--bus", env["DBUS_SESSION_BUS_ADDRESS"], "--xauthority", env["XAUTHORITY"]]


def _control(env, *args):
    return subprocess.run([SYSTEMCTL, "--user", *args], env=env, capture_output=True, text=True, timeout=5, check=False)


def _unit(env, name):
    expected = {"Id": name, "LoadState": "loaded", "ActiveState": "active", "SubState": "running", "Transient": "yes"}
    keys = (*expected, "MainPID", "InvocationID")
    result = _control(env, "show", name, "--property=" + ",".join(keys), "--no-pager")
    if result.returncode or len(result.stdout) > 4096:
        raise LaunchError("Could not inspect " + name)
    props = {}
    for line in result.stdout.splitlines():
        key, sep, value = line.partition("=")
        if not sep or key in props or key not in keys:
            raise LaunchError("Ambiguous service identity for " + name)
        props[key] = value
    if (
        any(props.get(k) != v for k, v in expected.items())
        or not re.fullmatch(r"[1-9][0-9]{0,8}", props.get("MainPID", ""))
        or not re.fullmatch(r"[0-9a-f]{32}", props.get("InvocationID", ""))
    ):
        raise LaunchError("Expected a running transient Francis UI service for " + name)
    return int(props["MainPID"]), props["InvocationID"]


def _process(pid, script, argv, env):
    """Verify the exact script, interpreter, owner, desktop and process lifetime."""
    proc = Path("/proc") / str(pid)
    if proc.stat().st_uid != os.getuid() or not (proc / "exe").samefile(PYTHON):
        raise LaunchError("The Francis UI process has a different owner or interpreter.")
    cmd = (proc / "cmdline").read_bytes().split(b"\0")
    if cmd != [os.fsencode(s) for s in (PYTHON, script, *argv)] + [b""]:
        raise LaunchError("The Francis UI command differs from this installation.")
    required = ("DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY")
    addresses = [
        (k, v)
        for item in (proc / "environ").read_bytes().split(b"\0")
        for k, _, v in [item.partition(b"=")]
        if k in (b"DISPLAY", b"DBUS_SESSION_BUS_ADDRESS", b"XAUTHORITY")
    ]
    if sorted(addresses) != sorted((os.fsencode(k), os.fsencode(env[k])) for k in required):
        raise LaunchError("The Francis UI belongs to another desktop.")
    fields = (proc / "stat").read_text().rsplit(")", 1)[-1].split()
    if len(fields) < 20 or not fields[19].isdigit():
        raise LaunchError("The Francis UI process identity is incomplete.")
    return fields[19]


def _pair(env, *, own_bubble=False):
    orb, bubble = _unit(env, ORB_UNIT), _unit(env, BUBBLE_UNIT)
    if orb[0] == bubble[0] or (own_bubble and bubble[0] != os.getpid()):
        raise LaunchError("Only this desktop’s running Francis bubble can close the UI.")
    return (
        (*orb, _process(orb[0], ORB, ["serve"], env)),
        (*bubble, _process(bubble[0], BUBBLE, _bubble_args(env), env)),
    )


def _explain(exc):
    if isinstance(exc, (LaunchError, RuntimeError)):
        return str(exc)[:240]
    if isinstance(exc, subprocess.TimeoutExpired):
        return "The local service manager did not respond in time."
    return "Could not verify the Francis UI files or this desktop session."


def _stop_group(env, pair):
    """Identify the two-unit stop transaction before asking systemd to enqueue it.

    A systemctl child of Reply can die with its caller before a second StopUnit
    request reaches the manager. The sign-in launcher binds Reply to the Orb,
    so use that existing relationship to enqueue both stops in one request.
    """
    empty = ("ConsistsOf", "RequiredBy", "RequisiteOf", "PropagatesStopTo", "UpheldBy", "OnSuccess", "OnFailure")
    for (pid, token, _), name in zip(pair, (ORB_UNIT, BUBBLE_UNIT), strict=True):
        expected = dict.fromkeys(empty, "")
        expected.update(
            Id=name,
            MainPID=str(pid),
            InvocationID=token,
            Restart="no",
            BoundBy=BUBBLE_UNIT if name == ORB_UNIT else "",
            BindsTo=ORB_UNIT if name == BUBBLE_UNIT else "",
        )
        keys = (*expected, "After")
        result = _control(env, "show", name, "--property=" + ",".join(keys), "--no-pager")
        if result.returncode or len(result.stdout) > 16384:
            raise LaunchError("Could not check how Francis will close.")
        values = {}
        for line in result.stdout.splitlines():
            key, sep, value = line.partition("=")
            if not sep or key in values or key not in keys:
                raise LaunchError("Ambiguous Francis service relationship.")
            values[key] = value
        after = values.pop("After", None)
        if values != expected or after is None or (name == BUBBLE_UNIT and ORB_UNIT not in after.split()):
            raise LaunchError("The Francis windows are no longer linked as expected. Check Francis.")


def stop(binding):
    """Bubble thread entry point. Request only the verified pair, never a restart."""
    try:
        env = _environment(binding)
        with _lock(env):
            before = _pair(env, own_bubble=True)
            _stop_group(env, before)
            verify_desktop(binding)
            if _pair(env, own_bubble=True) != before:
                raise LaunchError("A Francis UI process changed during verification. Close cancelled.")
            request = _control(env, "--no-block", "stop", ORB_UNIT)
            if request.returncode:
                raise LaunchError("The desktop service manager refused to close Francis.")
        return True, "Francis close requested."
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        return False, _explain(exc)


def _bus_call(bus, destination, path, interface, method, signature, arguments, reply):
    from gi.repository import Gio, GLib

    return bus.call_sync(
        destination,
        path,
        interface,
        method,
        GLib.Variant(signature, arguments),
        GLib.VariantType.new(reply),
        Gio.DBusCallFlags.NO_AUTO_START,
        1500,
        None,
    ).unpack()


def _open_bus(address):
    from gi.repository import Gio

    flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
    # call_sync has its own timeout, but the initial authentication does not.
    cancel = Gio.Cancellable()
    timer = threading.Timer(2.0, cancel.cancel)
    timer.daemon = True
    timer.start()
    try:
        return Gio.DBusConnection.new_for_address_sync(address, flags, None, cancel)
    finally:
        timer.cancel()


def _application(binding, bubble_pid, *, activate):
    # Resolve a unique bus name first. Sending Activate to a well-known name
    # could otherwise wake another owner if the application exits mid-check.
    from gi.repository import GLib

    manager = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
    bus = None
    try:
        bus = _open_bus(binding.bus)
        for attempt in range(12):
            (has_name,) = _bus_call(bus, *manager, "NameHasOwner", "(s)", (APP_ID,), "(b)")
            if has_name:
                break
            if not activate or attempt == 11:
                raise _Pending("The Francis window has not registered on this desktop.")
            time.sleep(0.15)
        (owner,) = _bus_call(bus, *manager, "GetNameOwner", "(s)", (APP_ID,), "(s)")
        (pid,) = _bus_call(bus, *manager, "GetConnectionUnixProcessID", "(s)", (owner,), "(u)")
        (current,) = _bus_call(bus, *manager, "GetNameOwner", "(s)", (APP_ID,), "(s)")
        if not owner.startswith(":") or current != owner or pid != bubble_pid:
            raise LaunchError("The registered Francis window belongs to a different process.")
        verify_desktop(binding)
        if activate:
            _unpaused()
            _bus_call(
                bus,
                owner,
                "/" + APP_ID.replace(".", "/"),
                "org.freedesktop.Application",
                "Activate",
                "(a{sv})",
                ({},),
                "()",
            )
    except GLib.Error:
        raise _Pending("The Francis control window could not be reached on this desktop.") from None
    finally:
        if bus is not None:
            try:
                bus.close_sync(None)
            except GLib.Error:
                pass


def _unpaused():
    # Even a dangling marker is a pause. Never consume it during sign-in.
    try:
        (ORB.parent / "runtime/commands/STOP").lstat()
    except FileNotFoundError:
        return
    except OSError:
        raise LaunchError("The Francis pause state could not be verified.") from None
    raise LaunchError("Francis is paused. Check Francis before starting again.")


def _prior(helper, env):
    """Identify both survivors before starting either missing component."""
    before = []
    for unit, script, argv in ((ORB_UNIT, ORB, ["serve"]), (BUBBLE_UNIT, BUBBLE, _bubble_args(env))):
        pids = helper._owned_processes(script, env)
        if not pids:
            before.append(None)
            continue
        try:
            pid, token = _unit(env, unit)
            if pids != [pid]:
                raise LaunchError()
            before.append((pid, token, _process(pid, script, argv, env)))
        except (LaunchError, OSError):
            raise LaunchError("An existing Francis process could not be verified. It was left running.") from None
    return tuple(before)


def _fresh(pid):
    data = read_live_status(ORB.parent / "runtime/overlay-galaxy-status.json")
    return data is not None and type(data.get("pid")) is int and data["pid"] == pid


def _ready(helper, binding, env, before=(None, None), *, timeout):
    """Wait for the first pair, then never follow a replacement during verification."""
    deadline = time.monotonic() + timeout
    pair = None
    while time.monotonic() < deadline:
        _unpaused()
        try:
            observed = _pair(env)
        except (LaunchError, FileNotFoundError):
            if pair is not None:
                raise
        else:
            if (
                any(old is not None and old != now for old, now in zip(before, observed))
                or pair is not None
                and pair != observed
            ):
                raise LaunchError("The Francis UI changed during startup.")
            pair = observed
            if _fresh(pair[0][0]):
                try:
                    _application(binding, pair[1][0], activate=False)
                except _Pending:
                    pass
                else:
                    if time.monotonic() >= deadline:
                        break
                    if _prior(helper, env) != pair:
                        raise LaunchError("The Francis UI changed during verification.")
                    verify_desktop(binding)
                    if _fresh(pair[0][0]):
                        _unpaused()
                        if time.monotonic() < deadline:
                            return pair
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.18, remaining))
    raise LaunchError("Could not verify a ready Orb and registered Francis window.")


def _start(helper, binding, env):
    verify_desktop(binding)
    _unpaused()
    orb = helper._ensure(ORB_UNIT, ORB, ["serve"], env)
    if orb not in ("started", "existing_unit"):
        raise LaunchError("The existing Orb is unmanaged. It was left running.")
    verify_desktop(binding)
    _unpaused()
    bubble = helper._ensure(BUBBLE_UNIT, BUBBLE, _bubble_args(env), env, after=ORB_UNIT)
    if bubble not in ("started", "existing_unit"):
        raise LaunchError("The existing Francis window is unmanaged. It was left running.")
    return orb, bubble


def launch(binding, *, login=False, check=False):
    if login and check:
        raise LaunchError("Choose login or read-only verification.")
    env = _environment(binding)
    helper = _helper()
    if check:
        # Read-only. No lock creation, launch, activation or automatic bus start.
        _ready(helper, binding, env, timeout=2)
        return "Verified both transient Francis UI services, fresh Orb status and registered control window."
    with _lock(env):
        _unpaused()
        before = _prior(helper, env)
        states = _start(helper, binding, env)
        pair = _ready(helper, binding, env, before, timeout=20)
        if not login:
            _application(binding, pair[1][0], activate=True)
        return "Francis UI ready · " + " / ".join(states)


def _dialog(binding, reason):
    # Never fall through to another display if the selected session has expired.
    os.environ.update(verify_desktop(binding))
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    if Gtk.init_check([])[0]:
        dialog = Gtk.MessageDialog(
            message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE, text="Francis could not open"
        )
        dialog.format_secondary_text(reason)
        dialog.run()
        dialog.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--login", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    binding = None
    try:
        binding = _bind(args.login)
        print(launch(binding, login=args.login, check=args.check), flush=True)
        return 0
    except (OSError, RuntimeError, ValueError, ImportError, subprocess.TimeoutExpired) as exc:
        reason = _explain(exc)
        print(reason, file=sys.stderr)
        if binding and not args.login and not args.check:
            try:
                _dialog(binding, reason)
            except (OSError, RuntimeError, ValueError, ImportError):
                pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
