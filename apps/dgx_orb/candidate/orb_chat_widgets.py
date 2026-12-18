"""Local GTK visuals for the Francis bubble. No runtime or model dependencies."""

import math

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango  # noqa: E402

CSS = b"""
window.orb-message, window.orb-reply-toggle { background: transparent; }
.orb-card, .orb-toggle {
  font-family: "Ubuntu Sans", "DejaVu Sans", sans-serif;
  text-shadow: none;
}
.orb-card {
  font-size: 14px; color: #eff2f5;
  background: transparent; padding: 15px 17px 12px;
}
.orb-title { font-size: 18px; font-weight: 600; color: #f7f8fa; }
.orb-kicker { font-size: 12px; color: #afb9c6; }
.orb-divider { background: rgba(255,255,255,.10); min-height: 1px; }
.orb-history, .orb-history text, .orb-draft, .orb-draft text {
  background: transparent; font-size: 14px; color: #eff2f5; caret-color: #dbe7ef;
}
.orb-history text selection, .orb-draft text selection, .orb-search selection {
  background: #475d6c; color: white;
}
.orb-card scrollbar, .orb-card scrollbar trough { background: transparent; }
.orb-card scrolledwindow undershoot { background: transparent; box-shadow: none; }
.orb-card scrollbar slider { background: #4c525a; border: 0; min-width: 4px; }
.orb-card scrollbar slider:hover { background: #818991; }
.orb-composer, .orb-search {
  background: #22272e;
  border: 1px solid rgba(255,255,255,.10);
  box-shadow: none;
  border-radius: 14px; padding: 8px 11px 8px 14px; color: #eff2f5; caret-color: #dbe7ef;
}
.orb-search { min-height: 32px; padding: 0 12px; border-radius: 9px; }
.orb-composer.editing, .orb-search:focus { border-color: rgba(181,214,230,.58); }
.orb-muted, .orb-search placeholder { color: #afb9c6; }
.orb-empty { font-size: 19px; font-weight: 500; color: #eff2f5; }
.orb-card button.orb-starter {
  color: #e4e9ed; background: rgba(255,255,255,.05); border-radius: 10px;
  font-size: 14px; padding: 4px 13px;
}
.orb-card button.orb-starter:hover, .orb-card button.orb-starter:focus { background: #303a43; }
.orb-topic { font-size: 19px; font-weight: 600; color: #eff2f5; }
.orb-source { font-size: 13px; color: #afb9c6; }
.orb-mode { font-size: 13px; font-weight: 500; color: #b5d6e6; }
.orb-status { font-size: 12px; color: #afb9c6; }
.orb-status.pending, .orb-status.question { color: #b5d6e6; }
.orb-status.sent { color: #afcabe; }
.orb-error { color: #efb8ad; }
.orb-counter { font-size: 11px; color: #a5aeb9; }
.orb-card button, .orb-toggle {
  background: transparent; box-shadow: none; border: 1px solid transparent;
  text-shadow: none; color: #bcc6d0; border-radius: 8px;
  padding: 0; min-height: 28px; min-width: 28px;
}
.orb-card button:hover, .orb-card button:focus {
  outline: none; color: white; background: rgba(255,255,255,.09);
}
.orb-card button:active, .orb-card button:checked {
  background: rgba(181,214,230,.16); color: #d2e7f1;
}
.orb-card button:focus, .orb-card button:checked:focus { border-color: #9cb6c3; }
.orb-card button.orb-send {
  color: #101318; background: #d5e6ee;
  border-radius: 19px; min-width: 35px; min-height: 35px;
}
.orb-card button.orb-send:hover, .orb-card button.orb-send:focus {
  color: #101318; background: #f3f7fa;
}
.orb-card button.orb-send:active { background: #b5d6e6; }
.orb-card button:disabled { color: #87909b; }
.orb-card button.orb-send:disabled {
  background: rgba(255,255,255,.08); border-color: transparent; color: #a0aab5;
}
.orb-card button.orb-latest {
  padding: 0 7px; min-height: 20px; font-size: 12px;
  color: #b5d6e6; background: #22272e;
}
.orb-card .orb-answers button { padding: 0 8px; font-size: 13px; background: #22272e; }
.orb-card .orb-answers button:hover { background: #343d46; }
.orb-toggle {
  background: rgba(21,25,31,.94); border: 1px solid rgba(255,255,255,.19);
  color: #eff2f5; border-radius: 15px; padding: 0 11px 0 9px;
  font-size: 13px; font-weight: 500; min-height: 28px;
}
.orb-toggle.unread { background: #34424d; color: #eff2f5; border-color: #8297a3; }
.orb-toggle:hover { background: #323941; color: white; border-color: #b5d6e6; }
"""


