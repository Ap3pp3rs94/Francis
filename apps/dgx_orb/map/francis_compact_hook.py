"""Add a paint-only pass to the running Orb's compact GTK window."""

import sys
import threading
import time
import weakref

_TITLE = "Francis Orb — Linux Overlay"
_SIZE = 108
_current = None


def _compact(window):
    return (
        window is not None
        and window.get_mapped()
        and window.get_title() == _TITLE
        and window.get_allocated_width() == window.get_allocated_height() == _SIZE
    )


class _Hook:
    def __init__(self, feed, glib):
        self.glib = glib
        self.feed = weakref.ref(feed, self.retire)
        self.window = None
        self.due = 0.0

    def attach(self, gtk):
        if _current is self and self.feed() is not None:
            windows = [w for w in gtk.Window.list_toplevels() if w.get_title() == _TITLE]
            if len(windows) == 1:
                self.window = weakref.ref(windows[0])
                self.handler = windows[0].connect_after("draw", self.draw)
        return False

    def retire(self, _):
        # The final reference may be released by a worker thread.
        if _current is self:
            self.glib.idle_add(self.close)

    def close(self):
        global _current
        if _current is self:
            _current = None
            window = self.window and self.window()
            if window is not None and window.handler_is_connected(self.handler):
                window.disconnect(self.handler)
        return False

    def renew(self):
        self.due = 0.0
        feed = self.feed()
        if _current is self and feed is not None and _compact(self.window()):
            now = time.monotonic()
            self.due = now + 1.0
            feed._visible(now)  # Reuse the map's two-second background sampler lease.
        return False

    def draw(self, window, cr):
        feed = self.feed()
        if _current is not self or feed is None or not _compact(window):
            return False
        if time.monotonic() >= self.due:
            self.due = float("inf")
            self.glib.idle_add(self.renew)
        cr.save()
        try:
            feed.compact(cr, _SIZE, _SIZE)
        finally:
            cr.restore()
        return False


def enable(feed):
    """At startup the renderer loads before GTK creates the overlay. Attach on idle."""
    global _current
    gtk = sys.modules.get("gi.repository.Gtk")
    glib = sys.modules.get("gi.repository.GLib")
    if not gtk or not glib or threading.current_thread() is not threading.main_thread():
        return
    if _current is not None:
        _current.close()
    # A hot replacement can encounter an older panel module still in the import cache.
    if not callable(getattr(feed, "compact", None)):
        return
    _current = _Hook(feed, glib)
    glib.idle_add(_current.attach, gtk)
