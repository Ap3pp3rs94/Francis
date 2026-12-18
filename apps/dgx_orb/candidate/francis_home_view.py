"""Francis Home. Owner-initiated local plans and reviews in the existing GTK desktop."""

from datetime import date, datetime, timedelta
from pathlib import Path
import time
import math

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk, GLib, Pango  # noqa: E402
from orb_message_bubble import _human_event  # noqa: E402
from orb_chat_widgets import mark  # noqa: E402
import francis_reading as reading  # noqa: E402
import francis_decisions as _decisions  # noqa: E402

# A running pre-upgrade controller may load this panel on demand.
# Leave its history readable with no inferred links until a normal relaunch.
belongs = getattr(_decisions, "current", lambda view, row: False)
from francis_workspace import Workspace, rehearse, OWNERS, STATES, council, CHANGED  # noqa: E402

SUPPORTS_HANDOFFS = True
STYLE = b"""
#fr-home, #fr-home viewport, #fr-home headerbar, #fr-form, #fr-form headerbar {
 background:#101318; color:#f2f4f7; font-family:"Ubuntu Sans",sans-serif; text-shadow:none;
}
#fr-home headerbar, #fr-form headerbar {border:0; box-shadow:none; min-height:37px;}
#fr-home.solid-csd decoration, #fr-form.solid-csd decoration {padding:0; border:1px solid #343c45;box-shadow:none;}
#fr-home label, #fr-form label {color:#edf0f4;font-size:15px;}
#fr-home label.brand {font-weight:600;font-size:23px;letter-spacing:-.7px;}
#fr-home label.kicker, #fr-form label.kicker {font-weight:600;font-size:12px;letter-spacing:1.4px;color:#92abb9;}
#fr-home label.heading {font-weight:500;font-size:32px;letter-spacing:-.8px;}
#fr-home label.lead, #fr-form label.lead {font-weight:500;font-size:23px;letter-spacing:-.4px;}
#fr-home label.sub, #fr-form label.sub {font-weight:500;font-size:17px;}
#fr-home label.body, #fr-form label.body {color:#cad4de;font-size:15px;}
#fr-home label.meta, #fr-form label.meta {font-size:13px;color:#a2afbc;}
#fr-home label.good {font-size:14px;color:#9dd2c0;}
#fr-home label.ice, #fr-form label.ice {font-size:14px;color:#aacde0;}
#fr-home label.warn, #fr-form label.warn {font-size:14px;color:#f2bfb0;}
#fr-home separator, #fr-form separator {background:#292f37;min-height:1px;}
#fr-home .rail {background:#15191f;border-right:1px solid #262c32;}
#fr-home .card {padding:17px 20px;background:#191e25;border-radius:14px;border:1px solid #2a333c;}
#fr-home .hero {background-image:linear-gradient(117deg,#21303a,#1a232e 66%,#1a212c);border-color:#33424f;}
#fr-home button, #fr-form button, #fr-form entry, #fr-home combobox button, #fr-form combobox button {
 background:#232a32;border:1px solid #323c46;box-shadow:none;color:#ecf2f4;
 text-shadow:none;border-radius:8px;min-height:24px;padding:5px 12px;font-size:14px;
}
#fr-home button label, #fr-form button label {font-size:14px;}
#fr-home button:hover, #fr-form button:hover {background:#323d46;}
#fr-home button:focus, #fr-form button:focus, #fr-form entry:focus {border-color:#9ebacc;outline:none;}
#fr-home button:disabled label, #fr-form button:disabled label {color:#89949f;}
#fr-form button.strong:disabled {background:#232a32;border-color:#323c46;}
#fr-form button.strong:disabled label {color:#89949f;}
#fr-home button.strong, #fr-form button.strong {background:#c6e1ea;border-color:#c6e1ea;}
#fr-home button.strong label, #fr-form button.strong label {color:#11212d;font-weight:600;}
#fr-home button.strong:hover, #fr-form button.strong:hover {background:#e4f4f8;}
#fr-form button.danger label, #fr-home button.danger label {color:#f5b4ac;}
#fr-home button.nav, #fr-home button.minimal {border:1px solid transparent;background:transparent;}
#fr-home button.nav {padding:7px 11px;}
#fr-home button.nav label {font-size:15px;color:#bac5d1;}
#fr-home button.nav image {color:#a7bac8;}
#fr-home button.minimal label {color:#b3d3e4;}
#fr-home button.nav:hover, #fr-home button.minimal:hover {background:#222933;}
#fr-home button.chosen {background:#25343e; border-color:#2c3c47;}
#fr-home button.chosen label {color:#ddf1fb;font-weight:500;}
#fr-home scrollbar slider {background:#444f59;border-radius:8px;}
#fr-home scrollbar trough, #fr-home scrolledwindow undershoot {background:transparent;box-shadow:none;}
#fr-home headerbar button,#fr-form headerbar button {min-height:20px;background:transparent;border:0;padding:1px;}
#fr-home headerbar button:hover,#fr-form headerbar button:hover {background:#2a323a;}
#fr-home combobox arrow, #fr-form combobox arrow {color:#b5cad7;}
#fr-home combobox cellview, #fr-form combobox cellview {color:#edf0f4;}
#fr-form entry, #fr-home entry {background:#141b22;min-height:28px;color:#ecf2f4;}
#fr-home entry {border:1px solid #323c46;border-radius:8px;padding:3px 10px;box-shadow:none;}
#fr-home entry:focus {border-color:#9ebacc;}
#fr-home entry placeholder {color:#9cabb8;}
#fr-form entry placeholder {color:#9cabb8;}
#fr-form textview, #fr-form textview text {
 background:#191f26;color:#edf0f4;font-family:"Ubuntu Sans",sans-serif;font-size:15px;
}
#fr-form scrolledwindow.correction {border:1px solid #35414b;border-radius:9px;background:#191f26;}
#fr-form scrolledwindow.correction.focused {border-color:#9ebacc;}
#fr-form textview.correction, #fr-form textview.correction text {
 background:transparent;caret-color:#e5f1fb;
}
#fr-form textview.correction text selection {background:#43617a;color:#ffffff;}
#fr-form viewport {background:transparent;}
#fr-home popover, #fr-form popover {background:#191f26;color:#e4eff7;}
"""
TABS = [
    ("focus", "Focus", "view-grid-symbolic"),
    ("outlook", "Living Future", "x-office-calendar-symbolic"),
    ("perspective", "Perspective", "view-restore-symbolic"),
    ("shadow", "Shadow Mode", "document-open-recent-symbolic"),
    ("memory", "Memory", "edit-find-symbolic"),
    ("council", "Review team", "system-users-symbolic"),
    ("apps", "Presence", "find-location-symbolic"),
    ("spark", "This DGX", "computer-symbolic"),
]
LABEL = {
    "blocked": "Already blocked",
    "unknown": "Unverified",
    "waiting": "Waiting",
    "away": "Needs you",
    "covered": "Owner identified",
    "later": "After return",
    "restored": "Assumed done",
    "done": "Marked done",
}
PALETTE = {
    "blocked": (0.94, 0.65, 0.57),
    "away": (0.96, 0.78, 0.57),
    "waiting": (0.82, 0.73, 0.65),
    "done": (0.49, 0.66, 0.74),
    "covered": (0.54, 0.81, 0.73),
    "restored": (0.60, 0.87, 0.80),
    "queued": (0.75, 0.81, 0.95),
    "unknown": (0.66, 0.71, 0.76),
    "running": (0.5, 0.82, 0.8),
}


def style(w, names):
    for name in names.split():
        w.get_style_context().add_class(name)
    return w


def pack(p, w, grow=False):
    if p is not None:
        p.pack_start(w, grow, grow, 0)
    return w


def box(p=None, v=False, gap=10, grow=False, cls=""):
    return pack(
        p,
        style(Gtk.Box(orientation=Gtk.Orientation.VERTICAL if v else Gtk.Orientation.HORIZONTAL, spacing=gap), cls),
        grow,
    )


def txt(p, text, cls="body", grow=False, limit=72):
    w = Gtk.Label(label=text, xalign=0)
    w.set_line_wrap(True)
    w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    w.set_max_width_chars(limit)
    return pack(p, style(w, cls), grow)


def btn(p, text, fn, cls="", icon=None):
    w = Gtk.Button()
    if icon:
        r = box(gap=13)
        pack(r, Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
        txt(r, text, "", True)
        w.add(r)
    else:
        w.set_label(text)
    w.get_accessible().set_name(text)
    w.connect("clicked", lambda *_: fn() if _human_event() else None)
    return pack(p, style(w, cls))


def combo(p, options, key, limit=22):
    w = Gtk.ComboBoxText()
    for k, v in options.items():
        w.append(k, v)
    for cell in w.get_cells():
        cell.set_property("ellipsize", Pango.EllipsizeMode.END)
        cell.set_property("max-width-chars", limit)
    w.set_active_id(key)
    return pack(p, w)


def rule(p):
    return pack(p, Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))


def date_label(iso):
    return date.fromisoformat(iso).strftime("%b %-d") if iso else "No date"


def row_style(state):
    return (
        "warn"
        if state in ("blocked", "away", "waiting")
        else "good"
        if state in ("done", "covered", "restored")
        else "ice"
    )


def stamp(epoch):
    try:
        return datetime.fromtimestamp(epoch).strftime("%b %-d  ·  %-I:%M %p")
    except (OverflowError, ValueError, OSError):
        return "Date unavailable"