def _rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    for i, (cx, cy) in enumerate(((x + w - r, y + r), (x + w - r, y + h - r), (x + r, y + h - r), (x + r, y + r))):
        cr.arc(cx, cy, r, (i - 1) * math.pi / 2, i * math.pi / 2)
    cr.close_path()


def glass(widget, cr):
    """A translucent graphite pane. The single hairline keeps it legible on dark windows."""
    w, h = widget.get_allocated_width(), widget.get_allocated_height()
    cr.save()
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0, 0, 0, 0)
    cr.paint()
    _rounded(cr, 0.5, 0.5, w - 1, h - 1, 19)
    pane = cairo.LinearGradient(0, 0, 0, h)
    pane.add_color_stop_rgba(0, 21 / 255, 25 / 255, 31 / 255, 0.96)
    pane.add_color_stop_rgba(1, 16 / 255, 19 / 255, 24 / 255, 0.92)
    cr.set_source(pane)
    cr.fill_preserve()
    cr.set_operator(cairo.OPERATOR_OVER)
    cr.set_source_rgba(1, 1, 1, 0.16)
    cr.set_line_width(1)
    cr.stroke()
    cr.restore()
    return False


class Transcript(Gtk.TextView):
    """Paint behind the actual text layout so wrapping, search and selection stay native."""

    def __init__(self, messages):
        super().__init__()
        self._rows = messages

    def do_draw_layer(self, layer, cr):
        if layer != Gtk.TextViewLayer.BELOW_TEXT:
            return
        buf = self.get_buffer()
        bounds = self.get_visible_rect()
        offset = 0
        for author, text in self._rows:
            start = buf.get_iter_at_offset(offset)
            offset += len(author) + 1 + len(text)
            end = buf.get_iter_at_offset(offset - 1)
            offset += 2
            y = self.get_line_yrange(start)[0]
            if y >= bounds.y + bounds.height:
                break
            last, height = self.get_line_yrange(end)
            bottom = last + height + 5
            if bottom < bounds.y:
                continue
            # Keep Francis on the page. Only the owner's replies need an inset.
            if author != "You" or bounds.width < 70:
                continue
            cr.save()
            _rounded(cr, 39, y, bounds.width - 44, bottom - y, 13)
            cr.set_source_rgba(0.71, 0.84, 0.90, 0.115)
            cr.fill()
            cr.restore()


class Draft(Gtk.TextView):
    """Multiline composer. Preserve the old entry's draft accessors and cap."""

    LIMIT = 2000

    def __init__(self):
        super().__init__()
        self.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.set_accepts_tab(False)
        self.set_pixels_inside_wrap(2)
        self.get_buffer().connect("insert-text", self._limit)
        self.get_style_context().add_class("orb-draft")
        self.get_accessible().set_name("Reply to Francis")

    def _limit(self, buf, it, value, _byte_count):
        free = self.LIMIT - buf.get_char_count()
        if len(value) > free:
            buf.stop_emission_by_name("insert-text")
            if free > 0:
                buf.insert(it, value[:free])

    def get_text(self):
        buf = self.get_buffer()
        return buf.get_text(*buf.get_bounds(), True)

    def set_text(self, text):
        self.get_buffer().set_text(text[: self.LIMIT])


