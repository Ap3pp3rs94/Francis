"""One opt-in GNOME/Xorg foreground category. No watchers or history.

Use on the existing desktop worker only, with a frozen verified binding. The
result describes an app category, not a user's task, document or availability.
No window ID, raw class, title or idle duration is retained in the result.
"""

from dataclasses import dataclass
import os
import re
import subprocess
import time

from orb_desktop_binding import DesktopBinding, verify_desktop, verify_server_identity

IDLE_MS = 180_000
MAX_AGE = 3.0
BUDGET = 1.25
_ALLOW = frozenset(("design", "writing", "coding", "planning", "research"))
_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C"}
_ACTIVE = re.compile(rb"_NET_ACTIVE_WINDOW\(WINDOW\): window id # (0x[0-9a-fA-F]{1,8})(?:, 0x0)?")
_WM = re.compile(rb'WM_CLASS\(STRING\) = "([a-zA-Z0-9_.-]{1,64})", "([a-zA-Z0-9_.-]{1,64})"')

# Positive matches only. The two WM_CLASS fields are instance and class. An
# unknown instance of a familiar app might be a dialog, embedded site or PWA.
_GROUPS = {
    "design": (
        "blender",
        "inkscape",
        "org.inkscape.inkscape",
        "krita",
        "org.kde.krita",
        "gimp",
        "gimp-3.0",
        "freecad",
        "solidcraft",
        "texturecraft",
    ),
    "writing": ("org.gnome.texteditor", "gedit", "org.gnome.gedit", "libreoffice-writer", "abiword", "typora"),
    "coding": (
        "code",
        "code-oss",
        "vscodium",
        "codium",
        "sublime_text",
        "kdevelop",
        "jetbrains-idea",
        "jetbrains-pycharm",
        "jetbrains-clion",
        "jetbrains-webstorm",
        "org.gnome.builder",
        "codex",
    ),
    "planning": ("org.gnome.calendar", "gnome-calendar", "libreoffice-calc", "planner"),
    "research": ("zotero", "evince", "org.gnome.evince", "org.gnome.papers", "okular"),
    "browsing": (
        "google-chrome",
        "chromium",
        "chromium-browser",
        "firefox",
        "firefox-esr",
        "microsoft-edge",
        "brave-browser",
        "vivaldi-stable",
        "org.gnome.epiphany",
    ),
    "meeting": ("zoom", "zoom.us", "teams", "teams-for-linux", "webex"),
}
_CLASSES = {(name, name): group for group, names in _GROUPS.items() for name in names}
_CLASSES.update(
    {
        ("navigator", "firefox"): "browsing",
        ("navigator", "firefox-esr"): "browsing",
        ("navigator", "zotero"): "research",
        ("libreoffice", "libreoffice-writer"): "writing",
        ("libreoffice", "libreoffice-calc"): "planning",
        ("gedit", "org.gnome.gedit"): "writing",
        ("gnome-text-editor", "org.gnome.texteditor"): "writing",
        ("gnome-text-editor", "gnome-text-editor"): "writing",
        ("inkscape", "org.inkscape.inkscape"): "design",
        ("krita", "org.kde.krita"): "design",
        ("evince", "org.gnome.evince"): "research",
        ("gnome-calendar", "org.gnome.calendar"): "planning",
        ("zoom", "zoom.us"): "meeting",
    }
)


@dataclass(frozen=True)
class Context:
    category: str = "unknown"
    reason: str = "Off"
    available: bool = False
    quiet: bool = True
    observed: float = 0.0

    def permits(self):
        """Suitability hint only. Never grants an action or overrides user policy."""
        return (
            self.available
            and not self.quiet
            and self.category in _ALLOW
            and 0 <= time.monotonic() - self.observed <= MAX_AGE
        )


class _Unavailable(Exception):
    pass


def _read(args, deadline, env=None):
    left = deadline - time.monotonic()
    if left <= 0:
        raise _Unavailable
    result = subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env or _ENV,
        timeout=min(0.35, left),
        check=False,
    )
    if result.returncode or len(result.stdout) > 512:
        raise _Unavailable
    return result.stdout.removesuffix(b"\n")


