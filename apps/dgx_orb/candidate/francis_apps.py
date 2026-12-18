"""Local, read-only catalog of visible desktop applications.

GIO resolves desktop precedence, Hidden, TryExec and OnlyShowIn/NotShowIn.
Only small data records leave this module. No launcher object, command line,
file, window title, contents or active desktop connection is returned or used.
A WM_CLASS match is a hint for local learning, never authority to control an app.
"""

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import unicodedata


@dataclass(frozen=True)
class App:
    key: str
    name: str
    group: str
    eligible: bool
    aliases: tuple[str, ...]
    # Keep literal launcher identities apart from the editor family aliases
    # used by the narrower role classifier. Synthetic callers can omit this.
    declared: tuple[str, ...] = ()


# Positive desktop IDs and class synonyms. Categories or user-provided
# StartupWMClass alone cannot opt an unknown, sensitive or embedded app in.
_KNOWN = {}


def _register(group, *families):
    for family in families:
        names = tuple(family.split())
        for name in names:
            _KNOWN[name] = (group, names)


_register(
    "design",
    "blender org.blender.blender",
    "org.inkscape.inkscape inkscape",
    "org.kde.krita krita krita-user",
    "org.gimp.gimp gimp gimp-3.0 gimp-2.10",
    "org.freecad.freecad freecad",
    "solidcraft io.tangencylabs.solidcraft",
    "libreoffice-draw",
    "libreoffice-impress",
    "org.kde.kdenlive kdenlive",
    "org.darktable.darktable darktable",
    "audacity org.audacityteam.audacity",
)
_register(
    "coding",
    "code com.visualstudio.code",
    "code-oss",
    "codium vscodium",
    "sublime_text sublime-text",
    "kdevelop org.kde.kdevelop",
    "jetbrains-idea",
    "jetbrains-pycharm",
    "jetbrains-clion",
    "jetbrains-webstorm",
    "org.gnome.builder",
)
_register(
    "writing",
    "gnome-text-editor org.gnome.texteditor",
    "org.gnome.gedit gedit",
    "libreoffice-writer",
    "abiword",
    "typora",
)
_register("planning", "libreoffice-calc", "planner")
_register("research", "zotero org.zotero.zotero")
for _product in "ani cad deck design effect fig film light material photo sound texture vector".split():
    _register("design", f"{_product}craft ai.storyteller.{_product}craft")
_register("writing", "wordcraft ai.storyteller.wordcraft")
_register("planning", "gridcraft ai.storyteller.gridcraft")

# Broad local identification never enrolls an app in role inference.
# Private browsing and document viewers have no reliable privacy indicator.
_GROUPS = (
    ("browsing", {"WebBrowser"}),
    ("meeting", {"VideoConference"}),
    ("communication", {"Email", "Chat", "InstantMessaging", "Telephony"}),
    ("system", {"Security", "System", "Settings", "TerminalEmulator", "FileManager"}),
    ("office", {"Office", "Finance", "Database", "Calendar", "Viewer"}),
    ("coding", {"Development"}),
    ("design", {"Graphics"}),
    ("media", {"AudioVideo", "Video", "Audio"}),
    ("network", {"Network"}),
    ("games", {"Game"}),
    ("utilities", {"Utility"}),
)
_PRIVATE = frozenset(
    (
        "WebBrowser",
        "VideoConference",
        "Email",
        "Chat",
        "InstantMessaging",
        "Telephony",
        "Security",
        "TerminalEmulator",
        "FileManager",
        "Finance",
        "Calendar",
        "Database",
        "Viewer",
        "Network",
        "RemoteAccess",
        "System",
        "Settings",
        "FileTransfer",
        "Recorder",
    )
)
_SENSITIVE = re.compile(
    r"mail|chat|messag|wallet|bank|financ|password|private|incognito|"
    r"vault|secret|authenticat|terminal|browser|remote desktop",
    re.I,
)
_CLASS = re.compile(r"[a-zA-Z0-9_.-]{1,64}")


def _label(value):
    if not value or len(value) > 100 or any(unicodedata.category(c).startswith("C") for c in value):
        return None
    text = " ".join(unicodedata.normalize("NFKC", value).split())
    if not text or len(text) > 60 or any(c in text for c in "/\\@<>"):
        return None
    return text


def _roots():
    home = Path.home()
    return (
        home / ".local/share/applications",
        home / ".local/share/flatpak/exports/share/applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
        Path("/usr/share/ubuntu/applications"),
        Path("/usr/share/gnome/applications"),
        Path("/var/lib/snapd/desktop/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
    )


def _trusted(filename, roots):
    path = Path(filename)
    root = next((r for r in roots if path.is_relative_to(r)), None)
    if root is None or ".." in path.parts:
        return False
    # Restrict labels to ordinary owner/system entries. System launchers can
    # link to packaged files elsewhere under /usr. Never follow owner links.
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        if info.st_uid or not path.resolve().is_relative_to("/usr"):
            return False
        info = path.stat()
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_uid in (0, os.getuid())
        and not info.st_mode & stat.S_IWOTH
        and info.st_size <= 256 * 1024
    )