def mark(size=34):
    """A small static glass knot. Its appearance does not imply tool activity."""
    widget = Gtk.DrawingArea()
    widget.set_size_request(size, size)

    def draw(area, cr):
        cr.translate(area.get_allocated_width() / 2, area.get_allocated_height() / 2)
        cr.scale(size / 36, size / 36)
        base = cairo.RadialGradient(-1, -1, 0, 0, 0, 17.5)
        for t, rgb, alpha in [
            (0, (0.86, 0.96, 1), 1),
            (0.14, (0.31, 0.59, 1), 0.96),
            (0.43, (0.12, 0.23, 0.56), 0.8),
            (0.7, (0.07, 0.19, 0.42), 0.51),
            (1, (0.21, 0.45, 0.89), 0),
        ]:
            base.add_color_stop_rgba(t, *rgb, alpha)
        cr.set_source(base)
        cr.paint()
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for angle, depth in ((-0.68, 0.88), (1.25, 0.84), (3.25, 0.92)):
            cr.save()
            cr.rotate(angle)
            cr.scale(1, depth)
            strand = cairo.LinearGradient(-11, -11, 11, 12)
            strand.add_color_stop_rgba(0, 0.72, 0.97, 1, 0.78)
            strand.add_color_stop_rgba(0.48, 0.46, 0.94, 1, 0.72)
            strand.add_color_stop_rgba(1, 0.58, 0.50, 1, 0.15)
            cr.set_source(strand)
            cr.move_to(-14, -2)
            cr.curve_to(-3, -22, 7, -4, 15, -4)
            cr.curve_to(3, 1, -6, -19, -14, -2)
            cr.fill()
            cr.set_line_width(0.68)
            cr.move_to(-12, -7)
            cr.curve_to(-3, -21, 5, 1, 15, -3)
            cr.stroke()
            cr.restore()
        for x, y, rgb in ((-1.8, -1.2, (0.26, 0.94, 1.0)), (1.8, 1.2, (0.63, 0.49, 1.0))):
            glow = cairo.RadialGradient(x, y, 0, x, y, 5.2)
            glow.add_color_stop_rgb(0, 1, 1, 1)
            glow.add_color_stop_rgb(0.16, 0.9, 1, 1)
            glow.add_color_stop_rgba(0.4, *rgb, 0.85)
            glow.add_color_stop_rgba(1, *rgb, 0)
            cr.set_source(glow)
            cr.arc(x, y, 5.2, 0, math.tau)
            cr.fill()
        gleam = cairo.RadialGradient(-7, -10, 0, -7, -10, 7)
        gleam.add_color_stop_rgba(0, 0.95, 1, 1, 0.84)
        gleam.add_color_stop_rgba(1, 0.68, 0.96, 1, 0)
        cr.set_source(gleam)
        cr.paint()
        return False

    widget.connect("draw", draw)
    return widget