class Constellation(Gtk.DrawingArea):
    """A compact index. One point per visible task, one curve per declared prerequisite."""

    def __init__(self, cases, current, choose):
        super().__init__()
        self.set_size_request(180, 112)
        self.rows = cases
        self.key = current
        self.choose = choose
        self.xy = {}
        self.set_has_tooltip(True)
        self.add_events(Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.connect("draw", self.paint)
        self.connect("button-release-event", self.hit)
        self.connect("query-tooltip", self.tip)
        self.get_accessible().set_name("Task relationships. Use the work list for keyboard navigation.")

    def pick(self, x, y):
        best = min(self.xy, key=lambda k: math.hypot(x - self.xy[k][0], y - self.xy[k][1]), default=None)
        if best and math.hypot(x - self.xy[best][0], y - self.xy[best][1]) <= 9:
            return best

    def tip(self, area, x, y, keymode, tooltip):
        k = self.pick(x, y)
        if k:
            tooltip.set_text(next(c["title"] for c in self.rows if c["id"] == k))
            return True
        return False

    def hit(self, area, e):
        key = self.pick(e.x, e.y)
        if key and e.button == 1 and _human_event():
            self.choose(key)
        return True

    def paint(self, w, cr):
        width, height = w.get_allocated_width(), w.get_allocated_height()
        n = len(self.rows)
        pts = {}
        if not n:
            return False
        for i, row in enumerate(self.rows):
            a = (i + 1) * 2.39996 - 0.72
            r = math.sqrt((i + 0.5) / n)
            pts[row["id"]] = (width * (0.5 + 0.445 * r * math.cos(a)), height * (0.5 + 0.42 * r * math.sin(a)))
        for c in self.rows:
            x, y = pts[c["id"]]
            for dep in c["depends"]:
                if dep not in pts:
                    continue
                a, b = pts[dep]
                cr.move_to(a, b)
                cr.curve_to((a + x) * 0.5, b, (a + x) * 0.5, y, x, y)
                cr.set_source_rgba(0.65, 0.82, 0.93, 0.60 if self.key in (c["id"], dep) else 0.24)
                cr.set_line_width(1.1)
                cr.stroke()
        for r in self.rows:
            x, y = pts[r["id"]]
            color = PALETTE.get(r["status"], (0.7, 0.8, 0.95))
            selected = r["id"] == self.key
            rad = (4.9 if selected else 3.1 if r["status"] != "done" else 2.2) * min(1.0, (42 / n) ** 0.33)
            if selected:
                g = cairo.RadialGradient(x, y, 1, x, y, 26)
                g.add_color_stop_rgba(0, *color, 0.29)
                g.add_color_stop_rgba(1, *color, 0)
                cr.set_source(g)
                cr.arc(x, y, 26, 0, math.tau)
                cr.fill()
            cr.arc(x, y, rad, 0, math.tau)
            cr.set_source_rgb(*color)
            cr.fill()
        self.xy = pts
        return False


class Home:
    # These controls have their own local stores and do not require a board.
    DESKTOP_TABS = ("apps", "spark")
    SCENARIO_TABS = ("outlook", "perspective")

    def __init__(
        self,
        model=None,
        *,
        app=None,
        center=None,
        read=None,
        controls=None,
        tab="focus",
        scope="default",
        selected=None,
        notice=None,
        decision=None,
    ):
        self.model = model or Workspace()
        self.center = center
        from francis_attention import Attention

        self.attention = getattr(center, "attention", None) or Attention(self.model.root)
        self.app_key = None
        self.open_panel = None
        self.visit_panel = None
        self.comparing = False
        self.read = read or (lambda: None)
        self.controls = controls
        self.closed = False
        self.scope = scope
        self.tab = tab
        self.selected = selected
        self.days = 30
        self.away = True
        self.assume = set()
        self.covering = set()
        self.all_tasks = False
        self.dialog = None
        self.room = None
        self.handoff = None
        self.view = None
        self.window = win = Gtk.ApplicationWindow(application=app) if app else Gtk.Window()
        win.set_name("fr-home")
        win.set_title("Francis Home")
        win.set_position(Gtk.WindowPosition.CENTER)
        win.set_default_size(1076, 704)
        icon = Path.home() / ".local/share/francis/Francis.png"
        if icon.is_file():
            win.set_icon_from_file(str(icon))
        self.provider = Gtk.CssProvider()
        self.provider.load_from_data(STYLE)
        Gtk.StyleContext.add_provider_for_screen(
            win.get_screen(), self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        header = Gtk.HeaderBar(title="Francis Home", show_close_button=True)
        header.set_decoration_layout(":minimize,maximize,close")
        win.set_titlebar(header)
        win.connect("destroy", self.destroyed)
        win.connect("delete-event", self.close_request)
        win.connect("key-press-event", self.keys)
        full = box(gap=0)
        win.add(full)
        self.rail = box(full, True, 8, cls="rail")
        self.rail.set_size_request(211, -1)
        side = box(self.rail, True, 5, True)
        side.set_border_width(17)
        brand = box(side, gap=8)
        pack(brand, mark(41))
        txt(brand, "Francis", "brand")
        box(side).set_size_request(-1, 14)
        txt(side, "WORKSPACE", "kicker")
        self.picker = box(side, True, 0)
        self.create_button = btn(side, "+   New business", self.new_scope, "minimal")
        self.room_button = btn(side, "Workspace chat", self.open_room, "nav", "mail-message-new-symbolic")
        self.room_button.set_tooltip_text("Chat in this workspace on the DGX  ·  Ctrl+K")
        rule(side)
        self.nav = {}
        for k, name, icon in TABS:
            self.nav[k] = btn(side, name, lambda t=k: self.visit(t), "nav", icon)
        box(side, grow=True)
        rule(side)
        self.hint = txt(side, "", "meta", limit=21)
        if self.controls:
            btn(side, "Francis controls", self.controls, "minimal")
        self.main = box(full, True, 15, True)
        self.main.set_border_width(26)
        band = box(self.main)
        top = box(band, True, 5, True)
        self.kicker = txt(top, "", "kicker")
        self.title = txt(top, "", "heading")
        # Keep GTK from measuring a one-character-wide heading on first show.
        top.set_size_request(235, -1)
        self.briefing = None
        self.preview_job = None
        self.preview_timer = 0
        self.summary_timer = 0
        self.summary_button = btn(band, "Hear summary", self.hear_summary, "minimal")
        self.summary_button.set_no_show_all(True)
        self.summary_button.set_valign(Gtk.Align.CENTER)
        self.summary_button.set_tooltip_text("Read counts and a next step out loud on this DGX. No titles or notes.")
        win.connect("focus-out-event", self.stop_summary)
        win.connect("unmap", self.stop_summary)
        self.recap_button = btn(band, "Catch up", self.catch_up, "minimal")
        self.recap_button.set_tooltip_text("Dated milestones, decisions and the saved forecast for this workspace")
        self.recap_button.set_valign(Gtk.Align.CENTER)
        self.recap_button.set_no_show_all(True)
        self.now_button = None
        if getattr(getattr(center, "coordinator", None), "awareness", None):
            from francis_now_view import show as now

            self.now_button = btn(band, "Now", lambda: self.guard(lambda: now(self)), "minimal")
            self.now_button.set_tooltip_text("Recent work changes and app context on this DGX")
            self.now_button.set_valign(Gtk.Align.CENTER)
            self.now_button.set_no_show_all(True)
        self.refresh = btn(band, "Refresh", self.reload)
        self.refresh.set_valign(Gtk.Align.CENTER)
        self.scroll = pack(self.main, Gtk.ScrolledWindow(), True)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.body = box(v=True, gap=15)
        self.body.set_margin_end(12)
        self.scroll.add(self.body)
        self.footer = txt(self.main, "", "meta")
        # GTK measures a sparse error page at its minimum width first. Without
        # a line width the footer can make the entire window taller than the screen.
        self.footer.set_width_chars(44)
        self.timer = None
        self._fits = []
        if center:
            reading.watch(self)
        self.reload(notice=notice, decision=decision)
        if (notice or decision is not None) and not self.view:
            win.destroy()
            raise ValueError(CHANGED)
        if center and getattr(center, "local_review", False) is True:
            # A controller already running during a program update can
            # still have the previous placement module in memory.
            import francis_placement

            offer = getattr(francis_placement, "make_room_once", None)
            if offer:
                offer(self, center)
        win.show_all()
        self.timer = GLib.timeout_add_seconds(3, self.tick)
        self.tick()

    def summary_available(self):
        return bool(
            self.view
            and self.view["state"] == "current"
            and self.scope == self.view["scope"]
            and (self.tab == "focus" or self.tab == "outlook" and not self.comparing)
        )

    def summary_label(self, caption):
        self.summary_button.set_label(caption)
        self.summary_button.get_accessible().set_name(caption)

    def voice_card(self):
        from francis_rehearsal import LINES

        p = self.card()
        txt(p, "LOCAL REHEARSAL    /    VOICE", "kicker")
        txt(p, "Hear Francis on a call", "sub")
        txt(
            p,
            "Hear one line at a time on this DGX. No call is placed. The preview uses no microphone, network or calling credits.",
            "body",
        )
        r = box(p)
        self.line_choice = combo(
            r,
            {
                "hello": "Introduction",
                "processing": "Processing permission",
                "invite": "First question",
                "restricted": "Desktop boundary",
                "close": "Goodbye",
            },
            "hello",
            24,
        )
        self.line_choice.get_accessible().set_name("Preview line")
        self.play_line = btn(r, "Play preview", self.play_preview, "strong")
        self.script = txt(p, LINES["hello"], "ice")
        self.voice_state = txt(p, "Playback starts only when you press Play preview.", "meta")

        def selected(control):
            self.stop_preview()
            self.script.set_text(LINES.get(control.get_active_id(), ""))

        self.line_choice.connect("changed", selected)

    def preview_label(self, label):
        self.play_line.set_label(label)
        self.play_line.get_accessible().set_name(label)

    def stop_preview(self):
        job = getattr(self, "preview_job", None)
        if job is None:
            return
        self.preview_job = None
        job.cancel()
        if self.preview_timer:
            GLib.source_remove(self.preview_timer)
            self.preview_timer = 0
        if not self.closed:
            self.preview_label("Play preview")
            self.voice_state.set_text("Preview stopped.")

    def play_preview(self):
        from francis_rehearsal import LINES, Preview

        if self.preview_job:
            self.stop_preview()
            return
        key = self.line_choice.get_active_id()

        def available():
            return (
                not self.closed
                and self.tab == "spark"
                and not self.dialog
                and self.window.is_active()
                and key in LINES
                and key == self.line_choice.get_active_id()
                and (
                    not self.center or not self.center.engine.error and self.center.active() and not self.center.quiet()
                )
            )

        if not available() or self.briefing:
            self.voice_state.set_text("Bring Home into focus and check quiet settings before listening.")
            return
        job = self.preview_job = Preview(key, self.center.binding if self.center else None)
        self.preview_label("Stop preview")
        self.voice_state.set_text(job.note)

        def monitor():
            if self.preview_job is not job:
                return False
            if not available() or time.monotonic() >= job.deadline:
                self.preview_timer = 0
                self.stop_preview()
                return False
            done = job.done.is_set()
            if self.voice_state.get_text() != job.note:
                self.voice_state.set_text(job.note)
            if done:
                self.preview_timer = 0
                self.preview_job = None
                self.preview_label("Play preview")
            return not done

        self.preview_timer = GLib.timeout_add(100, monitor)
        try:
            job.start()
        except RuntimeError:
            self.stop_preview()
            self.voice_state.set_text("The local voice is unavailable.")

    def stop_summary(self, *args):
        self.stop_preview()
        job = getattr(self, "briefing", None)
        if not job:
            return False
        self.briefing = None
        job.cancel()
        if self.summary_timer:
            GLib.source_remove(self.summary_timer)
            self.summary_timer = 0
        if not self.closed:
            self.summary_label("Hear summary")
            self.footer.set_text("Summary stopped.")
        return False

    def hear_summary(self):
        if self.briefing:
            self.stop_summary()
            return
        from francis_briefing import Choice, Delivery, STALE, QUIET, recent

        if (
            not self.summary_available()
            or not recent(self.view["read_at"])
            or self.closed
            or self.dialog
            or not self.window.is_active()
        ):
            self.footer.set_text(STALE)
            return

        def paused():
            return self.center and (self.center.engine.error or not self.center.active() or self.center.quiet())

        if paused():
            self.footer.set_text(QUIET)
            return
        view, key = self.view, self.selected

        def selection():
            if self.tab == "focus":
                return Choice("focus")
            return Choice(self.tab, self.days, self.away, frozenset(self.assume), frozenset(self.covering))

        choice = selection()
        job = self.briefing = Delivery(self.model, view, choice, self.center.binding if self.center else None)
        self.summary_label("Stop summary")
        self.footer.set_text(job.note)

        def monitor():
            if self.briefing is not job:
                return False
            if (
                self.closed
                or self.dialog
                or not self.window.is_active()
                or self.view is not view
                or self.selected != key
                or not self.summary_available()
                or choice != selection()
                or paused()
                or time.monotonic() >= job.deadline
            ):
                self.summary_timer = 0
                return self.stop_summary()
            done = job.done.is_set()
            if self.footer.get_text() != job.note:
                self.footer.set_text(job.note)
            if done:
                self.summary_timer = 0
                self.briefing = None
                self.summary_label("Hear summary")
            return not done

        self.summary_timer = GLib.timeout_add(100, monitor)
        try:
            job.start()
        except RuntimeError:
            self.stop_summary()
            self.footer.set_text("The local voice is unavailable.")

    def open_room(self):
        def show():
            from francis_room_view import open_chat

            open_chat(self)

        self.guard(show)

    def keys(self, w, e):
        if (
            not self.dialog
            and e.keyval in (Gdk.KEY_k, Gdk.KEY_K)
            and e.state & Gtk.accelerator_get_default_mod_mask() == Gdk.ModifierType.CONTROL_MASK
            and _human_event()
        ):
            self.open_room()
            return True
        if (
            not self.dialog
            and self.view
            and e.keyval in (Gdk.KEY_f, Gdk.KEY_F)
            and e.state & Gdk.ModifierType.CONTROL_MASK
            and _human_event()
        ):
            if self.tab != "memory" or not getattr(self, "memory_search", None):
                self.visit("memory")
            if self.memory_search:
                self.memory_search.grab_focus()
                self.memory_search.select_region(0, -1)
            return True
        if e.keyval == Gdk.KEY_Escape and not self.dialog:
            self.window.close()
            return True
        if e.keyval == Gdk.KEY_F5 and not self.dialog:
            self.reload()
            return True
        return False

    def close_request(self, *_):
        if self.dialog:
            self.dialog.present()
            return True
        if not self.assume and not self.covering:
            return False
        from francis_scenario_view import confirm_leave

        confirm_leave(self, "Discard and close", lambda _: self.window.destroy())
        return True

    def destroyed(self, *a):
        self.clear()
        self.closed = True
        if self.timer:
            GLib.source_remove(self.timer)
        Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), self.provider)

    def present(self, tab=None):
        if self.dialog:
            self.dialog.present()
            return
        if tab:
            self.visit(tab)
        self.window.deiconify()
        self.window.present()

    def tick(self):
        if self.closed:
            return False
        status = self.read() or {}
        above = status.get("galaxy_open") is True
        if getattr(self, "above", None) != above:
            self.window.set_keep_above(above)
            self.above = above
        if self.tab == "spark" and self.host_current and time.time() - self.checked > 6:
            self.host_current = False
            self.reading.set_text("Earlier snapshot   ·   Refresh for live resource and Hive data.")
        hint = "DGX Spark   ·   Local\n" + ("Orb connected" if status else "Orb unavailable")
        if self.hint.get_text() != hint:
            self.hint.set_text(hint)
        if self.handoff:
            self.handoff.expire()
        if self.tab == "apps":
            self.refresh_attention(status)
        if self.view and self.tab not in self.DESKTOP_TABS:
            # Never redraw under the user's pointer, hide an open form or
            # reset the map's zoom on a timer. Each scenario action re-reads.
            seen = self.view["read_at"]
            if datetime.fromtimestamp(seen).date() != date.today():
                self.footer.set_text("The date has changed. Refresh to review today’s work and dates.")
            elif not 0 <= time.time() - seen <= 60:
                self.footer.set_text(
                    "Earlier snapshot. Refresh for changes. Saved decisions always recheck their source."
                )
        return True

    def guard(self, fn):
        try:
            return fn()
        except (ValueError, OSError, KeyError, RuntimeError) as exc:
            self.footer.set_text(
                str(exc) if isinstance(exc, ValueError) else "I could not verify this reading. Refresh to try again."
            )
            return None

    def reload(self, *, notice=None, decision=None):
        self.stop_summary()
        # Never leave an old list of businesses visible if the index cannot be read.
        for old in self.picker.get_children():
            old.destroy()

        def load():
            names = self.model.scopes()
            if decision is not None and (
                notice
                or self.scope not in names
                or decision.scope != self.scope
                or self.selected != decision.key
                or self.tab != "shadow"
            ):
                raise ValueError(CHANGED)
            if notice and (notice.scope != self.scope or self.scope not in names):
                raise ValueError(CHANGED)
            if self.scope not in names:
                # Do not display a retired company's evidence under another name.
                self.comparing = False
                self.scope = "personal"
                self.selected = None
                self.history_count = 10
                self.clear_assumptions()
                if self.tab not in self.DESKTOP_TABS:
                    self.tab = "focus"
                self.all_tasks = False
            picker = combo(self.picker, names, self.scope, 17)
            picker.get_accessible().set_name("Workspace")

            def pick_scope(b):
                next_scope = b.get_active_id()
                if next_scope == self.scope or not next_scope:
                    return
                if self.assume or self.covering:
                    # Keep both the label and the preview on their original workspace
                    # until a confirmed change. Cancel must not switch the label.
                    b.set_active_id(self.scope)
                    from francis_scenario_view import confirm_leave

                    confirm_leave(self, "Discard and switch", lambda _: self.switch(next_scope))
                else:
                    self.switch(next_scope)

            picker.connect("changed", pick_scope)
            self.picker.show_all()
            if decision is not None:
                # A new Home must never select the next item if this one vanished.
                from francis_decision_link import resolve

                view = resolve(decision, self.model)
            else:
                view = self.model.snapshot(self.scope)
            if notice:
                # Never silently substitute the first item for a vanished request.
                if not notice.verify(self.model, view):
                    raise ValueError(CHANGED)
                self.selected = notice.key
                self.tab = "focus"
            # An unreadable decision file must not look like an empty history.
            # Focus, Shadow and Review already validate it while drawing an item.
            if not view["cases"] or self.tab not in ("focus", "shadow", "council"):
                self.model.memory.history(self.scope)
            reset = False
            if self.view and (
                view["key"] != self.view["key"]
                or view["name"] != self.view["name"]
                or datetime.fromtimestamp(view["read_at"]).date() != datetime.fromtimestamp(self.view["read_at"]).date()
            ):
                reset = bool(self.assume or self.covering)
                self.clear_assumptions()
            self.view = view
            if self.selected not in view["items"]:
                self.selected = next((c["id"] for c in view["open"] or view["cases"]), None)
            self.draw()
            if decision is not None:
                resolve(decision, self.model, self)
            if reset and self.tab in self.SCENARIO_TABS:
                self.footer.set_text(
                    "The reading or date changed. I cleared the assumptions. Review the new reading first."
                )
            return True

        if not self.guard(load):
            self.unavailable()

    def unavailable(self):
        # Drop the failed reading, including any selection and in-flight handoff.
        # Retry only on Refresh or a deliberate change to another listed scope.
        self.view = None
        self.selected = None
        self.history_count = 10
        self.clear_assumptions()
        self.all_tasks = False
        if not self.guard(self.draw):
            self.clear()
            self.title.set_text("Reading unavailable")
            txt(self.body, "This panel could not be loaded. Refresh to try again.", "warn")
            self.body.show_all()

    def switch(self, scope):
        if scope == self.scope or not scope:
            return
        self.comparing = False
        self.scope = scope
        self.days, self.away = 30, True
        self.history_count = 10
        self.selected = None
        self.clear_assumptions()
        self.all_tasks = False
        self.tab = "focus"
        self.reload()

    def visit(self, tab):
        self.tab = tab
        if self.view and tab in self.DESKTOP_TABS + self.SCENARIO_TABS + ("memory",):
            # New tests, assumption changes and the map all start from a
            # fresh scoped reading. Only carry a preview across equal readings.
            self.reload()
        elif not self.guard(self.draw):
            self.unavailable()

    def clear(self):
        self._fits = []
        self.memory_search = None
        self.stop_summary()
        if getattr(getattr(self, "center", None), "local_review", False) is True:
            self.center.leave_plan(self)
        if self.open_panel:
            self.open_panel.close()
            self.open_panel = None
        if self.visit_panel:
            self.visit_panel.close()
            self.visit_panel = None
        if self.handoff:
            self.handoff.close()
            self.handoff = None
        self.chart = None
        self.selected_projection = None
        self.motion = self.insight = None
        self.host_current = False
        for child in self.body.get_children():
            child.destroy()
        self.scroll.get_vadjustment().set_value(0)

    def draw(self):
        self.clear()
        reading.begin(self)
        ready = self.view is not None
        self.create_button.set_sensitive(ready)
        for key, b in self.nav.items():
            b.set_sensitive(ready or key in self.DESKTOP_TABS)
            op = b.get_style_context().add_class if self.tab == key else b.get_style_context().remove_class
            op("chosen")
        self.title.set_text(
            dict(
                focus="What needs attention",
                outlook="Living Future",
                shadow="Shadow Mode",
                memory="Memory",
                apps="Presence",
                perspective="Perspective",
                council="Review team",
                spark="This DGX",
            )[self.tab]
        )
        if ready:
            self.kicker.set_text(
                self.view["name"].upper() + "    /    " + datetime.now().strftime("%a, %b %-d").upper()
            )
            self.footer.set_text(
                "Read at "
                + datetime.fromtimestamp(self.view["read_at"]).strftime("%-I:%M:%S %p")
                + "    ·    "
                + self.view["note"]
            )
            if self.view["state"] != "current":
                txt(self.body, self.view["note"], "warn")
        else:
            self.kicker.set_text("FRANCIS HOME")
            txt(self.body, "Workspace unavailable. Check saved records in This DGX or refresh to try again.", "warn")
            if self.tab not in self.DESKTOP_TABS:
                self.title.set_text("Reading unavailable")
                txt(self.body, "Presence and This DGX are still available.", "body")
        if ready or self.tab in self.DESKTOP_TABS:
            getattr(self, self.tab)()
        self.recap_button.set_visible(
            bool(ready and self.view["state"] == "current" and self.tab in ("focus", "memory", "shadow", "outlook"))
        )
        if self.now_button:
            self.now_button.set_visible(bool(ready and self.tab in ("focus", "memory", "shadow")))
        self.summary_button.set_visible(self.summary_available())
        self.body.show_all()
        self.scroll.get_vadjustment().set_value(0)
        return True

    def pick(self, k, tab="focus"):
        self.selected = k
        self.visit(tab)

    def card(self, parent=None, hero=False):
        return box(parent or self.body, True, 9, cls="card hero" if hero else "card")

    def empty(self):
        p = self.card(hero=True)
        txt(p, "No open commitments" if self.view["state"] == "current" else "I need a current source.", "lead")
        txt(p, "Add a commitment, its due date and who can cover it. This stays on your DGX.")
        btn(box(p), "Add commitment", self.edit, "strong")

    def linked_dates(self, view, parent, days=30, completed=()):
        from francis_timing import windows

        try:
            return windows(view, datetime.fromtimestamp(view["read_at"]).date(), days, completed)
        except ValueError:
            if view["open"]:
                txt(parent, "Linked dates could not be verified. Check the source.", "meta")
            return {}

    def deadline_link(self, parent, view, key, earlier):
        if not earlier:
            return
        from francis_timing import describe, windows
        from francis_plan_review import scenario, BASE

        day = datetime.fromtimestamp(view["read_at"]).date()
        tab = self.tab
        choice = scenario(self) if tab == "outlook" else BASE

        def verify():
            if (
                self.closed
                or self.view is not view
                or self.scope != view["scope"]
                or self.tab != tab
                or day != date.today()
                or (tab == "outlook" and (self.comparing or scenario(self) != choice))
            ):
                raise ValueError(CHANGED)
            fresh = self.model.fresh(view)
            if windows(fresh, day, choice.days, choice.done).get(key) != earlier:
                raise ValueError(CHANGED)

        def fill(p, _):
            modal = self.dialog
            txt(p, "LINKED DATES    /    " + str(choice.days) + " DAYS", "kicker")
            source = view["items"][key]["due"]
            follow = date.fromisoformat(earlier.due)
            if source:
                gap = (date.fromisoformat(source) - follow).days
                lead = f"The follow-up is due {gap} " + ("day" if gap == 1 else "days") + " before this task."
            else:
                lead = (
                    "This task has no date. The follow-up "
                    + ("was" if earlier.overdue else "is")
                    + f" due {follow:%b %-d, %Y}."
                )
            txt(p, lead, "sub", limit=43)
            txt(p, "Each step needs the one above it. Check when the first step must be ready.", "meta", limit=46)
            scroll = pack(p, Gtk.ScrolledWindow(), True)
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_min_content_height(min(248, 50 * len(earlier.path)))
            body = box(v=True, gap=10)
            body.set_margin_end(14)
            scroll.add(body)
            for i, step in enumerate(earlier.path):
                row = view["items"][step]
                if i:
                    rule(body)
                band = box(body)
                txt(band, str(i + 1).zfill(2), "ice")
                txt(band, row["title"], "body", True, 28)
                when = date.fromisoformat(row["due"]).strftime("%b %-d, %Y") if row["due"] else "No date"
                txt(band, when, "ice" if step == earlier.key else "meta", limit=16)

            def open_target():
                if self.dialog is not modal:
                    return
                try:
                    verify()
                finally:
                    modal.destroy()
                self.focus_record(view, earlier.key)

            btn(box(p), "Open in Focus", lambda: self.guard(open_target), "strong")

        def inspect():
            verify()
            self.form("Deadline trace", None, fill)

        line = box(parent)
        txt(line, describe(earlier), "warn" if earlier.overdue else "ice", True, 42)
        btn(line, "Trace deadline", lambda: self.guard(inspect), "minimal")

    def focus(self):
        v = self.view
        c = v["items"].get(self.selected)
        if not c:
            self.empty()
            return
        rows = self.model.memory.history(self.scope)
        tip = self.model._review(v, c["id"], rows)
        p = self.card(hero=True)
        columns = reading.Columns(p, inset=21)
        r = box(columns.left, gap=20)
        text = box(r, True, 8, True)
        txt(text, ("YOUR PLAN" if c["local"] else "HERMES") + "    /    " + c["status"].upper(), "kicker")
        txt(text, c["title"], "lead", limit=38)
        txt(text, tip["recommendation"], "body", limit=50)
        dates = box(text, True, 6)
        deadlines = self.linked_dates(v, dates)
        self.deadline_link(dates, v, c["id"], deadlines.get(c["id"]))
        if not dates.get_children():
            dates.destroy()
            dates = None
        progress = sum(t["status"] == "done" for t in v["cases"])
        txt(text, f"{len(v['open'])} open    ·    {progress} marked done in this workspace", "meta", limit=60)
        atlas = box(r, True, 2)
        pack(atlas, Constellation(v["cases"], self.selected, self.pick), True)
        links = sum(sum(p in v["items"] for p in s["depends"]) for s in v["cases"])
        records = len(v["cases"])
        label = txt(
            atlas,
            f"{records} {'record' if records == 1 else 'records'}   ·   {links} {'link' if links == 1 else 'links'}",
            "meta",
        )
        label.set_xalign(0.5)
        actions = box(columns.right)
        btn(
            actions,
            "Review decision" if c["status"] != "done" else "Review record",
            lambda: self.visit("shadow" if c["status"] != "done" else "council"),
            "strong",
        )
        btn(actions, "Evidence", self.evidence)
        if c["local"]:
            btn(actions, "Edit plan", lambda: self.edit(c))
            self.plan_action(actions, v, c["id"], tip)
        elif c["raw_status"] in ("blocked", "review"):
            caption = "Check blocker" if c["raw_status"] == "blocked" else "Check review"
            if getattr(self.center, "local_review", False):
                caption = "Discuss in Reply"
            btn(actions, caption, self.discuss)
        else:
            self.plan_action(actions, v, c["id"], tip)
        extra = box(columns.right, True, 8)
        from francis_reconsider import offer

        offer(self, extra, v, c["id"], history=rows, advice=tip)
        from francis_coverage_view import focus as show_coverage

        show_coverage(self, extra, c)
        from francis_moment_view import focus as moment_controls

        moment_controls(self, extra, v, c["id"])
        if tip["principles"]:
            self.show_guidance(extra)
        work = reading.Columns(self.body, gap=12)
        band = box(work.left)
        txt(band, "Your work", "sub", True)
        review = box(band)
        if getattr(self.center, "coordinator", None):
            from francis_review_view import show

            show(self, review)
        self.list_toggle = btn(
            band, "Open only" if self.all_tasks else "Include completed", self.toggle_list, "minimal"
        )
        btn(band, "+   Add commitment", self.edit)
        rows = self.card(work.right)
        items = v["open"] + [q for q in v["cases"] if q["status"] == "done" and self.all_tasks]
        if not items:
            txt(rows, "No open records in this reading.", "meta")
        titles = []
        for k, row in enumerate(items):
            if k:
                rule(rows)
            line = box(rows)
            status = row["status"]
            desc = box(line, False, 10, True)
            txt(desc, status.capitalize(), row_style(status)).set_size_request(72, -1)
            txt(desc, row["title"], "", True, 43)
            txt(desc, date_label(row["due"]), "meta")
            titles.append(desc)
            button = btn(line, "Selected" if c == row else "Inspect", lambda key=row["id"]: self.pick(key), "minimal")
            button.set_sensitive(c != row)
            button.set_valign(Gtk.Align.CENTER)
        away = box(work.right)
        txt(away, "If you stepped away today, what would wait?", "body", True, 42)
        btn(away, "Run 30-day test", self.start_absence)

        def fit(space):
            narrow = bool(space)
            columns.fit(space)
            work.fit(space)
            reading.place(columns.right if narrow else r, text, True)
            if not narrow:
                r.reorder_child(text, 0)
            else:
                columns.right.reorder_child(text, 0)
            reading.place(columns.left if narrow else columns.right, actions)
            if not narrow:
                columns.right.reorder_child(actions, 0)
            reading.place(columns.left if narrow else band, review)
            if not narrow:
                band.reorder_child(review, 1)
            if dates:
                reading.stack_lines(dates, narrow)
            reading.stack_lines(extra, narrow)
            for group in (actions, band, away, *titles):
                reading.vertical(group, narrow)
            for group in titles:
                group.set_spacing(2 if narrow else 10)

        reading.layout(self, fit)

    def toggle_list(self):
        self.all_tasks = not self.all_tasks
        self.visit("focus")

    def clear_assumptions(self):
        self.assume.clear()
        self.covering.clear()

    def start_absence(self):
        from francis_scenario_view import confirm_leave

        confirm_leave(self, "Discard and start", lambda _: self.absence())

    def absence(self):
        self.comparing = False
        self.days = 30
        self.away = True
        self.clear_assumptions()
        self.visit("outlook")

    def plan_action(self, parent, view, key, tip=None):
        if (
            getattr(self.center, "local_review", False) is not True
            or view["state"] != "current"
            or view["items"][key]["status"] == "done"
        ):
            return
        origin = self.tab

        def choose():
            if not _human_event() or self.closed or self.dialog or self.view is not view or self.tab != origin:
                return
            if self.center.open_plan(self, key, expected=tip["binding"] if tip else None):
                self.window.iconify()

        btn(parent, "Review in Reply", lambda: self.guard(choose), "minimal")

    def discuss(self):
        def share():
            reading = self.model.fresh(self.view)
            key = self.selected
            c = reading["items"][key]
            if c["local"] or c["raw_status"] not in ("blocked", "review") or reading["scope"] != self.scope:
                raise ValueError(CHANGED)
            if getattr(self.center, "local_review", False):
                draft = dict(time=time.monotonic(), board=self.scope, task=key)
                self.center.open_discussion(draft, reading=reading)
            else:
                # An old controller can keep its draft. Use the same local
                # specialist and reviewer here without involving its chat.
                self.view = reading
                self.visit("council")
                if (
                    not self.handoff
                    or not self.handoff.current()
                    or self.handoff.key != key
                    or self.handoff.view["key"] != reading["key"]
                ):
                    raise ValueError(CHANGED)
                self.handoff.start()

        self.guard(share)

    def perspective(self):
        from francis_perspective_view import show

        self.chart = show(self)

    def refresh_attention(self, status):
        if self.motion is None:
            return
        report = status.get("glide") or {}
        if not self.center and report.get("version") == 1:
            value = "Use Explore here. The running Francis controls manage automatic movement."
        elif not self.center or report.get("version") != 1:
            value = "New movement takes effect when Francis next opens."
        elif not self.center.engine.prefs.context:
            value = "Context is off in Francis controls."
        elif not self.center.active():
            value = "Francis is paused."
        elif status.get("galaxy_open"):
            value = "Free movement rests while the map is open."
        elif not report.get("available"):
            value = "Movement channel unavailable."
        else:
            state = {
                "approach": "Approaching an app",
                "tool": "Moving to a requested point",
                "explore": "Exploring freely",
                "settling": "Slowing to rest",
                "drift": "Gliding along the edge",
                "resting": "At rest",
            }.get(report.get("state"), "Unknown")
            value = self.attention.state + "    ·    " + state
        if self.open_panel:
            self.open_panel.expire()
        if self.visit_panel:
            self.visit_panel.expire(status)
        if getattr(self, "layout_status", None):
            field = self.center.peripheral
            saved = self.center.layout_saved
            message = (
                "Layout setting unavailable. Check local storage."
                if self.center.layout_error
                else "Always on    ·    " + field.describe()
                if saved and field.enabled
                else "Always on    ·    Paused until Francis and app context are active."
                if saved
                else field.describe()
            )
            self.layout_status.set_text(message)
            label = "Turn off" if saved else "Stop layout awareness" if field.enabled else "Start for this session"
            self.layout_switch.set_label(label)
            self.layout_switch.get_accessible().set_name(label)
            self.layout_always.set_visible(not saved)
        self.motion.set_text(value)
        self.insight.set_text(self.attention.insight())

    def apps(self):
        from francis_attention import ROLES, MODES

        self.kicker.set_text("PERSONAL    /    THIS DESKTOP")
        self.footer.set_text(
            "Session patterns fade after 30 minutes. Only roles and settings you choose are saved on this DGX."
        )
        mem = self.attention.patterns
        cfg = mem.config()
        apps = self.attention.inventory(force=True)
        from francis_apps import locate

        active = {a.key: a for a in apps if any(locate(apps, k) == a for k in (a.declared or a.aliases))}
        p = self.card(hero=True)
        band = box(p)
        txt(band, "How I move", "lead", True)
        choice = combo(band, MODES, cfg["mode"])
        choice.get_accessible().set_name("Movement")

        def verify_controls():
            if self.tab != "apps" or self.attention.patterns is not mem or choice.get_toplevel() is not self.window:
                raise ValueError("App choices changed. Refresh Presence and review again.")

        def reset_contact(paused=False):
            if paused:
                self.attention.pause(self.read())
            else:
                self.attention.hold(self.read())
                self.attention.last = self.attention.current = None
            if self.center:
                current = getattr(getattr(self.center, "coordinator", None), "awareness", None)
                if current:
                    current.forget_app()
                self.center.generation += 1
                self.center.last_category = None
                self.center.next_sample = 0

        def save_mode():
            verify_controls()
            mode = choice.get_active_id()
            mem.mode(mode, expected=cfg)
            reset_contact(paused=mode == "off")
            self.visit("apps")

        btn(band, "Apply", lambda: self.guard(save_mode), "strong")
        txt(
            p,
            {
                "free": "I can cross the desktop, turn toward open space and stop wherever I settle. I stay still while you reply.",
                "purpose": "I glide to the edge of the app when you settle into it, then stay there.",
                "still": "I stay put unless you ask me to move. Local app learning stays on.",
                "off": "Local app learning and independent movement are paused.",
            }[cfg["mode"]],
            "body",
        )
        self.layout_status = None
        self.motion = txt(p, "", "ice")
        p = self.card()
        head = box(p)
        txt(head, "What I notice", "sub", True)
        counts = txt(head, str(len(apps)) + " launchers    /    " + str(len(active)) + " recognizable", "meta")
        self.insight = txt(p, "", "body")
        txt(
            p,
            "I follow the app you settle into, including your browser. I learn app switches locally, without reading documents, sites or messages.",
            "meta",
        )
        if getattr(self.center, "peripheral", None):
            q = self.card()
            txt(q, "Peripheral awareness", "sub")
            txt(
                q,
                "About every five seconds, check visible window categories and their approximate positions. Wait for a steady foreground before asking a question. Ignore background changes.",
                "body",
                limit=65,
            )
            txt(
                q,
                "No titles or images. Readings expire after eight seconds. Always on resumes after a pause and on your next sign-in. Turn off removes that preference.",
                "meta",
                limit=65,
            )
            self.layout_status = txt(q, "", "ice", limit=60)

            def choose(mode):
                self.guard(lambda: self.center.choose_layout(mode))
                self.refresh_attention(self.read() or {})

            line = box(q)
            self.layout_switch = btn(
                line,
                "Start for this session",
                lambda: choose("off" if self.center.layout_saved or self.center.peripheral.enabled else "once"),
            )
            self.layout_always = btn(line, "Always on", lambda: choose("always"), "strong")
            self.layout_always.set_no_show_all(True)
        self.refresh_attention(self.read() or {})
        opts = {a.key: a.name for a in sorted(apps, key=lambda a: (not a.eligible, a.name.casefold()))}
        if not opts:
            txt(p, "No supported launchers were found.", "warn")
        else:
            row = box(p)
            selected = self.app_key if self.app_key in opts else next(iter(opts))
            picker = combo(row, opts, selected, 28)
            picker.get_accessible().set_name("Installed app")
            note = txt(row, "", "ice", True, 35)
            windows = {}

            def caption():
                role = cfg["apps"].get(self.app_key)
                info = (
                    "Excluded"
                    if role == "ignore"
                    else "Saved   ·   " + ROLES[role]
                    if role
                    else "Catalog only"
                    if self.app_key not in active
                    else "Eligible   ·   " + active[self.app_key].group.capitalize()
                )
                n = windows.get(self.app_key, 0)
                note.set_text(info + (f"    ·    {n} windows" if n > 1 else ""))

            def selected_app():
                self.app_key = picker.get_active_id()
                role = cfg["apps"].get(self.app_key)
                caption()
                self.visit_panel.choose(active.get(self.app_key))
                if self.visit_panel.task is None:
                    self.visit_panel.method.set_active_id("follow" if windows.get(self.app_key, 0) > 1 else "single")
                teach.set_sensitive(self.app_key in active)
                forget.set_sensitive(bool(role or self.app_key in mem.counts()[0]))

            def verify_app(key):
                verify_controls()
                try:
                    latest = self.attention.inventory(force=True)
                except (OSError, ValueError, TypeError, RuntimeError, GLib.Error):
                    raise ValueError("App list unavailable. Refresh Presence and try again.") from None
                if (
                    latest != apps
                    or self.app_key != key
                    or picker.get_active_id() != key
                    or picker.get_toplevel() is not self.window
                ):
                    raise ValueError("App list changed. Refresh Presence and review again.")

            def review():
                a = active[self.app_key]
                role = cfg["apps"].get(a.key, a.group if a.group in ROLES else "choose")

                def fill(p, field):
                    txt(p, a.name, "body")
                    field(
                        "role",
                        "How do you use this app?",
                        role,
                        options=dict({"choose": "Choose a role"}, **ROLES, ignore="Exclude this app"),
                    )
                    txt(
                        p,
                        "Only the role is remembered. Excluding this app also clears its recent visits.",
                        "meta",
                        limit=42,
                    )
                    if role == "ignore":
                        txt(
                            p,
                            "Choosing a role removes the exclusion. Francis can notice this app again when learning is on.",
                            "warn",
                            limit=42,
                        )

                def save(d):
                    verify_app(a.key)
                    mem.remember(a.key, d["role"], expected=cfg)
                    reset_contact()

                self.form("Teach Francis", "Save choice", fill, save, desktop=True)

            def remove():
                key = self.app_key
                role = cfg["apps"].get(key)

                def fill(p, field):
                    txt(p, opts[key], "body", limit=42)
                    if role == "ignore":
                        txt(
                            p,
                            "Remove this exclusion? Francis can notice this app again when learning is on.",
                            "warn",
                            limit=42,
                        )
                    elif role:
                        txt(p, "Remove the saved role (" + ROLES[role] + ") and recent visits?", "body", limit=42)
                    else:
                        txt(p, "Forget recent visits to this app? There is no saved role.", "body", limit=42)

                def save(_):
                    verify_app(key)
                    mem.forget(key, expected=cfg)
                    reset_contact()

                self.form("Forget this app", "Forget", fill, save, danger=True, desktop=True)

            teach = btn(row, "Teach me", review)
            forget = btn(row, "Forget", remove, "minimal")
            from francis_visit_view import Visit

            self.visit_panel = Visit(self, p)
            changed = picker.connect("changed", lambda *_: selected_app())

            def filter_apps(matches):
                visible = [key for key in opts if matches is None or key in matches]
                if not visible:
                    return
                prior = self.app_key
                windows.clear()
                windows.update(matches or {})
                with picker.handler_block(changed):
                    picker.remove_all()
                    for key in visible:
                        n = windows.get(key, 0)
                        picker.append(key, opts[key] + (f"  ({n})" if n > 1 else ""))
                    picker.set_active_id(prior if prior in visible else visible[0])
                if self.app_key != picker.get_active_id():
                    selected_app()
                else:
                    caption()
                    if windows.get(prior, 0) > 1 and self.visit_panel.task is None:
                        self.visit_panel.method.set_active_id("follow")

            from francis_open_view import OpenApps

            self.open_panel = OpenApps(self, head, counts, apps, filter_apps)
            selected_app()
        row = box(self.body)

        def permissions():
            def fill(p, field):
                txt(
                    p,
                    "When you send a message, Francis can use the role you chose for a recently active app. Its name, usage and location stay here.",
                    "body",
                    limit=47,
                )
                field(
                    "share",
                    "Reviewed roles in Reply",
                    "yes" if cfg["share"] else "no",
                    options={"no": "Keep on this DGX", "yes": "Include on send with chat context"},
                )
                txt(
                    p,
                    "Sharing also requires “Include context when I send a message” in Francis controls. The local model can then see the role.",
                    "meta",
                    limit=47,
                )

            def save(d):
                verify_controls()
                mem.sharing(d["share"] == "yes", expected=cfg)
                reset_contact()

            self.form("Reply privacy", "Save", fill, save, desktop=True)

        btn(row, "Reply privacy", permissions)
        txt(row, "Roles eligible with chat context" if cfg["share"] else "Saved roles stay local", "meta", True, 33)

        def erase():
            def save(_):
                verify_controls()
                mem.clear_and_pause(expected=cfg)
                reset_contact(paused=True)

            self.form(
                "Clear app memory",
                "Clear and pause",
                lambda p, f: txt(
                    p,
                    "Forget all saved app roles, exclusions and visits, turn sharing off and pause app learning?",
                    "body",
                    limit=46,
                ),
                save,
                danger=True,
                desktop=True,
            )

        btn(row, "Clear and pause", erase, "minimal")
        self._unlisted_apps(cfg, apps)

    def _unlisted_apps(self, cfg, apps):
        """Previously saved choices can outlive their desktop launchers."""
        from francis_attention import ROLES

        missing = sorted(cfg["apps"].keys() - {app.key for app in apps})
        if not missing:
            return
        mem = self.attention.patterns
        panel = self.card()
        txt(panel, "Saved choices for unavailable apps", "sub")
        txt(
            panel,
            "These launchers aren’t in the current app list. Francis saved your choices by ID, without app names.",
            "meta",
        )
        row = box(panel)
        # The position keeps even identical short IDs distinct in this reading.
        labels = {key: f"App {i}   ·   {key[:8]}" for i, key in enumerate(missing, 1)}
        picker = combo(row, labels, missing[0])
        picker.get_accessible().set_name("Unavailable app")
        note = txt(row, "", "ice", True, 25)

        def describe(key):
            role = cfg["apps"][key]
            return "Excluded" if role == "ignore" else "Saved role   ·   " + ROLES[role]

        def select(*_):
            choice = picker.get_active_id()
            note.set_text(describe(choice) if choice in labels else "")

        picker.connect("changed", select)
        select()

        def review():
            key = picker.get_active_id()
            if key not in labels:
                return

            def fill(p, field):
                txt(p, labels[key] + "   ·   " + describe(key), "body", limit=44)
                if cfg["apps"][key] == "ignore":
                    txt(
                        p,
                        "Remove this exclusion? If the app returns, Francis can notice it again when learning is on.",
                        "warn",
                        limit=44,
                    )
                else:
                    txt(p, "Remove this saved role and any recent visits for this app?", "body", limit=44)
                txt(p, "Other app choices, learning and sharing settings stay the same.", "meta", limit=44)

            def save(_):
                try:
                    latest = self.attention.inventory(force=True)
                except (OSError, ValueError, TypeError, RuntimeError, GLib.Error):
                    raise ValueError("App list unavailable. Refresh Presence and try again.") from None
                if (
                    latest != apps
                    or self.tab != "apps"
                    or self.attention.patterns is not mem
                    or picker.get_toplevel() is not self.window
                    or picker.get_active_id() != key
                ):
                    raise ValueError("App list changed. Refresh Presence and review again.")
                mem.forget(key, expected=cfg)
                self.attention.hold(self.read())
                self.attention.current = self.attention.last = None
                if self.center:
                    current = getattr(getattr(self.center, "coordinator", None), "awareness", None)
                    if current:
                        current.forget_app()
                    self.center.generation += 1
                    self.center.last_category = None

            self.form("Forget this saved choice?", "Forget choice", fill, save, danger=True, desktop=True)

        btn(row, "Forget entry", review, "minimal")

    def outlook(self):
        v = self.view
        today = datetime.fromtimestamp(v["read_at"]).date()
        end = today + timedelta(days=self.days - 1)
        from francis_baseline_view import header

        if today != date.today():
            txt(self.body, "The date changed. Refresh to start a new scenario.", "warn")
            return
        from francis_scenario_check import verify

        rows = None
        try:
            if v["open"]:
                rows = rehearse(v, self.days, self.away, self.assume, today, covering=self.covering)
                verify(v, rows, today, days=self.days, away=self.away, completed=self.assume, covering=self.covering)
        except (ValueError, KeyError, TypeError, OverflowError):
            rows = None
        if header(self, today, verified=rows is not None):
            return
        from francis_scenario_view import panel

        panel(self, verified=rows is not None)
        if not v["open"]:
            self.empty()
            return
        controls = box(self.body)
        mode = combo(controls, {"away": "I’m away", "here": "I’m available"}, "away" if self.away else "here")
        mode.get_accessible().set_name("Availability")
        mode.connect("changed", lambda w: self.horizon(away=w.get_active_id() == "away"))
        period = combo(controls, {str(d): f"{d} days" for d in (7, 30, 90)}, str(self.days))
        period.get_accessible().set_name("Time horizon")
        period.connect("changed", lambda w: self.horizon(days=int(w.get_active_id())))
        txt(controls, f"{today:%b %-d} – {end:%b %-d, %Y}", "meta", True)
        btn(controls, "Reset scenario", self.absence, "minimal")
        if rows is None:
            p = self.card(hero=True)
            txt(p, "Preview unverified", "lead")
            txt(
                p,
                "The records are incomplete or the calculations disagree. Refresh or check the source before relying on coverage.",
                "warn",
            )
            btn(box(p), "Open Focus", lambda: self.visit("focus"))
            return
        deadlines = self.linked_dates(v, self.body, self.days, self.assume)
        pts = [rows[q["id"]] for q in v["open"]]
        waiting = sum(r["state"] == "waiting" for r in pts)
        away = sum(r["state"] == "away" for r in pts)
        unknown = sum(r["state"] == "unknown" for r in pts)
        blocked = sum(r["state"] == "blocked" for r in pts)
        undated = sum(not r["due"] and r["state"] != "restored" for r in pts)
        p = self.card(hero=True)
        change = (
            "BACKUP + COMPLETION"
            if self.covering and self.assume
            else (
                "SIMULATED BACKUP"
                if self.covering
                else "SIMULATED COMPLETION"
                if self.assume
                else "ABSENCE TEST"
                if self.away
                else "BASELINE"
            )
        )
        txt(p, "WHAT IF    /    " + change, "kicker")
        txt(p, "A second calculation matched this preview. Actual coverage still needs confirmation.", "meta")
        if away:
            lead = f"{away} {'item needs' if away == 1 else 'items need'} your coverage"
        elif blocked:
            lead = f"{blocked} {'item is' if blocked == 1 else 'items are'} already blocked"
        elif waiting:
            lead = f"{waiting} {'item still needs' if waiting == 1 else 'items still need'} a prerequisite"
        elif unknown:
            lead = "Some work still needs verification."
        elif all(r["state"] == "restored" for r in pts):
            lead = "All open items are assumed complete."
        elif deadlines:
            lead = "Check the order of the deadlines."
        elif self.covering:
            lead = "This would cover the work that needs you."
        else:
            lead = "No direct coverage gap in this reading."
        txt(p, lead, "lead")
        txt(
            p,
            f"{blocked} already blocked    ·    {waiting} waiting    ·    {unknown} unverified    ·    {undated} undated",
        )
        if self.covering or self.assume:
            before = sum(r["without_assumptions"] == "away" for r in pts)
            freed = sum(r["without_assumptions"] == "waiting" and r["state"] == "covered" for r in pts)
            delta = f"Needs you   {before} → {away}    ·    " + (
                f"{freed} no longer waiting, with coverage." if freed else "No work is assigned or completed."
            )
            txt(p, delta, "ice")
        elif blocked:
            txt(p, "Check the existing blocks first. Changing who covers the work won’t clear them.", "ice")
        else:
            txt(p, "Only this preview changes. No work is assigned or completed.", "ice")
        if deadlines:
            count = len(deadlines)
            txt(
                p,
                ("One prerequisite needs" if count == 1 else f"{count} prerequisites need")
                + " a timing check. Use Trace deadline on the affected items.",
                "meta",
            )
        for c in v["open"]:
            key = c["id"]
            r = rows[key]
            p = self.card()
            if key == self.selected:
                self.selected_projection = p
            band = box(p)
            txt(band, c["title"], "sub", True, 40)
            txt(band, date_label(c["due"]), "meta")
            self.plan_action(band, v, key)
            btn(band, "Open in Focus", lambda k=key: self.focus_record(v, k), "minimal")
            a = r["state"]
            other = r["without_assumptions"] if self.assume or self.covering else r["now"]
            state = "Backup assumed" if r["coverage_assumed"] and a == "covered" else LABEL[a]
            why = (LABEL[other] + "  →  " if a != other else "") + state
            detail = r["detail"].removesuffix(" No due date.").removeprefix("Already blocked. ")
            if a == "covered":
                detail = (
                    "Your delegate is listed. Delivery still needs verification."
                    if c["owner"] == "delegate"
                    else "This is on your own plan."
                )
                if r["coverage_assumed"]:
                    detail = "Actual coverage and delivery are unchanged."
            if a == "restored":
                detail = "No completion was recorded."
            if a == "blocked":
                detail = "This was already on hold before the scenario."
                if r["coverage_dependency"]:
                    detail += " A prerequisite has a simulated backup."
            if a == "unknown" and detail == "Owner coverage unverified.":
                detail = "No confirmed person to cover this."
            txt(p, why + "    ·    " + detail, row_style(a))
            self.deadline_link(p, v, key, deadlines.get(key))
            actions = box(p)
            if v["state"] == "current" and c["owner"] in ("", "self") and key not in self.assume:
                btn(
                    actions,
                    "Undo backup" if key in self.covering else "Try backup",
                    lambda k=key: self.assumption(k, backup=True),
                )
            if key not in self.covering:
                btn(
                    actions,
                    "Undo assumption" if key in self.assume else "Assume done",
                    lambda k=key: self.assumption(k),
                )
            if r["coverage_assumed"] and a == "blocked":
                txt(actions, "A backup would leave this blocked.", "ice", True, 32)
            if not c["local"] and v["state"] == "current":
                from francis_coverage_view import edit as edit_coverage, describe

                row = box(p)
                note = v["coverage"].get(key)
                if c.get("coverage_state") == "current":
                    txt(row, "Your note    ·    " + describe(note), "ice", True, 46)
                elif note:
                    why = (
                        "Check the clock. The saved note is excluded."
                        if c.get("coverage_clock")
                        else "Source changed. The saved note is excluded."
                    )
                    txt(row, why, "warn", True)
                else:
                    txt(row, "No local coverage recorded.", "meta", True)
                btn(row, "Review coverage" if note else "Set coverage", lambda k=key: edit_coverage(self, k), "minimal")
            if (
                r["affected"]
                and not r["coverage_dependency"]
                and not r["coverage_assumed"]
                and a == other
                and a == "waiting"
            ):
                txt(p, "A prerequisite’s coverage changed in this scenario.", "ice")
            if len(r["path"]) > 1:
                band = box(p)
                cause = r["path"][-1]
                # The verdict explains one chain. Other branches may have backups.
                path = r["path"][1:]
                path = path if len(path) <= 4 else path[:2] + [None] + path[-1:]
                titles = [
                    "…" if dep is None else v["items"].get(dep, {}).get("title", "Missing record") for dep in path
                ]
                txt(band, "Waits on   /   " + "  →  ".join(titles), "meta", True, 52)
                if cause in v["items"] and cause != key and len(set(r["path"])) == len(r["path"]):
                    btn(band, "Open prerequisite", lambda k=cause: self.focus_record(v, k), "minimal")
            if r["period"] == "overdue":
                txt(p, "The recorded deadline has passed.", "warn")
        txt(
            self.body, "The test considers recorded commitments only. An owner label cannot guarantee delivery.", "meta"
        )

    def focus_record(self, view, key):
        """A scenario link can only open the exact record reviewed in this workspace."""

        def open_record():
            if self.view is not view or self.scope != view["scope"] or key not in view["items"]:
                raise ValueError(CHANGED)
            current = self.model.fresh(view)
            if datetime.fromtimestamp(view["read_at"]).date() != datetime.fromtimestamp(current["read_at"]).date():
                raise ValueError(CHANGED)
            self.view = current
            self.all_tasks = current["items"][key]["status"] == "done"
            self.pick(key)

        self.guard(open_record)

    def assumption(self, key, *, backup=False):
        group = self.covering if backup else self.assume
        if key in group:
            group.remove(key)
        else:
            (self.assume if backup else self.covering).discard(key)
            group.add(key)
        self.selected = key
        self.visit("outlook")

    def horizon(self, days=None, away=None):
        if days is not None:
            self.days = days
        if away is not None:
            self.away = away
        self.visit("outlook")

    def show_guidance(self, parent):
        view, key = self.view, self.selected
        book = self.model.guidance(view, key)
        if not book.linked and not book.other:
            return
        line = box(parent)
        summary = box(line, True, 3, True)
        if book.linked:
            first = book.linked[0]
            txt(summary, "Saved guidance   ·   " + first.relation + "   ·   " + first.date, "meta", limit=50)
            txt(summary, book.excerpt, "good", limit=48)
        else:
            txt(summary, "Workspace guidance   ·   No link to this item", "meta", limit=48)
        if book.linked and view["state"] == "current" and view["items"][key] in view["open"]:
            btn(line, "Ask with guidance", lambda: self.ask_guidance(view, key, book.linked[0]), "minimal").set_valign(
                Gtk.Align.CENTER
            )
        btn(line, "View guidance", lambda: self.guard(lambda: self.guidance_form(view, key, book))).set_valign(
            Gtk.Align.CENTER
        )

    def catch_up(self):
        from francis_recap_view import show

        self.guard(lambda: show(self))

    def ask_guidance(self, view, key, ref):
        from francis_counsel_view import open_note

        self.guard(lambda: open_note(self, view, key, ref))

    def guidance_form(self, view, key, book):
        def current(ref):
            if self.view is not view or self.scope != view["scope"] or self.selected != key:
                raise ValueError(CHANGED)
            return self.model.inspect_guidance(view, key, ref)

        linked = bool(book.linked)
        first = current((book.linked if linked else book.other)[0])

        def fill(p, field):
            modal = self.dialog
            panel = box(p, True, 10)

            def page(related, pos, row=None):
                group = book.linked if related else book.other
                ref = group[pos]
                if row is None:
                    row = current(ref)
                for old in panel.get_children():
                    old.destroy()
                header = box(panel, gap=6)
                txt(header, str(pos + 1) + " of " + str(len(group)), "meta", True)

                def flip(group, index):
                    try:
                        page(group, index)
                    except (ValueError, KeyError, OSError, RuntimeError):
                        modal.destroy()
                        self.footer.set_text("Saved guidance changed. Refresh before continuing.")

                if book.linked and book.other:
                    btn(header, "Other guidance" if related else "Linked guidance", lambda: flip(not related, 0))
                if len(group) > 1:
                    btn(header, "Previous", lambda: flip(related, pos - 1)).set_sensitive(pos > 0)
                    btn(header, "Next", lambda: flip(related, pos + 1)).set_sensitive(pos + 1 < len(group))
                txt(panel, ref.relation + "    ·    " + ref.date, "kicker", limit=43)
                repeats = book.related(ref)
                if len(repeats) > 1:
                    txt(
                        panel,
                        f"One decision with {len(repeats)} saved entries. Changes apply to this entry.",
                        "meta",
                        limit=48,
                    )
                scroll = pack(panel, Gtk.ScrolledWindow(), True)
                scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
                scroll.set_min_content_height(265)
                detail = box(v=True, gap=8)
                detail.set_margin_end(14)
                scroll.add(detail)
                txt(detail, row["principle"], "body", limit=44)
                if related and view["state"] == "current" and view["items"][key] in view["open"]:

                    def ask():
                        if self.guard(verify) is not None:
                            modal.destroy()
                            self.ask_guidance(view, key, ref)

                    btn(detail, "Ask with guidance", ask, "strong").set_halign(Gtk.Align.START)
                rule(detail)
                txt(detail, "Decision on " + row["title"], "body", limit=44)
                if not belongs(view, row):
                    txt(detail, "The original item is outside this reading.", "meta", limit=46)
                elif row["title"] != view["items"][row["case_id"]]["title"]:
                    txt(detail, "Now called " + view["items"][row["case_id"]]["title"], "meta", limit=46)
                txt(detail, "Francis suggested   ·   " + row["recommendation"], "meta", limit=46)
                txt(detail, "You chose   ·   " + row["choice"], "body", limit=44)
                if row["choice_reason"]:
                    txt(detail, "Your reasoning   ·   " + row["choice_reason"], "meta", limit=46)
                txt(detail, "Past outcome   ·   " + (row["outcome"] or "None recorded"), "meta", limit=46)
                txt(
                    panel,
                    "Saved in " + view["name"] + ". This describes a past decision. Check today’s evidence separately.",
                    "meta",
                    limit=49,
                )
                actions = box(panel, gap=7)

                def verify():
                    return current(ref)

                def edit(part):
                    latest = self.guard(verify)
                    modal.destroy()
                    if latest is None:
                        return
                    if part == "forget":
                        self.forget(latest, verify=verify)
                    else:
                        self.revise(latest, part, verify=verify)

                btn(actions, "Update guidance", lambda: edit("principle"))
                btn(actions, "Update outcome" if row["outcome"] else "Add outcome", lambda: edit("outcome"))
                btn(actions, "Forget", lambda: edit("forget"), "danger")
                panel.show_all()

            page(linked, 0, first)

        self.form("Saved guidance", None, fill)

    def memory(self):
        from francis_memory_view import Memory

        Memory(self, getattr(self, "_requested_memory", None))

    def open_decision(self, row):
        if not self._current_decision(row):
            return
        self._requested_memory = row
        try:
            self.visit("memory")
        finally:
            self._requested_memory = None

    def shadow(self):
        v = self.view
        memory = self.model.memory
        rows = memory.history(self.scope)
        key = self.selected
        c = v["items"].get(key)
        if c and c["status"] != "done" and v["state"] != "unavailable":
            tip = self.model._review(v, key, rows)
            p = self.card(hero=True)
            txt(p, "BEFORE YOU DECIDE    /    LOCAL REVIEW", "kicker")
            txt(p, c["title"], "lead")
            txt(p, tip["recommendation"], "")
            txt(p, tip["reason"], "body")
            txt(p, "Second opinion   ·   " + tip["dissent"], "ice")
            if tip["principles"]:
                self.show_guidance(p)
            existing = next((r for r in rows if r["case_id"] == key and r["revision"] == tip["revision"]), None)
            actions = box(p)
            if tip.get("clock_hold"):
                txt(actions, tip["clock_hold"], "warn", True, limit=36)
            elif not existing:
                btn(actions, "Save recommendation", lambda: self.begin(key, tip), "strong")
            elif existing["superseded"]:
                txt(actions, "This earlier proposal is no longer current.", "warn")
            elif existing["choice"]:
                btn(actions, "View saved choice", lambda: self.open_decision(existing), "strong")
            else:
                btn(actions, "Record my decision", lambda: self.record(existing), "strong")
            btn(actions, "Review team", lambda: self.visit("council"))
            btn(actions, "Evidence", self.evidence, "minimal")
            self.plan_action(actions, v, key, tip)
            from francis_reconsider import offer

            offer(self, p, v, key, history=rows, advice=tip)
        else:
            txt(self.body, "Select an open item in Focus to compare a decision.", "body")
            if c:
                self.show_guidance(self.body)
        txt(
            self.body,
            "Saving a recommendation records it before you decide. Only guidance you explicitly save can be reused in this workspace. Nothing here approves a task.",
            "meta",
        )
        txt(self.body, "Decision history", "sub")
        if not rows:
            txt(self.body, "No decisions saved in this workspace.", "meta")
        from francis_decisions import group_rows

        groups = group_rows(rows)
        for group in groups[: self.history_count]:
            r = group.entries[0]
            p = self.card()
            status = "Recorded" if r["choice"] else "Superseded" if r["superseded"] else "Proposal"
            if len(group.entries) > 1:
                status = f"One decision   ·   {len(group.entries)} entries"
            heading = box(p, gap=7)
            txt(heading, stamp(r["created_at"]) + "    ·    " + status, "meta", True)
            if belongs(v, r) and (r["choice"] or r["superseded"]):
                btn(heading, "Open in Focus", lambda k=r["case_id"]: self.focus_record(v, k), "minimal")
            if r["choice"]:
                btn(heading, "Open decision", lambda row=r: self.open_decision(row), "minimal")
            btn(
                heading,
                "Details",
                lambda row=r: self.guard(lambda: self.history_detail(v["scope"], v["name"], row)),
                "minimal",
            )
            txt(p, r["title"], "sub")
            if len(group.entries) > 1:
                txt(p, "Your call   ·   " + r["choice"], "ice")
                n = sum(bool(row["outcome"]) for row in group.entries)
                txt(p, f"{len(group.advice)} distinct guidance notes   ·   {n} recorded outcomes", "meta")
                continue
            txt(p, "Francis   ·   " + r["recommendation"])
            if r["choice"]:
                txt(
                    p,
                    "Your call   ·   " + r["choice"] + ("   /   " + r["choice_reason"] if r["choice_reason"] else ""),
                    "ice",
                )
            if r["principle"]:
                txt(p, "Guidance   ·   " + r["principle"], "good")
            if r["outcome"]:
                txt(p, "Outcome   ·   " + r["outcome"])
            line = box(p)
            if r["choice"]:
                btn(line, "Update guidance", lambda item=r: self.revise(item, "principle"))
                btn(
                    line,
                    "Update outcome" if r["outcome"] else "Add outcome",
                    lambda item=r: self.revise(item, "outcome"),
                )
            elif not r["superseded"] and belongs(v, r):
                btn(line, "Review source", lambda k=r["case_id"]: self.focus_record(v, k))
            btn(line, "Forget", lambda item=r: self.forget(item), "danger")
        if len(groups) > self.history_count:
            btn(box(self.body), "Show more decisions", self.more_history)

    history_count = 10

    def more_history(self):
        self.history_count += 10
        self.visit("shadow")

    def begin(self, key, tip):
        def save():
            now = self.model.review(self.view, key)
            if now["binding"] != tip["binding"]:
                raise ValueError(CHANGED)
            self.model.begin(self.view, key, expected=tip)
            self.reload()

        self.guard(save)

    def council(self):
        v = self.view
        c = v["items"].get(self.selected)
        if not c:
            self.empty()
            return
        result = self.model.review(v, self.selected)
        hero = reading.Columns(self.card(hero=True), inset=21)
        task_title = txt(hero.left, c["title"], "lead")
        p = hero.right
        txt(p, "The 30-day review starts from recorded work. Preview changes stay separate.", "meta")
        from francis_hive_card import Handoff

        if c.get("coverage_state") == "current":
            txt(p, "Coverage uses your note on this DGX.", "ice")
        if result["principles"]:
            self.show_guidance(p)
        deadlines = self.linked_dates(self.view, p)
        self.deadline_link(p, self.view, self.selected, deadlines.get(self.selected))
        self.handoff = Handoff(self, self.card())
        checks = reading.Columns(self.body, gap=12)
        txt(checks.left, "Seven local checks", "sub")
        roles = []
        for role in result["roles"]:
            band = box(checks.right, gap=12)
            txt(band, role["role"], "ice", limit=18).set_size_request(166, -1)
            col = box(band, True, 4, True)
            txt(col, role["finding"], "", limit=53)
            txt(col, role["evidence"], "meta", limit=58)
            roles.append(band)
        compare = box(checks.right)
        btn(compare, "Compare my decision", lambda: self.visit("shadow"))

        def fit(space):
            hero.fit(space)
            task_title.set_max_width_chars(13 if space else 72)
            checks.fit(space)
            reading.stack_lines(p, bool(space))
            reading.place(checks.left if space else checks.right, compare)
            for row in roles:
                reading.vertical(row, bool(space))
                row.set_spacing(4 if space else 12)

        reading.layout(self, fit)

    checked = 0
    host_current = False

    def spark(self):
        self.checked = time.time()
        self.host_current = True
        info = council.health()
        s = self.read() or {}
        age = s.get("activity_last_refresh_mono")
        hive = s.get("hive") or {}
        ready = (
            hive.get("state") == "current"
            and s.get("snapshot_error") is False
            and isinstance(age, (float, int))
            and 0 <= time.monotonic() - age < 6
        )
        p = self.card(hero=True)
        txt(p, "LOCAL HOME    /    DGX SPARK", "kicker")
        txt(p, "Francis on this computer", "lead")
        txt(p, info["summary"], "")
        txt(p, info["budget"].replace("no background workers", "on this computer"), "ice")
        strip = box(p)
        self.reading = txt(strip, "Checked " + stamp(time.time()), "meta", True)

        def check():
            from francis_restore import open_page

            self.guard(lambda: open_page("--health"))

        btn(strip, "Check Francis", check)
        txt(
            p,
            "Review team can check one handoff locally. Only one worker runs at a time, with a 96 MiB limit and a four-second deadline for the review.",
            "meta",
        )
        try:
            self.voice_card()
        except ImportError:
            txt(self.card(), "Voice preview is unavailable.", "meta")
        p = self.card()
        txt(p, "Francis Hive", "sub")
        if ready:
            for name, k in [
                ("Conversations", "turn_leases"),
                ("Active specialists", "running_subagents"),
                ("Handoffs in flight", "handoffs_in_flight"),
                ("Running assignments", "running_assignments"),
            ]:
                r = box(p)
                txt(r, name, "body", True)
                val = hive.get(k)
                txt(r, str(val) if type(val) is int and val >= 0 else "Unknown", "ice")
        else:
            txt(p, "No fresh Hive reading. Open the map and refresh to check again.", "meta")
        txt(
            p,
            "Hive counts describe Francis across this desktop. Each workspace keeps its own plans and guidance.",
            "meta",
        )
        p = self.card()
        txt(p, "Attention and privacy", "sub")
        if self.center and not self.center.engine.error:
            prefs = self.center.engine.prefs

            def setting(on):
                return "On" if on else "Off"

            txt(
                p,
                f"App category   {setting(prefs.context)}     ·     Questions   {setting(prefs.questions)}     ·     Voice   {setting(prefs.voice)}",
            )
            txt(
                p,
                f"Quiet hours   {prefs.quiet_start:02}:00 – {prefs.quiet_end:02}:00     ·     At most {prefs.daily_limit} questions per day",
                "meta",
            )
        txt(
            p,
            "Reply chooses a local model on this DGX. Type /model in Reply to check or change it. Review team uses Nemotron Bolt for five labels without sharing your notes. No cloud fallback.",
            "body",
        )
        if self.controls:
            btn(box(p), "Open Francis settings", self.controls)
        from francis_baseline_view import manage as manage_comparison

        self.decision_storage()
        has_comparison = manage_comparison(self)
        from francis_scenario_view import panel

        has_scenario = panel(self, manage=True)
        from francis_moment_view import access
        from francis_moments import token_now
        from francis_room import token_now as chat_token

        moment_line = box(self.body)
        txt(moment_line, "Remembered moments    /    This workspace", "meta", True)
        access(self, moment_line)
        if self.view and self.scope.startswith("org-"):
            p = self.card()
            txt(p, "Local business workspace", "sub")
            count = len(self.view["cases"])
            decisions = len(self.model.memory.history(self.scope))
            txt(
                p,
                f"{self.view['name']}    ·    {count} commitments    ·    {decisions} decision records",
                "body",
                limit=62,
            )
            if count or decisions:
                txt(
                    p,
                    "To remove this workspace, first remove its commitments in Focus and forget its decisions in Shadow Mode.",
                    "meta",
                )
            elif self.guard(lambda: token_now(self.model, self.scope, self.view["name"]) is None) is not True:
                txt(p, "Review saved moments before removing this workspace.", "meta")
            elif self.guard(lambda: chat_token(self.model, self.scope, self.view["name"]) is None) is not True:
                txt(p, "Forget saved exchanges before removing this workspace.", "meta")
                btn(box(p), "Open workspace chat", self.open_room)
            elif has_scenario:
                txt(p, "Forget the saved scenario before removing this workspace.", "meta")
            elif has_comparison:
                txt(p, "Forget the saved forecast before removing this workspace.", "meta")
            else:
                btn(box(p), "Remove empty workspace", self.retire_scope, "danger")
        from francis_coverage_view import manage

        manage(self)
        self.footer.set_text(
            "System snapshot   ·   Refresh for a new reading. Model hosting is separate from local storage."
        )

    def form(self, title, submit, fill, save=None, *, danger=False, desktop=False, return_entry=False, then=None):
        self.stop_summary()
        if self.dialog:
            self.dialog.present()
            return
        opening = self.view
        if not desktop and opening is None:
            return
        form = self.dialog = Gtk.Window(title=title, transient_for=self.window, modal=True)
        form.set_destroy_with_parent(True)
        form.set_name("fr-form")
        form.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        form.set_default_size(495, -1)
        form.set_resizable(False)
        header = Gtk.HeaderBar(title=title, show_close_button=True)
        form.set_titlebar(header)
        p = box(v=True, gap=11)
        p.set_border_width(22)
        form.add(p)
        widgets = {}

        def field(key, label, text="", hint="", options=None):
            txt(p, label, "body", limit=50)
            if options is None:
                e = pack(p, Gtk.Entry())
                e.set_max_length(
                    100
                    if key == "title"
                    else 30
                    if key == "company"
                    else 4096
                    if key == "outcome"
                    else 2048
                    if key == "principle"
                    else 512
                )
                e.set_placeholder_text(hint)
                e.set_text(text)
            else:
                e = combo(p, options, text, 42)
            e.get_accessible().set_name(label)
            widgets[key] = e
            return e

        fill(p, field)
        error = txt(p, "", "warn", limit=52)
        line = box(p)

        def close():
            form.destroy()

        def accept():
            values = {
                k: e.get_active_id() if isinstance(e, Gtk.ComboBoxText) else e.get_text().strip()
                for k, e in widgets.items()
            }
            try:
                if not desktop:
                    if self.view is not opening or opening["scope"] != self.scope:
                        raise ValueError(CHANGED)
                    # A store may become unreadable while the dialog is open.
                    # Preserve the draft. The action still checks its own revision.
                    try:
                        self.model.snapshot(self.scope)
                        prior = tuple((r["id"], r["version"]) for r in self.model.memory.history(self.scope))
                    except (ValueError, OSError, KeyError, RuntimeError):
                        self.unavailable()
                        raise ValueError("Workspace unavailable. Cancel and refresh before saving.") from None
                result = save(values)
            except (ValueError, KeyError, OSError) as exc:
                error.set_text(str(exc) if isinstance(exc, ValueError) else CHANGED)
                return
            close()
            if then is not None:
                then()
                return
            # Corrections can merge or split history groups. Keep the exact
            # updated entry in view, never the row now at the old position.
            if return_entry:
                self._requested_memory = result
            try:
                self.reload()
            finally:
                if return_entry:
                    self._requested_memory = None
            if not desktop and getattr(self.center, "workspace_saved", None):
                self.center.workspace_saved(self, opening, prior)

        box(line, grow=True)
        btn(line, "Cancel" if save else "Close", close)
        if save:
            btn(line, submit, accept, "danger" if danger else "strong")
        form.connect("destroy", lambda *_: setattr(self, "dialog", None))
        form.connect("key-press-event", lambda w, e: (close() or True) if e.keyval == Gdk.KEY_Escape else False)
        if self.center:
            from francis_placement import position_once

            position_once(form, self.center)
        form.show_all()
        form.present()

    def retire_scope(self):
        if self.view is None:
            return
        view = self.view

        def fill(p, field):
            txt(p, view["name"], "sub", limit=42)
            txt(
                p,
                "Remove this empty business from this DGX? Your other workspaces and Hermes records stay intact.",
                "body",
                limit=48,
            )

        def remove(_):
            if view is not self.view or view["scope"] != self.scope:
                raise ValueError(CHANGED)
            self.model.retire(view)
            self.comparing = False
            self.scope = "personal"
            self.selected = None
            self.clear_assumptions()
            self.all_tasks = False
            self.history_count = 10
            self.tab = "focus"

        self.form("Remove this workspace?", "Remove workspace", fill, remove, danger=True)

    def new_scope(self):
        if self.view is None:
            return
        from francis_scenario_view import confirm_leave

        confirm_leave(self, "Continue", lambda _: self.create_scope())

    def create_scope(self):
        def fill(p, field):
            field("company", "Business name", hint="Name this private workspace")
            txt(p, "This adds a local plan only. It does not connect a company account.", "meta", limit=49)

        def save(d):
            self.scope = self.model.create(d["company"])
            self.days, self.away = 30, True
            self.comparing = False
            self.tab = "focus"
            self.selected = None
            self.clear_assumptions()
            self.all_tasks = False

        self.form("New business", "Create workspace", fill, save)

    def edit(self, c=None):
        if self.view is None:
            return
        v = self.view
        old = c or {}

        def fill(p, field):
            field("title", "Commitment", old.get("title", ""), "What needs to happen?")
            field("status", "Current state", old.get("raw_status", old.get("status", "queued")), options=STATES)
            field("owner", "Coverage", old.get("owner", ""), options=OWNERS)
            field("due", "Due date", old.get("due", ""), "YYYY-MM-DD or leave blank")
            options = {"": "Independent"}
            options.update({q["id"]: q["title"] + "  ·  " + q["id"][:10] for q in v["cases"] if q != c})
            prev = (old.get("depends") or [""])[0]
            if old.get("unverified_parent"):
                prev = "?"
                options[prev] = "Choose a prerequisite again"
            if prev not in options:
                options[prev] = "Missing source · choose another"
            field("parent", "Depends on", prev, options=options)
            txt(p, "Saved in this workspace on the DGX. This leaves the Hermes board unchanged.", "meta", limit=48)

        def save(d):
            if d["parent"] == "?":
                raise ValueError("Choose a current prerequisite or select Independent.")
            self.selected = self.model.save(v, key=old.get("id"), **d)
            self.clear_assumptions()
            self.all_tasks = d["status"] == "done"

        self.form("Edit commitment" if c else "New commitment", "Save plan", fill, save)

    def evidence(self):
        v = self.view
        c = v["items"][self.selected]

        def fill(p, field):
            txt(p, c["title"], "body", limit=45)
            txt(p, v["name"] + "    /    " + c["id"], "ice", limit=46)
            if not c["local"]:
                from francis_evidence import trace

                facts = trace(self.model.home, c)
                if c.get("source_key"):
                    from francis_source_view import details

                    p = details(self, v, c, p, facts)
            txt(p, c["reason"], "body", limit=47)
            txt(p, OWNERS[c["owner"]] + "   ·   " + date_label(c["due"]), "meta", limit=43)
            txt(p, "Reading   ·   " + stamp(v["read_at"]) + "   ·   " + c["revision"][:10], "meta", limit=48)
            txt(p, "Prerequisites   ·   " + str(len(c["depends"])), "body")
            for dep in c["depends"][:5]:
                txt(p, v["items"].get(dep, {}).get("title", "Missing record") + "   ·   " + dep[:12], "meta", limit=46)
            if len(c["depends"]) > 5:
                txt(p, "First five prerequisites shown.", "meta")
            if c.get("coverage_state") == "current":
                txt(p, "Your local coverage note    ·    " + stamp(v["coverage"][c["id"]]["recorded"]), "ice")
            if not c["local"]:
                for event in facts["rows"][-6:]:
                    text = stamp(event["stamp"]) + "    " + event["label"]
                    if event["kind"] == "run_end":
                        text += "   ·   " + event["detail"]
                    txt(p, text, "meta", limit=55)
                txt(
                    p,
                    facts["note"].replace("Due date and coverage unknown.", "Hermes supplies no deadline or coverage."),
                    "meta",
                    limit=54,
                )
            if c["local"]:
                txt(p, "Removing this commitment leaves any saved decision history in Shadow Mode.", "warn", limit=48)

        self.form(
            "Evidence",
            "Remove local item",
            fill,
            (lambda _: self.model.remove(v, c["id"])) if c["local"] else None,
            danger=True,
        )

    def _current_decision(self, r, verify=None):
        # A second Home may have already removed or corrected the record.
        # Verify before opening a form as well as at commit. Never reopen
        # text from stale controls, even in the plan-recovery workflow.
        try:
            if (
                r["scope"] != self.scope
                or self.scope not in self.model.scopes()
                or r not in self.model.memory.history(self.scope)
            ):
                raise ValueError(CHANGED)
            if verify:
                verify()
        except (OSError, KeyError, RuntimeError, ValueError):
            if not self.dialog and not self.closed:
                self.reload()
                self.footer.set_text("This decision changed. Review the latest reading before continuing.")
            return False
        return True

    def record(self, r):
        if not self._current_decision(r):
            return

        def fill(p, field):
            txt(p, r["title"] + "   ·   " + stamp(r["created_at"]), "meta", limit=46)
            txt(p, r["recommendation"], "body", limit=47)
            field(
                "comparison",
                "How did your choice compare?",
                "different",
                options={
                    "different": "My own approach",
                    "agree": "I agree",
                    "adjust": "I would adjust it",
                    "defer": "I would wait",
                },
            )
            field("choice", "My decision", hint="What did you decide?")
            field("reason", "My reasoning  ·  optional", hint="Why this choice?")
            field(
                "principle",
                "Save guidance for this workspace  ·  optional",
                hint="Leave blank to keep this a one-time choice",
            )
            txt(p, "A local record only. No authorizations, messages or assignments.", "meta", limit=47)

        def save(data):
            prefix = {"different": "", "agree": "Agreed", "adjust": "Adjusted", "defer": "Deferred"}[
                data.pop("comparison")
            ]
            if not data["choice"]:
                raise ValueError("Add your decision first.")
            if prefix:
                data["choice"] = prefix + " · " + data["choice"]
            self.model.decide(self.view, r, **data)

        self.form("Your decision", "Save decision", fill, save)

    def correct_choice(self, r, verify):
        """A wording correction can never reschedule, approve or teach a task."""
        if self.tab != "memory" or not r["choice"] or not self._current_decision(r, verify):
            return
        from francis_shadow import _BOUNDS

        original = self.view
        inputs = {}

        def fill(p, _):
            self.dialog.set_default_size(526, -1)
            caption = txt(p, original["name"] + "    /    " + stamp(r["decided_at"]), "kicker", limit=49)
            caption.set_lines(2)
            caption.set_ellipsize(Pango.EllipsizeMode.END)
            title = txt(p, r["title"], "sub", limit=45)
            title.set_lines(2)
            title.set_ellipsize(Pango.EllipsizeMode.END)
            title.set_tooltip_text(r["title"])
            for key, label in (("choice", "My decision"), ("choice_reason", "My reasoning  ·  optional")):
                band = box(p, gap=6)
                txt(band, label, "body", True)
                count = txt(band, "", "meta")
                panel = style(pack(p, Gtk.ScrolledWindow()), "correction")
                panel.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
                panel.set_min_content_height(78 if key == "choice" else 95)
                editor = style(Gtk.TextView(), "correction")
                editor.get_accessible().set_name(label)
                editor.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
                editor.set_accepts_tab(False)
                editor.set_left_margin(11)
                editor.set_right_margin(11)
                editor.set_top_margin(9)
                editor.set_bottom_margin(9)
                panel.add(editor)

                def focus(w, _, panel=panel):
                    ctx = panel.get_style_context()
                    (ctx.add_class if w.has_focus() else ctx.remove_class)("focused")

                editor.connect("notify::has-focus", focus)

                def changed(buf, count=count, limit=_BOUNDS[key]):
                    size = buf.get_char_count()
                    count.set_text(f"{size:,} / {limit:,}")
                    ctx = count.get_style_context()
                    (ctx.add_class if size > limit else ctx.remove_class)("warn")

                buf = editor.get_buffer()
                buf.set_text(r[key])
                buf.place_cursor(buf.get_start_iter())
                buf.connect("changed", changed)
                changed(buf)
                inputs[key] = buf
            rule(p)
            txt(
                p,
                "Replaces the wording of this entry only. The original advice, decision date and outcome stay the same.",
                "meta",
                limit=58,
            )
            txt(
                p,
                "Saved guidance is unchanged. Edit it separately in History."
                if r["principle"]
                else "Only guidance you save separately can inform other work.",
                "ice",
                limit=55,
            )

        def save(_):
            if self.tab != "memory" or self.view is not original or self.closed:
                raise ValueError(CHANGED)
            verify()

            def value(key):
                buf = inputs[key]
                if buf.get_char_count() > _BOUNDS[key]:
                    name = "decision" if key == "choice" else "reason"
                    raise ValueError(f"Shorten the {name} to {_BOUNDS[key]:,} characters before saving.")
                return buf.get_text(*buf.get_bounds(), True)

            choice = value("choice")
            if not choice.strip():
                raise ValueError("Add your decision first.")
            return self.model.correct_decision(original, r, choice, value("choice_reason"))

        self.form("Correct decision", "Save correction", fill, save, return_entry=True)

    def revise(self, r, key, *, verify=None):
        if not self._current_decision(r, verify):
            return
        # Home and Memory can be first opened at different times across an
        # upgrade. Preserve the ordinary list if the older module is loaded.
        updated = None
        if self.tab == "memory":
            import francis_memory_view

            updated = getattr(francis_memory_view, "UpdatedEntry", None)
        fieldname = "Guidance" if key == "principle" else "Outcome"

        def fill(p, field):
            field(key, fieldname, r[key])
            txt(
                p,
                "Clear the field to stop reusing this guidance."
                if key == "principle"
                else "Record what you observed after your decision.",
                "meta",
                limit=45,
            )

        edit = self.model.memory.correct if key == "principle" else self.model.memory.outcome

        def save(d):
            if verify:
                verify()
            if r["scope"] != self.scope:
                raise ValueError(CHANGED)
            changed = edit(self.scope, r["id"], d[key], expected_version=r["version"])
            if updated and changed != r:
                return updated(changed)

        self.form(fieldname, "Save", fill, save, return_entry=updated is not None)

    def history_detail(self, scope, name, requested=None):
        # The decision file and workspace index can remain usable without a plan.
        # Never substitute a different workspace or a newer decision upon action.
        def read():
            if self.scope != scope or self.model.scopes().get(scope) != name:
                raise ValueError(CHANGED)
            return self.model.memory.history(scope)

        rows = read()
        if not rows or (requested is not None and requested not in rows):
            raise ValueError(CHANGED)
        start = rows.index(requested) if requested is not None else 0

        def verify():
            if read() != rows:
                raise ValueError("Decision history changed. Refresh before continuing.")
            return True

        def when(epoch):
            try:
                return datetime.fromtimestamp(epoch).strftime("%b %-d, %Y at %-I:%M %p")
            except (ValueError, OverflowError, OSError):
                return "Date unavailable"

        def fill(p, field):
            modal = self.dialog
            txt(p, "Saved in " + name, "ice", limit=47)
            panel = box(p, True, 9)

            def page(pos):
                r = rows[pos]

                def change(target):
                    if not self.guard(verify):
                        modal.destroy()
                        return
                    if target is None:
                        modal.destroy()
                        self.forget(r, verify=verify, recovery=True)
                    else:
                        page(target)

                for old in panel.get_children():
                    old.destroy()
                nav = box(panel, gap=7)
                txt(nav, f"{pos + 1} of {len(rows)}", "meta", True)
                if len(rows) > 1:
                    btn(nav, "Previous", lambda: change(pos - 1)).set_sensitive(pos > 0)
                    btn(nav, "Next", lambda: change(pos + 1)).set_sensitive(pos < len(rows) - 1)
                scroll = pack(panel, Gtk.ScrolledWindow(), True)
                scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
                scroll.set_min_content_height(278)
                body = box(v=True, gap=8)
                body.set_margin_end(14)
                scroll.add(body)
                txt(body, r["title"], "sub", limit=40)
                txt(body, "Suggested " + when(r["created_at"]), "meta", limit=44)
                txt(body, r["recommendation"], "body", limit=44)
                txt(body, r["reason"], "meta", limit=44)
                rule(body)
                if r["choice"]:
                    txt(body, "Decided " + when(r["decided_at"]), "meta", limit=44)
                    txt(body, r["choice"], "ice", limit=44)
                    if r["choice_reason"]:
                        txt(body, r["choice_reason"], "body", limit=44)
                    txt(
                        body,
                        "Guidance   ·   " + (r["principle"] or "None saved"),
                        "good" if r["principle"] else "meta",
                        limit=44,
                    )
                    txt(body, "Outcome   ·   " + (r["outcome"] or "None recorded"), "body", limit=44)
                else:
                    txt(body, "Superseded proposal" if r["superseded"] else "No decision recorded.", "meta", limit=44)
                txt(body, "Last updated " + when(r["updated_at"]), "meta", limit=44)
                actions = box(panel)
                txt(actions, "Past record only. Forgetting leaves the source intact.", "meta", True, 32)
                btn(actions, "Forget", lambda: change(None), "danger")
                panel.show_all()

            page(start)

        self.form("Decision details", None, fill, desktop=True)

    def decision_storage(self):
        scope = self.scope
        try:
            name = self.model.scopes()[scope]
            count = len(self.model.memory.history(scope))
        except (KeyError, ValueError, OSError, RuntimeError):
            txt(self.body, "I couldn’t verify this decision history. No changes were made.", "warn")
            return
        if not count:
            return
        p = self.card()
        txt(p, "Decision history    /    " + name, "sub")
        line = box(p)
        txt(line, str(count) + (" saved record" if count == 1 else " saved records"), "body", True)
        btn(line, "Inspect decisions", lambda: self.guard(lambda: self.history_detail(scope, name)))
        if not self.view:
            txt(p, "Only the saved history is available. You can review and forget individual records.", "meta")

    def forget(self, r, *, verify=None, recovery=False, single_entry=False):
        if not self._current_decision(r, verify):
            return

        def fill(p, field):
            txt(p, r["title"], "body", limit=47)
            message = (
                "Remove this dated entry, its guidance and outcome? Other entries stay intact."
                if single_entry
                else "Remove this recommendation, choice, guidance and outcome from this workspace? The source stays intact."
            )
            txt(p, message, "warn", limit=45)

        def remove(_):
            if verify:
                verify()
            if r["scope"] != self.scope:
                raise ValueError(CHANGED)
            self.model.memory.forget(self.scope, r["id"], expected_version=r["version"])

        self.form(
            "Forget this entry?" if single_entry else "Forget this decision?",
            "Forget entry" if single_entry else "Forget decision",
            fill,
            remove,
            danger=True,
            desktop=recovery,
        )
