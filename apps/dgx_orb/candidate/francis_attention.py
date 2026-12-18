"""Connect the verified local foreground sample to one visual-only Orb.

No clicks, titles, document APIs, cursor queries, inference or background chat.
The current window ID is used within one check, never stored in app memory.
"""

from pathlib import Path
import os
import socket
import struct
import time

from francis_apps import catalog, locate, match
from francis_patterns import Patterns
import francis_context as desktop

ROLES = {"design": "Design", "writing": "Writing", "coding": "Coding", "research": "Research", "planning": "Planning"}
MODES = {"free": "Free glide", "purpose": "On app changes", "still": "Stay put", "off": "Pause learning"}


def _foreground(xid, display):
    """Use the already bound GTK display, on its main thread. Fail closed."""
    from gi.repository import Gdk

    screen = Gdk.Screen.get_default()
    if not screen or screen.get_display().get_name().split(".")[0] != display:
        return
    window = screen.get_active_window()
    if not window or window.get_xid() != xid or not window.is_viewable():
        return
    return window


def region(xid, display):
    window = _foreground(xid, display)
    if not window:
        return
    work = window.get_display().get_monitor_at_window(window).get_workarea()
    ok, x, y = window.get_origin()
    if not ok:
        return
    w, h = window.get_width(), window.get_height()
    left, top = max(x, work.x), max(y, work.y)
    right, bottom = min(x + w, work.x + work.width), min(y + h, work.y + work.height)
    if right - left < 180 or bottom - top < 140 or work.width < 340 or work.height < 320:
        return
    return work.x, work.y, work.width, work.height, left, top, right - left, bottom - top


def workspace(display):
    """Only the usable monitor rectangle. Do not invent a foreground app."""
    from gi.repository import Gdk

    screen = Gdk.Screen.get_default()
    if not screen or screen.get_display().get_name().split(".")[0] != display:
        return
    monitor = screen.get_display().get_primary_monitor()
    if not monitor:
        return
    work = monitor.get_workarea()
    if work.width < 340 or work.height < 320:
        return
    return (work.x, work.y, work.width, work.height) * 2


def post(status, area, free=True, *, switched=False):
    """Transient local datagram. An accepted send is not a movement receipt."""
    if not status:
        return False
    pid = status.get("pid")
    glide = status.get("glide") or {}
    if (
        type(pid) is not int
        or pid <= 1
        or status.get("galaxy_open") is not False
        or not isinstance(glide, dict)
        or glide.get("version") != 1
        or glide.get("available") is not True
    ):
        return False
    dest = b"\0francis-glide-v1-" + str(os.getuid()).encode() + b"-" + str(pid).encode()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK) as sock:
            # A negative width marks a single approach without later drift.
            p = list(area or [0] * 8)
            if not free:
                p[2] = -p[2]
            data = struct.pack("!d8i", time.monotonic(), *p)
            # Only a sustained transition. Never transmit an app key, window
            # ID or title. Older overlays continue to get plain rectangles.
            if switched and free and area and glide.get("settle") == 1:
                data += b"\x01"
            return sock.sendto(data, dest) == len(data)
    except (OSError, ValueError, TypeError, struct.error):
        return False