class Invitation(Gtk.Box):
    """Local empty state. It never adds text to the conversation history."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        self.set_margin_start(5)
        self.set_margin_end(5)
        self.set_valign(Gtk.Align.CENTER)

        def label(style, text=""):
            widget = Gtk.Label(label=text, xalign=0)
            widget.get_style_context().add_class(style)
            widget.set_max_width_chars(32)
            self.pack_start(widget, False, False, 0)
            return widget

        self.heading = label("orb-empty", "What’s on your mind?")
        self.heading.set_margin_bottom(5)
        self.starters = []
        for phrase in ("Show me the blockers", "Walk me through our progress"):
            control = Gtk.Button(label=phrase)
            control.get_child().set_xalign(0)
            control.set_tooltip_text("Place this in the editor without sending")
            control.get_style_context().add_class("orb-starter")
            self.pack_start(control, False, False, 0)
            self.starters.append(control)
        self.mode = label("orb-mode", "Unsent draft")
        self.topic = label("orb-topic")
        self.topic.set_line_wrap(True)
        self.topic.set_lines(2)
        self.topic.set_ellipsize(Pango.EllipsizeMode.END)
        self.source = label("orb-source")
        self.source.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.set_no_show_all(True)
        self.guided = False
        self.discussion = False
        self.reset()

    def reset(self):
        self.discussion = False
        self.topic.set_text("")
        self.source.set_text("")
        self.source.set_tooltip_text(None)
        for widget in (self.mode, self.topic, self.source):
            widget.hide()
        self.heading.show()
        self.heading.set_xalign(0 if self.guided else 0.5)
        for button in self.starters:
            button.set_visible(self.guided)

    def discuss(self, title, source):
        self.discussion = True
        self.heading.hide()
        for button in self.starters:
            button.hide()
        self.topic.set_text(title)
        self.source.set_text(source)
        self.source.set_tooltip_text(source)
        for widget in (self.mode, self.topic, self.source):
            widget.show()


from francis_reply_stream import PHASE, STEPS  # noqa: E402


class StatusMark(Gtk.DrawingArea):
    """A quiet, static indicator. Only transport status drives the icon."""

    _states = {
        **dict.fromkeys(PHASE.values(), "pending"),
        **dict.fromkeys(STEPS.values(), "working"),
        "Ready": "ready",
        "Sending…": "pending",
        "Waiting for Francis…": "pending",
        "Francis is waiting for your reply.": "question",
        "Sent": "sent",
        "Reply sent to the Orb’s active request.": "sent",
        "Francis replied.": "sent",
        "Francis used Orb tools.": "sent",
    }

    def __init__(self):
        super().__init__()
        self.set_size_request(14, 14)
        self.set_valign(Gtk.Align.CENTER)
        self.state = "neutral"

    def update(self, text, error):
        self.state = "error" if error else self._states.get(text, "neutral")
        self.queue_draw()

    def do_draw(self, cr):
        status = self.state
        if status == "neutral":
            return False
        cr.translate(7, 7)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_width(1.25)
        if status == "working":
            cr.set_source_rgb(0.38, 0.94, 0.77)
            cr.move_to(-5, -2.5)
            cr.line_to(0, 2.5)
            cr.line_to(5, -2.5)
            cr.stroke()
            for x, y in ((-5, -2.5), (0, 2.5), (5, -2.5)):
                cr.arc(x, y, 1.85, 0, math.tau)
                cr.fill()
            return False
        if status == "error":
            cr.set_source_rgb(0.94, 0.72, 0.68)
        elif status in ("sent", "ready"):
            cr.set_source_rgb(0.69, 0.79, 0.75)
        else:
            cr.set_source_rgb(0.71, 0.84, 0.90)
        if status == "sent":
            cr.move_to(-4.5, 0)
            cr.line_to(-1.6, 3)
            cr.line_to(4.5, -3.2)
            cr.set_line_width(1.65)
        elif status == "question":
            cr.move_to(-4.5, 4.7)
            cr.line_to(-4.5, -3.5)
            cr.curve_to(-4.5, -5.6, 5, -5.6, 5, -3.5)
            cr.line_to(5, 1)
            cr.curve_to(5, 2.6, 3.8, 2.6, 2, 2.6)
            cr.line_to(-1.5, 2.6)
            cr.close_path()
        elif status == "ready":
            # Ready is a local composer state, never a network presence light.
            cr.move_to(-4.5, 4.5)
            cr.line_to(-3.8, 1.7)
            cr.line_to(2.7, -4.8)
            cr.line_to(4.8, -2.7)
            cr.line_to(-1.7, 3.8)
            cr.close_path()
        else:
            cr.arc(0, 0, 5.2, 0, math.tau)
            if status == "pending":
                cr.move_to(0, -2.8)
                cr.line_to(0, 0)
                cr.line_to(2, 1.45)
            else:
                cr.move_to(0, -2.3)
                cr.line_to(0, 0.3)
                cr.move_to(0, 2.25)
                cr.line_to(0, 2.35)
        cr.stroke()
        return False


def glyph(name):
    """Compact line icons independent of system theme, emoji and installed fonts."""
    area = Gtk.DrawingArea()
    area.set_size_request(18, 18)

    def draw(widget, cr):
        color = widget.get_style_context().get_color(widget.get_state_flags())
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.translate((widget.get_allocated_width() - 18) / 2, (widget.get_allocated_height() - 18) / 2)
        cr.set_line_width(1.6)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)

        def line(*points):
            cr.move_to(*points[0])
            for point in points[1:]:
                cr.line_to(*point)
            cr.stroke()

        if name == "find":
            cr.arc(7.5, 7.5, 5, 0, math.tau)
            cr.stroke()
            line((11, 11), (15.5, 15.5))
        elif name == "pin":
            line((9, 2), (16, 9))
            line((10, 3), (6, 7), (3, 7), (11, 15), (11, 12), (15, 8))
            line((7, 11), (2.5, 15.5))
        elif name == "hide":
            line((3, 9), (15, 9))
        elif name == "send":
            cr.set_line_width(2)
            line((3.5, 8.5), (9, 3), (14.5, 8.5))
            line((9, 3), (9, 15))
        elif name == "previous":
            line((4, 11), (9, 6), (14, 11))
        elif name == "next":
            line((4, 7), (9, 12), (14, 7))
        elif name == "close":
            line((4, 4), (14, 14))
            line((14, 4), (4, 14))
        elif name == "reply":
            cr.set_line_width(1.45)
            cr.move_to(5, 13.5)
            cr.curve_to(0.5, 12.6, 0.4, 3, 6, 3)
            cr.line_to(12, 3)
            cr.curve_to(18, 3, 17.5, 13.5, 12, 13.5)
            cr.line_to(9, 13.5)
            cr.line_to(5, 16)
            cr.close_path()
            cr.stroke()
            for x in (5.8, 9, 12.2):
                cr.arc(x, 8.25, 0.89, 0, math.tau)
                cr.fill()
        return False

    area.connect("draw", draw)
    return area


def button(icon, name, callback, *, toggle=False):
    result = Gtk.ToggleButton() if toggle else Gtk.Button()
    result.get_accessible().set_name(name)
    result.set_tooltip_text(name)
    result.add(glyph(icon))
    result.connect("toggled" if toggle else "clicked", callback)
    return result
