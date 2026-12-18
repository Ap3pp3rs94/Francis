#!/usr/bin/python3
"""Open Francis Home from the existing Francis icon on this local desktop."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import francis_launcher as launcher
from orb_bubble_motion import read_live_status
from francis_workspace import Workspace, rehearse


def attached(
    binding, env, pair, *, activate=False, current=False, presence=False, scenarios=False, reply=False, map_link=False
):
    """Only address the verified owner. Opening the view never authorizes a task."""
    bus = launcher._open_bus(binding.bus)
    call = launcher._bus_call
    manager = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
    try:
        (owner,) = call(bus, *manager, "GetNameOwner", "(s)", (launcher.APP_ID,), "(s)")
        (pid,) = call(bus, *manager, "GetConnectionUnixProcessID", "(s)", (owner,), "(u)")
        if not owner.startswith(":") or pid != pair[1][0]:
            raise RuntimeError("The Francis controller changed.")
        route = (owner, "/" + launcher.APP_ID.replace(".", "/"), "org.gtk.Actions")
        (actions,) = call(bus, *route, "List", "()", (), "(as)")
        if "home" not in actions or (current and "home-workspace-v2" not in actions):
            return False
        if presence and "home-windows-v4" not in actions:
            return False
        if scenarios and "home-scenarios-v5" not in actions:
            return False
        if reply and "home-reply-v6" not in actions:
            return False
        if map_link and "home-map-v7" not in actions:
            return False
        if activate:
            launcher.verify_desktop(binding)
            if launcher._pair(env) != pair:
                raise RuntimeError("Francis changed. Open it again.")
            call(bus, *route, "Activate", "(sava{sv})", ("home", [], {}), "()")
        return True
    finally:
        bus.close_sync(None)


def check(model):
    v = model.snapshot("default")
    result = rehearse(v)
    roles = len(model.review(v, v["open"][0]["id"])["roles"]) if v["open"] else 0
    return dict(
        state=v["state"],
        records=len(v["cases"]),
        open=len(v["open"]),
        checks=roles,
        blocked=sum(r["state"] == "blocked" for r in result.values()),
        unverified=sum(r["state"] == "unknown" for r in result.values()),
        links=sum(len(r["depends"]) for r in v["cases"]),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--health", action="store_true")
    mode.add_argument("--current", action="store_true")
    args = parser.parse_args()
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib, Gio

    binding = None
    try:
        binding = launcher._bind(False)
        env = launcher._environment(binding)
        if args.health:
            from francis_resident import desktop_report

            if args.check:
                print(json.dumps(desktop_report(binding), sort_keys=True))
                return 0
            os.environ.update(launcher.verify_desktop(binding), GDK_BACKEND="x11")
            os.environ.pop("WAYLAND_DISPLAY", None)
            from francis_health import show

            return show(binding)
        from francis_home_view import Home

        if not args.check and not args.current:
            launcher.launch(binding, login=True)
        launcher.launch(binding, check=True)
        pair = launcher._pair(env)
        native = attached(
            binding,
            env,
            pair,
            activate=not args.check,
            current=True,
            presence=True,
            scenarios=True,
            reply=True,
            map_link=True,
        )
        model = Workspace()
        if args.check:
            print(
                json.dumps(dict(**check(model), controller_home=native, entry="paired" if native else "desktop action"))
            )
            return 0
        if native:
            return 0
        # An older conversation may contain an unsent draft. Leave its
        # process alone and host the same view until the next normal start.
        os.environ.update(launcher.verify_desktop(binding), GDK_BACKEND="x11")
        app = Gtk.Application(application_id="org.francis.LocalHomeV7", flags=Gio.ApplicationFlags.FLAGS_NONE)
        current = []

        def activate(_):
            if current and not current[0].closed:
                current[0].present()
                return

            def read():
                data = read_live_status(launcher.ORB.parent / "runtime/overlay-galaxy-status.json")
                return data if data and data.get("pid") == pair[0][0] else None

            def controls():
                try:
                    if launcher._pair(env) != pair:
                        raise RuntimeError("Francis changed.")
                    launcher._application(binding, pair[1][0], activate=True)
                except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired):
                    current[0].footer.set_text("Reopen Francis from your desktop to reconnect.")

            current[:] = [Home(model, app=app, read=read, controls=controls)]
            current[0].window.get_titlebar().set_subtitle(
                "Local view   ·   Reply remains in the running Francis window"
            )

        app.connect("activate", activate)
        return app.run([sys.argv[0]])
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired, GLib.Error) as exc:
        print("Francis Home could not verify its desktop or local sources.", type(exc).__name__, file=sys.stderr)
        if binding and not args.check:
            launcher._dialog(binding, "Open Francis again from your local desktop.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