def _session(binding, deadline):
    """Require logind AND the existing GNOME session to affirm awake, unlocked."""
    names = ("Id", "User", "Active", "Type", "Remote", "Class", "Seat", "LockedHint", "IdleHint")
    status = _read(
        ["/usr/bin/loginctl", "show-session", binding.session_id, *("--property=" + k for k in names)], deadline
    )
    values = {}
    for line in status.decode("ascii").splitlines():
        key, sep, value = line.partition("=")
        if not sep or key in values or key not in names:
            raise _Unavailable
        values[key] = value
    expected = {
        "Id": binding.session_id,
        "User": str(os.getuid()),
        "Active": "yes",
        "Type": "x11",
        "Remote": "no",
        "Class": "user",
    }
    if any(values.get(k) != v for k, v in expected.items()) or not values.get("Seat"):
        raise _Unavailable
    if values.get("LockedHint") != "no":
        return "Unlock unconfirmed"
    if values.get("IdleHint") != "no":
        return "Activity unconfirmed"
    # Explicit local bus. Do not ask D-Bus to start missing services.
    call = [
        "/usr/bin/busctl",
        "--address=" + binding.bus,
        "--auto-start=no",
        "--allow-interactive-authorization=no",
        "--timeout=300ms",
        "--no-pager",
        "call",
    ]
    screen = _read(
        call + ["org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver", "GetActive"], deadline
    )
    if screen != b"b false":
        return "Unlock unconfirmed"
    idle = _read(
        call
        + [
            "org.gnome.Mutter.IdleMonitor",
            "/org/gnome/Mutter/IdleMonitor/Core",
            "org.gnome.Mutter.IdleMonitor",
            "GetIdletime",
        ],
        deadline,
    )
    if not re.fullmatch(rb"t [0-9]{1,20}", idle):
        raise _Unavailable
    if int(idle[2:]) >= IDLE_MS:
        return "Idle"
    return ""


def _foreground(display, xauthority, deadline, *, lookup=None):
    """Query two named X properties only. No client list, titles or focus edits."""
    if not re.fullmatch(r":[0-9]{1,5}", display) or not os.path.isabs(xauthority):
        raise _Unavailable
    env = dict(_ENV, DISPLAY=display, XAUTHORITY=xauthority)
    xprop = ["/usr/bin/xprop", "-display", display]

    def active():
        raw = _read(xprop + ["-root", "-len", "8", "_NET_ACTIVE_WINDOW"], deadline, env)
        match = _ACTIVE.fullmatch(raw)
        if not match or not int(match[1], 16):
            raise _Unavailable
        return match[1].decode("ascii")

    xid = active()
    pair = _WM.fullmatch(_read(xprop + ["-id", xid, "-len", "160", "WM_CLASS"], deadline, env))
    if not pair or active() != xid:
        raise _Unavailable
    keys = tuple(value.decode("ascii").lower() for value in pair.groups())
    if lookup is not None:
        lookup(keys, int(xid, 16))
    return _CLASSES.get(keys, "unknown")


_ERRORS = (_Unavailable, KeyError, OSError, RuntimeError, TypeError, ValueError, subprocess.SubprocessError)


def _explicit(binding):
    return (
        isinstance(binding, DesktopBinding)
        and isinstance(binding.display, str)
        and re.fullmatch(r":[0-9]{1,5}", binding.display)
        and isinstance(binding.session_id, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", binding.session_id)
    )


def _verified(binding):
    env = verify_desktop(binding)
    if (
        not isinstance(env, dict)
        or env.get("DISPLAY") != binding.display
        or env.get("XAUTHORITY") != binding.xauthority
    ):
        raise _Unavailable
    return env


def ready(binding):
    """Only for enabled, pending reminders. No app, window or content lookup."""
    if not _explicit(binding):
        return False
    deadline = time.monotonic() + BUDGET
    try:
        _verified(binding)
        return (
            not _session(binding, deadline) and verify_server_identity(binding) is True and time.monotonic() <= deadline
        )
    except _ERRORS:
        return False


def sample(*, enabled=False, binding=None, local=None):
    """One bounded sample. Disabled callers never touch X11, D-Bus or logind."""
    if enabled is not True:
        return Context()
    if not _explicit(binding):
        return Context(reason="Desktop unverified")
    start = time.monotonic()
    deadline = start + BUDGET
    try:
        env = _verified(binding)
        quiet = _session(binding, deadline)
        if quiet:
            return Context(reason=quiet)
        candidate = []
        args = (env["DISPLAY"], env["XAUTHORITY"], deadline)
        category = (
            _foreground(*args)
            if local is None
            else _foreground(*args, lookup=lambda pair, xid: candidate.append((pair, xid)))
        )
        quiet = _session(binding, deadline)
        if quiet:
            return Context(reason=quiet)
        if verify_server_identity(binding) is not True or time.monotonic() > deadline:
            raise _Unavailable
    except _ERRORS:
        return Context(reason="Context unavailable")
    # Only the optional owner-local matcher sees a transient class pair. The
    # caller never receives it during a lock, binding change or session failure.
    if candidate:
        local(*candidate[0])
    if category == "unknown":
        return Context(reason="Unrecognized or private app")
    # A private browser shares its class with ordinary windows. Never treat
    # either as interruptible. A meeting app is not proof a call is underway.
    if category == "browsing":
        return Context(category, "Browser privacy", True, True, start)
    if category == "meeting":
        return Context(category, "Meeting app", True, True, start)
    return Context(category, "App category only", True, category not in _ALLOW, start)
