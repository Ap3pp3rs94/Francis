"""Sample atomic activity updates without depending on desktop file-watch quotas."""

import os
import sys
import threading
import time
import weakref

import francis_map_activity as strip

_CHECK = 0.04


def _stamp(root):
    try:
        return os.stat(root, follow_symlinks=False).st_mtime_ns
    except OSError:
        return None


class Sampler:
    def __init__(self):
        self._glib = None
        self._pending = False
        self._start = threading.Lock()

    def enable(self, feed):
        self._glib = sys.modules.get("gi.repository.GLib")

    def _notify(self, ref):
        self._pending = False
        feed = ref()
        if feed is not None and time.monotonic() < feed._until:
            feed.changed()
        return False

    def _sample(self, ref):
        previous = None
        check = refresh = 0.0
        while (feed := ref()) is not None:
            now = time.monotonic()
            if now >= feed._until:
                return
            changed = False
            if now >= check:
                # Each writer atomically replaces or removes its own status.
                stamp = (_stamp(feed.reader.ROOT), *(_stamp(p) for p in getattr(feed, "watch", ())))
                changed = check > 0 and stamp != previous
                previous = stamp
                check = now + _CHECK
            if changed or now >= refresh:
                feed._refresh()
                refresh = time.monotonic() + strip.POLL  # Expiry and missed changes.
                if changed and self._glib and not self._pending:
                    self._pending = True
                    self._glib.idle_add(self._notify, ref)
            del feed
            time.sleep(max(0.0, min(check, refresh) - time.monotonic()))

    def visible(self, feed, now):
        # A GTK repaint renews visibility without triggering another read.
        feed._until = now + 2
        with self._start:
            if feed._worker is not None and feed._worker.is_alive():
                return
            feed._worker = threading.Thread(
                target=self._sample, args=(weakref.ref(feed),), name="orb-map-activity", daemon=True
            )
            try:
                feed._worker.start()
            except RuntimeError:
                feed._worker = None
