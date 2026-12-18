"""The owner can request one visual visit. Discard the result on navigation."""

import threading
import time
from datetime import datetime

from gi.repository import GLib
from francis_resident import _stop
import francis_visit as visit

_BUSY = threading.Lock()


class Visit:
    def __init__(self, home, parent):
        from francis_home_view import box, btn, txt

        self.home = home
        self.app = self.task = self.cancel = None
        self.timer = 0
        self.closed = False
        self.reading = None
        self.stopped = False
        from francis_home_view import combo

        line = box(parent)
        self.method = combo(line, {"single": "Only open window", "follow": "I’ll bring it forward"}, "single")
        self.method.get_accessible().set_name("Window choice")
        self.method.connect("changed", lambda *_: self.reset() if self.task is None else self.stop())
        self.message = txt(line, "", "ice", True, 40)
        self.message.get_accessible().set_name("Window visit")
        self.start = btn(line, "Explore", self.begin, "strong")
        self.pair = self.review = None
        self.end = btn(line, "Stop visit", self.stop)
        self.end.set_no_show_all(True)
        txt(
            parent, "I’ll match open windows on this DGX and read the controls in one app. No typing or clicks.", "meta"
        )
        view, key = home.view, home.selected
        if view and view["state"] == "current" and key in view["items"] and view["items"][key]["status"] != "done":
            from francis_home_view import rule

            rule(parent)
            band = box(parent)
            wording = box(band, True, 4, True)
            txt(wording, "30 DAYS AWAY    /    " + view["name"].upper(), "kicker", limit=54)
            txt(wording, view["items"][key]["title"], "body", limit=49)
            self.pair = btn(band, "Explore + review", lambda: self.begin(True))
            self.review = txt(parent, "Check this handoff locally while I explore. Choose the work in Focus.", "meta")
            self.review.get_accessible().set_name("Parallel review")

    def choose(self, app):
        self.stop()
        self.app = app
        self.reset()

    def scanning(self):
        panel = getattr(self.home, "open_panel", None)
        return panel and panel.job is not None

    def buttons(self):
        ok = self.app and visit.allowed(self.home.attention.patterns.config(), self.app.key)
        enabled = bool(ok and self.task is None and not self.scanning())
        self.start.set_sensitive(enabled)
        if self.pair:
            self.pair.set_sensitive(enabled)
        panel = getattr(self.home, "open_panel", None)
        if panel:
            panel.button.set_sensitive(self.task is None and not self.scanning())

    def reset(self):
        self.reading = None
        ok = self.app and visit.allowed(self.home.attention.patterns.config(), self.app.key)
        self.buttons()
        if self.pair:
            self.review.set_text("Check this handoff locally while I explore. Choose the work in Focus.")
        if self.task is not None:
            self.message.set_text("Stopping the last visit…")
        elif ok:
            if self.method.get_active_id() == "follow":
                self.message.set_text("Start a visit, then switch to " + self.app.name + " within 15 seconds.")
            else:
                self.message.set_text("Explore " + self.app.name + " on this DGX")
        else:
            self.message.set_text("Choose a recognized app. Paused and excluded apps stay private.")

    def expire(self, status):
        if self.reading is None:
            return
        started, day, pid = self.reading
        if (
            not 0 <= time.monotonic() - started < 60
            or day != datetime.now().date()
            or not self.ready(status)
            or status.get("pid") != pid
            or _stop() is not False
        ):
            self.reset()
            self.message.set_text("That reading expired. Explore again for a fresh check.")

    def stop(self):
        if self.cancel is not None:
            self.stopped = True
            self.cancel.set()
            self.end.set_sensitive(False)
            self.message.set_text("Stopping the visit…")

    def close(self):
        self.closed = True
        if self.cancel is not None:
            self.cancel.set()
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = 0
        self.task = self.app = None

    def ready(self, status):
        center = self.home.center
        return (
            not self.closed
            and not self.home.closed
            and self.home.tab == "apps"
            and self.app is not None
            and self.app.key == self.home.app_key
            and status
            and status.get("galaxy_open") is False
            and type(status.get("pid")) is int
            and status["pid"] > 1
            and (not center or (center.active() and not center.sending and not center.engine.error))
            and visit.allowed(self.home.attention.patterns.config(), self.app.key)
        )

    def begin(self, together=False):
        if self.task is not None or self.closed or self.scanning():
            return
        h = self.home
        status = h.read()
        if not self.ready(status):
            self.message.set_text("Resume Francis and return to the compact Orb before exploring.")
            return
        if not _BUSY.acquire(blocking=False):
            self.message.set_text("The last visit is still closing. Try again shortly.")
            return
        follow = self.method.get_active_id() == "follow"
        specific = {"follow": True} if follow else {}
        target, pid, memory = self.app, status["pid"], h.attention.patterns
        self.stopped = False
        self.reading = None
        began, day = time.monotonic(), datetime.now().date()
        cancel = self.cancel = threading.Event()
        model, view, key, read = h.model, h.view, h.selected, h.read
        state = ["Looking for one matching window…", None, None]

        def progress(text):
            state[0] = text

        def work():
            try:
                if together:
                    from francis_together import run

                    state[1], state[2] = run(target, memory, pid, cancel, progress, model, view, key, read, **specific)
                else:
                    state[1] = visit.visit(target, memory, pid, cancel, progress, **specific)
            except visit.Unavailable as exc:
                state[0] = str(exc)
            except Exception:
                state[0] = visit._UNCERTAIN
            finally:
                _BUSY.release()

        def poll():
            if self.closed:
                return False
            current = h.read() or {}
            if (
                not self.ready(current)
                or current.get("pid") != pid
                or self.app != target
                or (together and (h.view is not view or h.selected != key))
            ):
                self.stopped = True
                cancel.set()
            if self.task.is_alive():
                text = "Stopping the visit…" if cancel.is_set() else state[0]
                if self.message.get_text() != text:
                    self.message.set_text(text)
                return True
            self.timer = 0
            self.task = self.cancel = None
            self.method.set_sensitive(True)
            self.end.hide()
            self.start.show()
            self.reset()
            if self.app != target:
                return False
            if self.stopped:
                text = "Visit stopped. No observation was accepted."
            elif state[1] is None:
                text = state[0]
            else:
                self.reading = began, day, pid
                result = state[1]
                counts = visit.describe(result.counts) or "No supported controls in this reading"
                notes = ["Checked on approach" if result.sampled_in_motion else "Arrival checked"]
                if together and self.review and state[2]:
                    self.review.set_text("30-day check    ·    " + state[2])
                if result.partial:
                    notes.append("partial view")
                if result.different and not result.partial:
                    notes.append("counts changed since first look")
                text = f"{target.name}    ·    {datetime.now():%-I:%M:%S %p}\n" + counts + "\n" + "   ·   ".join(notes)
            self.message.set_text(text)
            self.expire(current)
            return False

        self.task = threading.Thread(target=work, name="francis-visit", daemon=True)
        try:
            self.task.start()
        except RuntimeError:
            _BUSY.release()
            self.task = self.cancel = None
            self.message.set_text(visit._UNCERTAIN)
            return
        self.message.set_text(state[0])
        if self.pair:
            self.pair.set_sensitive(False)
            self.review.set_text(
                "I’ll check the selected work once the app is identified." if together else "Visiting the app only."
            )
        self.buttons()
        self.method.set_sensitive(False)
        self.start.hide()
        self.end.set_sensitive(True)
        self.end.show()
        self.timer = GLib.timeout_add(100, poll)