def _entry(item, roots):
    if (
        not item.get_filename()
        or not _trusted(item.get_filename(), roots)
        or item.get_is_hidden()
        or item.get_nodisplay()
        or not item.should_show()
    ):
        return None
    desktop_id = item.get_id()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}\.desktop", desktop_id or ""):
        return None
    ident = desktop_id[:-8].lower()
    if ident.startswith(("chrome-", "brave-", "msedge-", "firefoxpwa-", "userapp-")):
        return None
    label = _label(item.get_name())
    if not label:
        return None
    categories = set((item.get_categories() or "").split(";"))
    group = next((group for group, values in _GROUPS if values & categories), "other")
    startup = (item.get_startup_wm_class() or "").lower()
    if ident in _PACKAGED and startup and not _CLASS.fullmatch(startup):
        return None
    aliases = tuple(sorted({s for s in (ident, startup) if _CLASS.fullmatch(s)}))
    declared = aliases
    eligible = False
    if ident in _KNOWN and not categories & _PRIVATE and not _SENSITIVE.search(label):
        expected, known = _KNOWN[ident]
        if not startup or startup in known:
            group, aliases, eligible = expected, known, True
    key = sha256(("francis.app.v1\0" + desktop_id).encode("ascii")).hexdigest()[:32]
    return App(key, label, group, eligible, aliases, declared)


def catalog() -> tuple[App, ...]:
    """Visible launchers only. No app is launched and no state is persisted."""
    from gi.repository import Gio, GLib

    roots = _roots()
    apps = []
    for item in Gio.AppInfo.get_all():
        if not isinstance(item, Gio.DesktopAppInfo):
            continue
        try:
            app = _entry(item, roots)
        except (OSError, ValueError, TypeError, GLib.Error):
            continue
        if app:
            apps.append(app)
    return tuple(sorted(apps, key=lambda app: (app.name.casefold(), app.key)))


def _pair(wm_class):
    if isinstance(wm_class, str):
        wm_class = (wm_class, wm_class)
    if (
        not isinstance(wm_class, tuple)
        or len(wm_class) != 2
        or not all(isinstance(s, str) and _CLASS.fullmatch(s) for s in wm_class)
    ):
        return None
    return tuple(s.lower() for s in wm_class)


def match(apps, wm_class) -> App | None:
    """An unambiguous, eligible app for the reviewed-role path only."""
    pair = _pair(wm_class)
    if not pair:
        return None
    instance, cls = pair
    found = [a for a in apps if cls in a.aliases]
    if len(found) != 1 or not found[0].eligible:
        return None
    app = found[0]
    if instance in app.aliases:
        return app if sum(instance in a.aliases for a in apps) == 1 else None
    if (instance == "libreoffice" and cls.startswith("libreoffice-")) or (instance == "navigator" and cls == "zotero"):
        return app
    return None


def _ours(identity):
    return identity.startswith(("org.francis.", "francis_", "francis-", "orb_message_")) or identity in (
        "francis",
        "francisorb",
        "linux_orb_galaxy.py",
    )


# Verified against the packaged GNOME launchers and running X11 apps.
# Only supplement the exact desktop ID when no other class was declared.
# Keep both fields of the observed pair and count conflicts with every app.
_PACKAGED = {
    "org.gnome.texteditor": "gnome-text-editor",
    "org.gnome.calculator": "gnome-calculator",
}


def _identities(app):
    names = app.declared or app.aliases
    if len(app.declared) == 1 and app.declared[0] in _PACKAGED:
        return names + (_PACKAGED[app.declared[0]],)
    # GNOME registers the Snap launcher under the exported desktop file ID.
    # Firefox still uses Navigator / firefox on X11. If native Firefox is
    # also installed, the shared class is ambiguous and cannot be resolved.
    return names + ("firefox",) if "firefox_firefox" in names else names


def locate(apps, wm_class) -> App | None:
    """Resolve an app for a local glance, independently of its role eligibility.

    Require an exact launcher class. Different instance names occur on X11,
    but an instance identifying another app is a conflict. Browser windows
    require a recognized pair, to avoid guessing about embedded web apps.
    This reveals nothing about the active document, site, or privacy mode.
    """
    pair = _pair(wm_class)
    if not pair or any(_ours(name) for name in pair):
        return None
    instance, cls = pair
    rows = [(app, _identities(app)) for app in apps]
    found = [(app, names) for app, names in rows if cls in names]
    if len(found) != 1:
        return None
    app, names = found[0]
    if cls in _PACKAGED.values() and cls not in app.declared and (not isinstance(wm_class, tuple) or instance != cls):
        return None
    if any(_ours(name) for name in names):
        return None
    if any(instance in other_names for other, other_names in rows if other is not app):
        return None
    if app.group == "browsing" and instance not in names:
        if instance != "navigator" or cls not in ("firefox", "firefox-esr", "firefox_firefox"):
            return None
    return app
