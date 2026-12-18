"""Independent, operator-opened health window for the existing desktop launcher."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk, GLib, Gdk, Gio  # noqa: E402
from francis_home_view import STYLE, box, btn, txt, pack, mark  # noqa: E402
import francis_restore as restore  # noqa: E402
import francis_resident as resident  # noqa: E402

TITLE = "Francis on this DGX"


def memory(value):
    if type(value) is not int or value < 0:
        return "Unknown"
    return f"{value / (1 << 30):.2g} GiB" if value >= (1 << 30) else f"{value / (1 << 20):.0f} MiB"


def version(component):
    return {"older": "Update waiting", "installed": "Started after update"}.get(
        component.get("files"), "Version unknown"
    )


def update_waiting(data):
    return data["state"] == "ready" and any(data[k]["files"] == "older" for k in ("orb", "reply"))


def availability(value):
    return {"loaded": "Loaded", "absent": "Not loaded", "unavailable": "Unavailable"}.get(value, "Unconfirmed")


def overview(info):
    state = info["state"]
    if state == "stopped":
        return "Paused on this DGX", "Francis will stay paused. Use the existing controls to resume when you’re ready."
    if state == "missing":
        return (
            "Francis is closed",
            "Start the Orb and Reply on this desktop. Your saved conversations and plans stay here.",
        )
    if state == "partial":
        absent = "Reply" if info["reply"]["state"] == "missing" else "the Orb"
        return "One window is missing", f"Restore {absent}. The running window will stay open."
    if state != "ready":
        return "I couldn’t verify Francis", "Check again after startup or closing finishes. No windows will be changed."
    if update_waiting(info):
        return "A desktop update is waiting", (
            "Finish drafts and save any Living Future preview first. Close Home, then quit "
            "Francis from its controls. You can stay signed in."
        )
    if any(info[k]["files"] != "installed" for k in ("orb", "reply")):
        return "Francis is running", "I couldn’t confirm the program versions. Check again before relying on an update."
    return (
        "Orb and Reply are running",
        "The Orb has checked in and the conversation window is registered on this desktop.",
    )


_LAYOUT = {
    "ready": "Recent reading",
    "starting": "Starting",
    "waiting": "No recent reading",
    "stale": "Out of date",
    "error": "Check settings",
    "paused": "Paused",
    "off": "Off",
}
_WORK = {
    "checked": "Checked",
    "checking": "Checking…",
    "clear": "No review pending",
    "waiting": "Waiting",
    "paused": "Paused",
    "deferred": "Deferred",
    "stopped": "Stopped",
}
_CONTEXT = {"current": "Current", "unavailable": "No recent reading"}


def activity_panel(parent, data):
    """Operational values only. A check is neither task completion nor access."""
    panel = box(parent, v=True, gap=9, cls="card")
    txt(panel, "Local activity", "sub")

    def metric(title, key, options):
        state = data.get(key)
        line = box(panel)
        txt(line, title, "body", True)
        label = options.get(state, "Not reported" if state == "absent" else "Unconfirmed")
        cls = (
            "good"
            if state in ("current", "checked", "ready")
            else "warn"
            if state in ("stale", "error", "deferred", "stopped")
            else "meta"
        )
        txt(line, label, cls, limit=24)

    metric("Work review", "review", _WORK)
    metric("Work context", "context", _CONTEXT)
    metric("Window layout", "layout", _LAYOUT)
    review = data.get("review")
    context = data.get("context")
    runs, reused, items, bolt = (data.get(k) for k in ("checks", "reused", "items", "bolt"))
    if (
        review in ("checked", "clear")
        and context == "current"
        and all(type(n) is int and 0 <= n < 2**32 for n in (runs, reused, items))
        and items <= 256
    ):
        txt(panel, f"Review cycles this session    ·    {runs:,} fresh    ·    {reused:,} reused", "meta", limit=54)
        if items and review == "checked":
            detail = str(items) + (" item" if items == 1 else " items")
            if type(bolt) is int and 0 <= bolt <= items:
                detail += f"    ·    {bolt} selected by Bolt"
            txt(panel, "Latest checks    /    " + detail, "ice", limit=54)
    if data.get("layout") == "error":
        help_text = "Check layout preferences in Presence."
    elif review in ("stopped", "deferred"):
        help_text = "Review is unavailable. Check again before relying on an earlier result."
    elif review in ("checked", "clear") and context != "current":
        help_text = "The review has no confirmed current context. Check again for a fresh reading."
    elif data.get("layout") in ("stale", "waiting"):
        help_text = "No current layout was reported. Check Presence if this persists."
    else:
        help_text = "These readings describe local checks. Task completion needs separate evidence."
    txt(panel, help_text, "meta", limit=55)
    return panel


class Window:
    def __init__(self, binding, app=None):
        self.binding = binding
        self.closed = False
        self.pending = None
        self.read_at = None
        self.reading = None
        self.activity = None
        self.watch_until = None
        self.next_check = 0
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="francis-check")
        w = self.window = Gtk.ApplicationWindow(application=app) if app else Gtk.Window()
        w.set_name("fr-home")
        w.set_title(TITLE)
        # The control panel is centred and floats with the Orb. On a wide
        # monitor put this independent window beside it, so both remain usable.
        display = w.get_display()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        area = monitor.get_workarea() if monitor else None
        if area and area.width >= 1632 and area.height >= 780:
            w.set_default_size(548, min(850, area.height - 84))
            w.move(area.x + 18, area.y + max(18, (area.height - 850) // 2))
        else:
            w.set_default_size(620, 680)
            w.set_position(Gtk.WindowPosition.CENTER)
        icon = Path.home() / ".local/share/francis/Francis.png"
        if icon.is_file():
            w.set_icon_from_file(str(icon))
        self.css = Gtk.CssProvider()
        self.css.load_from_data(STYLE)
        Gtk.StyleContext.add_provider_for_screen(w.get_screen(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        bar = Gtk.HeaderBar(title=TITLE, show_close_button=True)
        bar.set_decoration_layout(":minimize,close")
        w.set_titlebar(bar)
        content = box(v=True, gap=14)
        content.set_border_width(23)
        w.add(content)
        top = box(content, gap=12)
        pack(top, mark(44))
        title = box(top, v=True, gap=3, grow=True)
        txt(title, "FRANCIS    /    DGX SPARK", "kicker")
        self.stamp = txt(title, "Reading local status…", "meta")
        self.refresh = btn(top, "Check again", self.check)
        self.refresh.set_valign(Gtk.Align.CENTER)
        scroller = pack(content, Gtk.ScrolledWindow(), True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.body = box(v=True, gap=12)
        self.body.set_margin_end(8)
        scroller.add(self.body)
        self.footer = txt(content, "Local check only. No chat or app contents.", "meta", limit=54)
        w.connect("destroy", self.close)
        w.connect("delete-event", self.closing)
        w.connect("key-press-event", self.key)
        self.timer = GLib.timeout_add_seconds(1, self.expire)
        w.show_all()
        self.check()

    def key(self, win, event):
        if event.keyval == Gdk.KEY_Escape:
            win.close()
            return True
        if event.keyval == Gdk.KEY_F5:
            self.check()
            return True
        return False

    def closing(self, *a):
        if self.pending and self.pending[0] == "resume":
            self.footer.set_text("Finishing the local start. No other apps are affected.")
            return True
        return False

    def close(self, *a):
        self.closed = True
        if self.timer:
            GLib.source_remove(self.timer)
        self.worker.shutdown(wait=False, cancel_futures=True)
        Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), self.css)

    def expire(self):
        if self.closed:
            return False
        now = time.monotonic()
        if self.watch_until is not None:
            if now >= self.watch_until:
                self.watch_until = None
                if not self.pending:
                    self.footer.set_text("Finished watching. Check again when you’re ready.")
                    self.render(self.reading)
            elif self.pending is None and now >= self.next_check:
                self.perform("tick")
        if self.read_at is not None and now - self.read_at >= 30:
            self.read_at = None
            if self.activity is not None:
                self.activity.destroy()
                self.activity = None
            self.stamp.set_text("Earlier reading    ·    Check again for current status")
            self.body.set_sensitive(False)
        return True

    def check(self):
        self.perform("check")

    def watch(self):
        # This option can only observe. A separate human click always starts Francis.
        if self.closed or not self.reading:
            return
        if self.pending and self.pending[0] != "tick":
            return
        if self.watch_until is not None:
            self.watch_until = None
            if self.pending:
                self.render(self.reading)
            else:
                self.check()
        elif update_waiting(self.reading):
            self.watch_until = time.monotonic() + 120
            self.perform("watch")

    def perform(self, action):
        if self.closed or self.pending:
            return
        if action in ("tick", "watch") and self.watch_until is None:
            return
        if action not in ("check", "watch", "tick") and (self.read_at is None or time.monotonic() - self.read_at >= 30):
            self.check()
            return
        data = self.reading
        if action == "resume":
            if not data or data["state"] not in ("partial", "missing"):
                return
            expected = tuple(data[key]["state"] for key in ("orb", "reply"))
        elif action in ("controls", "home"):
            if not data or data["state"] != "ready":
                return
        elif action not in ("check", "watch", "tick"):
            return
        if action != "tick":
            self.refresh.set_sensitive(False)
            self.body.set_sensitive(False)
            self.stamp.set_text("Starting the missing windows…" if action == "resume" else "Checking Francis…")
            self.read_at = None

        def work():
            try:
                message = "Local check only. No chat or app contents."
                if action == "resume":
                    message = restore.resume(self.binding, expected)
                if action == "controls":
                    message = restore.open_controls(self.binding)
                if action == "home":
                    restore.open_page("--current")
                    message = "Home requested. Reply stays in its current window."
            except Exception:
                message = "I couldn’t confirm that request. Check the current status before trying again."
            return resident.desktop_report(self.binding), message

        self.pending = (action, self.worker.submit(work))
        GLib.timeout_add(55, self.finish)

    def finish(self):
        if self.closed or self.pending is None:
            return False
        action, job = self.pending
        if not job.done():
            return True
        self.pending = None
        try:
            data, message = job.result()
        except Exception:
            data = resident._report()
            message = "Local status unavailable. Check again."
        # Keep keyboard focus and the existing button under a held click.
        # A periodic read neither activates controls nor rebuilds the guide
        # when the pair is unchanged. Keep the timestamp on visible metrics.
        previous = self.reading
        self.reading = data
        self.read_at = time.monotonic()
        if self.watch_until is not None:
            if data["state"] == "missing":
                message = "Both windows are closed. Choose Start Francis when ready."
                self.watch_until = None
            elif data["state"] == "stopped":
                self.watch_until = None
                message = "Francis is paused. The update check has stopped."
            elif data["state"] == "ready" and all(data[k]["files"] == "installed" for k in ("orb", "reply")):
                self.watch_until = None
            else:
                self.next_check = self.read_at + 4
                if (
                    action == "tick"
                    and data["state"] == previous["state"]
                    and data.get("features") == previous.get("features")
                    and all(data[k]["files"] == previous[k]["files"] for k in ("orb", "reply"))
                ):
                    return False
        self.refresh.set_sensitive(True)
        self.body.set_sensitive(True)
        self.footer.set_text(message)
        self.stamp.set_text("Checked at " + time.strftime("%-I:%M:%S %p"))
        self.render(data)
        return False

    def render(self, data):
        for child in self.body.get_children():
            child.destroy()
        card = box(self.body, v=True, gap=9, cls="card hero")
        title, body = overview(data)
        if self.watch_until is not None:
            title = "Waiting for both windows to close"
            body = (
                "Save your work and close Home, then choose Quit Francis in controls. "
                "I’ll check for up to two minutes. You decide when to start again."
            )
            if data["state"] != "ready":
                body = "I’ll wait for a clear status before offering Start Francis. No window will open on its own."
        txt(card, title, "lead")
        txt(card, body, "body", limit=48)
        line = box(card)
        if self.watch_until is not None:
            if data["state"] == "ready":
                btn(line, "Open controls", lambda: self.perform("controls"), "strong")
            btn(line, "Stop watching", self.watch)
        elif data["state"] == "ready":
            if update_waiting(data):
                btn(line, "Guide update", self.watch, "strong")
            btn(line, "Open controls", lambda: self.perform("controls"))
            btn(line, "Open Home", lambda: self.perform("home"))
        elif data["state"] in ("missing", "partial"):
            label = (
                "Start Francis"
                if data["state"] == "missing"
                else ("Restore Reply" if data["reply"]["state"] == "missing" else "Restore Orb")
            )
            btn(line, label, lambda: self.perform("resume"), "strong")
        self.activity = None
        if data["state"] == "ready" and self.watch_until is None and data.get("activity"):
            self.activity = activity_panel(self.body, data["activity"])
        panel = box(self.body, v=True, gap=11, cls="card")
        if data["state"] == "ready":
            txt(panel, "In this session", "sub")
            for key, label in (
                ("listen", "Listen in Reply"),
                ("intro", "Voice introduction"),
                ("workspace", "Workspace chat"),
            ):
                row = box(panel, gap=5)
                txt(row, label, "body", True)
                state = data.get("features", {}).get(key)
                txt(row, availability(state), "good" if state == "loaded" else "meta")
            txt(panel, "Loaded features may still need setup. Audio hasn’t been tested.", "meta")
            panel = box(self.body, v=True, gap=11, cls="card")
        txt(panel, "Running here", "sub")
        for key, name in (("orb", "Floating Orb"), ("reply", "Reply and Home")):
            c = data[key]
            line = box(panel, gap=6)
            txt(line, name, "body", True, limit=18)
            if c["state"] == "running":
                label = memory(c["memory_bytes"])
                if c["limit_bytes"]:
                    label += " of " + memory(c["limit_bytes"])
                txt(line, label, "meta").set_size_request(130, -1)
                txt(line, version(c), "warn" if c["files"] == "older" else "ice").set_size_request(150, -1)
            else:
                txt(line, "Closed" if c["state"] == "missing" else "Unverified", "meta")
        workers = data["workers"]
        line = box(panel, gap=6)
        txt(line, "Hermes tools", "body", True, limit=18)
        if workers["count"] == 1:
            txt(line, "One worker", "meta").set_size_request(130, -1)
            txt(line, version(workers), "warn" if workers["files"] == "older" else "ice").set_size_request(150, -1)
        else:
            txt(line, "No worker found" if workers["count"] == 0 else "Unverified", "meta")
        if workers["files"] == "older":
            txt(
                panel,
                "The desktop worker loads its update on its next start. Reopening Reply alone won’t refresh the worker.",
                "meta",
            )
        txt(panel, "Updates compare start times with program file dates.", "meta")
        panel = box(self.body, v=True, gap=8, cls="card")
        txt(panel, "Startup and recovery", "sub")
        for key, name in [
            ("desktop", "Desktop icon"),
            ("menu", "Applications menu"),
            ("autostart", "Start at sign-in"),
        ]:
            line = box(panel)
            txt(line, name, "body", True, limit=18)
            txt(line, "Configured" if data[key] else "Unverified", "good" if data[key] else "meta")
        self.body.show_all()


def show(binding):
    app = Gtk.Application(application_id="org.francis.DesktopHealth", flags=Gio.ApplicationFlags.FLAGS_NONE)
    windows = []

    def activate(app):
        if not windows or windows[0].closed:
            windows[:] = [Window(binding, app)]
        else:
            windows[0].check()
        windows[0].window.present()

    app.connect("activate", activate)
    return app.run(["francis-health"])
