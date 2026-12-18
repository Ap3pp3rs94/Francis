"""Temporary local filter on the existing installed-app chooser."""

import threading
import time

from gi.repository import GLib

import francis_launcher as launcher
from francis_open_apps import opened
from francis_resident import _stop

_BUSY = threading.Lock()


class OpenApps:
    def __init__(self, home, bar, counts, inventory, replace):
        from francis_home_view import btn

        self.home, self.counts = home, counts
        self.inventory, self.replace = tuple(inventory), replace
        self.full = counts.get_text()
        self.expires = self.timer = 0
        self.visible = ()
        self.cancel = self.job = None
        self.closed = False
        self.button = btn(bar, "Open apps", self.toggle, "minimal")
        self.button.set_tooltip_text("Filter by open windows on this DGX. No titles or window contents.")

    def label(self, name):
        self.button.set_label(name)
        self.button.get_accessible().set_name(name)

    def current(self):
        h = self.home
        return (
            not self.closed
            and h.tab == "apps"
            and not h.closed
            and (not h.center or (h.center.active() and not h.center.engine.error))
            and _stop() is False
            and h.attention.patterns.config()["mode"] != "off"
        )

    def close(self):
        self.closed = True
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = 0
        if self.cancel:
            self.cancel.set()
        self.replace = self.job = self.cancel = None

    def expire(self):
        if not self.expires:
            return
        roles = self.home.attention.patterns.config()["apps"]
        if (
            time.monotonic() >= self.expires
            or not self.current()
            or any(roles.get(k) == "ignore" for k in self.visible)
        ):
            self.show_all()

    def show_all(self):
        self.label("Open apps")
        self.expires = 0
        self.visible = ()
        self.counts.set_text(self.full)
        self.replace(None)

    def toggle(self):
        if self.closed or self.job or self.home.visit_panel.task is not None:
            return
        if self.expires:
            self.show_all()
            return
        if not self.current():
            self.counts.set_text("Resume Francis to see open apps.")
            return
        if not _BUSY.acquire(blocking=False):
            self.counts.set_text("Finishing the previous check.")
            return
        cancel = self.cancel = threading.Event()
        inventory, memory = self.inventory, self.home.attention.patterns
        self.button.set_sensitive(False)
        self.counts.set_text("Checking open windows…")
        result = []

        def scan():
            try:
                result.append(opened(launcher._bind(False), inventory, memory, cancel))
            except Exception:
                pass
            finally:
                _BUSY.release()

        def poll():
            if self.closed:
                return False
            if not self.current():
                cancel.set()
            if self.job.is_alive():
                return True
            self.job = self.cancel = None
            self.timer = 0
            self.home.visit_panel.buttons()
            if cancel.is_set() or not result:
                self.counts.set_text("Window list unavailable. Try again.")
                return False
            matches = result[0]
            if not matches:
                self.counts.set_text("No recognized windows found.")
                return False
            self.label("All apps")
            self.visible = tuple(matches)
            self.expires = time.monotonic() + 60
            self.counts.set_text(f"{len(matches)} recognized    ·    {sum(matches.values())} open")
            self.replace(matches)
            return False

        self.job = threading.Thread(target=scan, name="francis-open-apps", daemon=True)
        try:
            self.job.start()
        except RuntimeError:
            self.cancel = self.job = None
            _BUSY.release()
            self.home.visit_panel.buttons()
            self.counts.set_text("Window list unavailable.")
            return
        self.home.visit_panel.buttons()
        self.timer = GLib.timeout_add(120, poll)