class Attention:
    def __init__(self, root=None):
        self.patterns = Patterns(Path(root or Path.home() / ".local/share/francis/home") / "attention")
        self.items = ()
        self.checked = 0.0
        self.current = None
        self.last = None
        self.state = "Waiting for an eligible app"
        self.sent = False

    def inventory(self, force=False):
        if not self.checked or force or time.monotonic() - self.checked > 300:
            self.items = catalog()
            self.checked = time.monotonic()
        return self.items

    def sense(self, binding):
        """One worker. The same two foreground checks also drive initiative."""
        cfg = self.patterns.config()
        if cfg["mode"] == "off":
            return desktop.Context(reason="Paused"), None
        apps = self.inventory()
        found = []
        editor_unverified = False

        def local(pair, xid):
            nonlocal editor_unverified
            app = locate(apps, pair) or match(apps, pair)
            if pair == ("gnome-text-editor", "gnome-text-editor"):
                # The packaged X11 editor uses a different class from its ID.
                # A launcher conflict or private classification stays quiet.
                editor_unverified = not (
                    app
                    and app.eligible
                    and app.group == "writing"
                    and "org.gnome.texteditor" in app.declared
                    and match(apps, pair) == app
                )
            found.append((app.key if app else None, xid, time.monotonic()))

        sample = desktop.sample(enabled=True, binding=binding, local=local)
        if editor_unverified:
            return desktop.Context(reason="Unrecognized or private app"), None
        if found and cfg["apps"].get(found[0][0]) == "ignore":
            return desktop.Context(reason="Excluded app"), None
        # A bare desktop has no foreground app. Confirm the session separately.
        # A zero window ID is explicitly ineligible for recognition or learning.
        if not found and cfg["mode"] == "free" and sample.reason == "Context unavailable" and desktop.ready(binding):
            return sample, (None, 0, time.monotonic())
        return sample, found[0] if found else None

    def recheck(self, sample, contact, binding):
        """Deliver only the foreground the worker saw. Run once on GTK.
        The XID never becomes part of a visit, a prompt or a log.
        """
        if not contact:
            if sample and not sample.available and sample.quiet:
                return sample, None
            return desktop.Context(reason="Context unavailable"), None
        key, xid, seen = contact
        cfg = self.patterns.config()
        if cfg["mode"] == "off":
            return desktop.Context(reason="Paused"), None
        if key and cfg["apps"].get(key) == "ignore":
            return desktop.Context(reason="Excluded app"), None
        t = time.monotonic()
        if (
            not 0 <= t - seen < 2
            or not sample
            or (sample.available and not 0 <= t - sample.observed <= desktop.MAX_AGE)
        ):
            return desktop.Context(reason="Reading expired"), None
        if not xid:
            # The separate bare-desktop path can glide but cannot initiate.
            if key is None and sample.quiet and not sample.available:
                return sample, contact
            return desktop.Context(reason="Context unavailable"), None
        if not _foreground(xid, binding.display):
            return desktop.Context(reason="Foreground changed"), None
        return sample, contact

    def hold(self, status):
        if self.sent:
            post(status, None)
        self.sent = False

    def pause(self, status, reason="Paused"):
        self.hold(status)
        self.last = self.current = None
        self.state = reason
        self.patterns.reset()

    def observe(self, result, binding, status, busy=False, reply_xid=None):
        sample, contact = result
        cfg = self.patterns.config()
        t = time.monotonic()
        self.current = None
        if cfg["mode"] == "off":
            self.pause(status)
            return
        free = cfg["mode"] == "free" and not busy
        fresh = bool(contact and 0 <= t - contact[2] < 2)
        ignored = bool(fresh and cfg["apps"].get(contact[0]) == "ignore")
        if not fresh or not contact[0] or ignored:
            self.patterns.sample(None, t)
            space = workspace(binding.display) if fresh and free and not contact[0] and not ignored else None
            if space:
                self.sent = post(status, space)
            else:
                self.hold(status)
            self.state = sample.reason if sample.quiet else "Catalog only"
            # Allow a short transition into Reply, never bridge usage pairs.
            if not (contact and reply_xid and contact[1] == reply_xid and 0 <= t - contact[2] < 2):
                self.last = None
            return
        key, xid, seen = contact
        area = region(xid, binding.display)
        if not area:
            self.patterns.sample(None, t)
            self.hold(status)
            self.last = None
            self.state = "Waiting for a stable window"
            return
        confirmed, switched = self.patterns.sample_with_transition(key, seen)
        if not confirmed:
            # Visual steering doesn't turn a brief contact into a learned visit.
            if free:
                self.sent = post(status, area)
            else:
                self.hold(status)
            self.last = None
            self.state = "Checking for a sustained visit"
            return
        self.current = key
        self.last = (key, seen)
        self.state = "Recognized locally"
        if cfg["mode"] == "still" or busy:
            self.hold(status)
        elif switched and free:
            self.sent = post(status, area, True, switched=True)
        else:
            self.sent = post(status, area, cfg["mode"] == "free")

    def approved_role(self):
        if self.last and 0 <= time.monotonic() - self.last[1] <= 60:
            return self.patterns.shared_role(self.last[0], deliberate=True, chat_context=True)

    def insight(self):
        """A descriptive hint. A transition never proves a task or intention."""
        counts, together = self.patterns.counts()
        names = {a.key: a.name for a in self.items}
        pairs = [(n, a, b) for (a, b), n in together.items() if a in names and b in names and n >= 2]
        if pairs:
            n, a, b = max(pairs)
            return f"You switched between {names[a]} and {names[b]} {n} times. Are they part of the same workflow?"
        if counts:
            k = max(counts, key=counts.get)
            if k in names:
                return (
                    f"{names[k]}   ·   {counts[k]} sustained visit"
                    + ("s" if counts[k] != 1 else "")
                    + " in the last 30 minutes."
                )
        return "I’ll wait for a pattern before suggesting a connection."
