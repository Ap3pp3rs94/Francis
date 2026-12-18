"""Position Home dialogs and make room for a newly opened Home.

Only paired Francis surfaces are queried. A voluntary compact approach uses
the existing visual glide route. No pointer, app inventory or focus changes.
"""


def _rect(value):
    return (
        type(value) is tuple
        and len(value) == 4
        and all(type(n) is int and abs(n) < 2**30 for n in value)
        and value[2] > 0
        and value[3] > 0
    )


def choose(area, window, occupied, gap=12):
    """Find the shortest clear translation in logical screen coordinates."""
    if (
        not _rect(area)
        or not _rect(window)
        or type(gap) is not int
        or not 0 <= gap < 2**30
        or type(occupied) not in (tuple, list)
        or len(occupied) > 8
        or not all(_rect(rect) for rect in occupied)
    ):
        return None
    left, top, width, height = area
    x, y, w, h = window
    right, bottom = left + width - w, top + height - h
    if right < left or bottom < top:
        return None

    def clear(a, b, padding):
        return all(
            a + w + padding <= u or a >= u + c + padding or b + h + padding <= v or b >= v + d + padding
            for u, v, c, d in occupied
        )

    if left <= x <= right and top <= y <= bottom and clear(x, y, 0):
        return None
    # A nearest valid point is either aligned to the old coordinate or
    # touches an obstacle edge or the work area on each axis.
    xs = {left, right, x}
    ys = {top, bottom, y}
    for u, v, c, d in occupied:
        xs.update((u - w - gap, u + c + gap))
        ys.update((v - h - gap, v + d + gap))
    points = ((a, b) for a in xs for b in ys if left <= a <= right and top <= b <= bottom and clear(a, b, gap))
    return min(points, key=lambda p: ((p[0] - x) ** 2 + (p[1] - y) ** 2, abs(p[1] - y), p), default=None)


def position_once(form, center):
    """Use mapped client bounds once. Reopening or moving the Orb never drags a dialog."""
    if not getattr(center, "overlay", None):
        return

    def bounds(win):
        if not win or win.is_destroyed():
            return None
        ok, x, y = win.get_origin()
        if ok:
            # A foreign GDK window can retain the size of the expanded map
            # after it closes. Query the X server for its current geometry.
            _, _, w, h = win.get_geometry()
            return x, y, w, h

    def place(widget):
        try:
            from gi.repository import Gdk, GdkX11

            win = widget.get_window()
            if not win or not widget.get_mapped() or getattr(center, "closed", True):
                return False
            if not isinstance(win.get_display(), GdkX11.X11Display):
                return False
            orb = bounds(center.overlay)
            if not orb or orb[2:] != (108, 108):
                return False
            visible = [orb]
            for surface in (center.bubble.toggle, center.bubble.window):
                if surface and surface.get_mapped():
                    handle = surface.get_window()
                    if handle and not handle.get_state() & Gdk.WindowState.ICONIFIED:
                        rect = bounds(handle)
                        if rect:
                            visible.append(rect)
            monitor = win.get_display().get_monitor_at_window(win)
            work = monitor.get_workarea()
            extent = win.get_frame_extents()
            area = work.x, work.y, work.width, work.height
            frame = extent.x, extent.y, extent.width, extent.height
            target = choose(area, frame, visible)
            if target:
                widget.move(*target)
        except (ImportError, AttributeError, TypeError, ValueError, OverflowError, RuntimeError):
            # Keep native placement if the session, monitor or overlay changed.
            pass
        return False

    def mapped(widget, event):
        from gi.repository import GLib

        widget.disconnect(handler)
        # Settle the transient's initial WM placement before reading its
        # frame. No repeating source and no repositioning on later maps.
        GLib.idle_add(place, widget)
        return False

    handler = form.connect("map-event", mapped)


def reading_width(usable, current, reply_width):
    """Leave a flank for the widest currently needed Reply. Never enlarge Home."""
    if not all(type(n) is int and n > 0 for n in (usable, current, reply_width)):
        return current
    # Up to 26px of GTK decoration, 62px between centre and monitor
    # boundary, 62px to the near chip edge and 16px of clearance.
    # Round out by 6px. If this would crowd Home, retain the original size.
    margin = 26 + 62 + 62 + reply_width + 16 + 6
    target = usable - 2 * margin
    return target if 1024 <= target < current else current


def home_region(area, frame, orb, reply):
    """Protect both sides of a compact approach. The overlay chooses the nearer side."""
    if not all(_rect(r) for r in (area, frame, orb, reply)):
        return None
    left, top, width, height = area
    x, y, w, h = frame

    def within(r):
        a, b, c, d = r
        return left <= a and top <= b and a + c <= left + width and b + d <= top + height

    def overlaps(r):
        a, b, c, d = r
        return a < x + w and a + c > x and b < y + h and b + d > y

    if (
        left < 0
        or top < 0
        or width < 340
        or height < 320
        or w < 180
        or h < 140
        or orb[2:] != (108, 108)
        or not 1 <= reply[2] <= 240
        or not 1 <= reply[3] <= 108
        or not all(within(r) for r in (frame, orb, reply))
        or not (overlaps(orb) or overlaps(reply))
    ):
        return None
    # The paired chip starts 62 pixels from the centre and can swing to
    # either side. Glide docks 66 pixels beyond the supplied rectangle.
    # Keep 12px + 4px for frame rounding, and never rely on the choice
    # of side or clamping to bail out a layout that cannot fit.
    reach = 62 + reply[2]
    pad = reach + 16 - 66
    if min(x - left, left + width - (x + w)) < pad + 66 + 62:
        return None
    return area + (x - pad, y, w + pad * 2, h)


def _reading(home, center):
    """Only an active, idle Home with its own visible compact Reply may yield space."""
    b = center.bubble
    return (
        not home.closed
        and center.home is home
        and not home.dialog
        and center.active()
        and center.engine.prefs.context is True
        and not center.engine.error
        and not center.engine.pending
        and not center.history_panel
        and not center.sending
        and not center.card_cancel
        and not center.card_review
        and center.clock() >= center.typing_until
        and not center.window.is_active()
        and home.window.is_active()
        and home.window.get_mapped()
        and home.window.is_sensitive()
        and not b.window.get_mapped()
        and b.toggle.get_mapped()
        and b._pending is None
        and not b.entry.get_buffer().get_char_count()
    )


def _bounds(win):
    if not win or win.is_destroyed() or not win.is_viewable():
        return None
    ok, x, y = win.get_origin()
    if not ok:
        return None
    _, _, w, h = win.get_geometry()
    return x, y, w, h


def _reading_region(home, center):
    from gi.repository import GdkX11

    if not _reading(home, center) or center.attention.sent:
        return None
    win = home.window.get_window()
    display = win.get_display()
    if (
        not isinstance(display, GdkX11.X11Display)
        or display.get_name().split(".")[0] != center.binding.display
        or win.get_scale_factor() != 1
    ):
        return None
    overlay = center.overlay
    chip = center.bubble.toggle.get_window()
    # The Center links the verified foreign window and activates live chip
    # following only after resolving the current paired overlay identity.
    if (
        not overlay
        or overlay.is_destroyed()
        or not center.follow_connected
        or center.bubble.glide_window != center.travel_center
        or overlay.get_display() != display
        or not chip
        or chip.get_display() != display
    ):
        return None
    status = center.read() or {}
    g = status.get("glide") or {}
    if (
        not center.story_owner
        or status.get("pid") != center.story_owner
        or status.get("galaxy_open") is not False
        or g.get("version") != 1
        or g.get("available") is not True
        or g.get("visual_only") is not True
        or g.get("moving") is not False
        or g.get("state") != "resting"
        or g.get("settle") != 1
    ):
        return None
    orb = _bounds(overlay)
    if not orb or g.get("center") != [orb[0] + 54, orb[1] + 54]:
        return None
    m = display.get_monitor_at_window(win).get_workarea()
    if m.x < 0 or m.y < 0 or m.x + m.width > status["screen"][0] or m.y + m.height > status["screen"][1]:
        return None
    r = win.get_frame_extents()
    area = home_region((m.x, m.y, m.width, m.height), (r.x, r.y, r.width, r.height), orb, _bounds(chip))
    if area:
        return status, area, overlay.get_xid(), orb


def make_room_once(home, center):
    """One opportunity on first map. Never reposition on navigation, drag, or a timer."""
    from gi.repository import GLib
    import time
    from francis_attention import post
    import francis_context

    errors = (
        ImportError,
        AttributeError,
        TypeError,
        ValueError,
        OverflowError,
        RuntimeError,
        KeyError,
        IndexError,
        OSError,
    )

    def allowed():
        return center.attention.patterns.config()["mode"] in ("free", "purpose")

    # Leave space for the wide Reply state and client-side shadows at
    # first map. Never move or resize an already mapped window. Respect
    # the minimum usable Home width and all user resize choices.
    try:
        if (
            center.engine.prefs.context
            and center.active()
            and not center.engine.error
            and allowed()
            and center.overlay
            and not center.overlay.is_destroyed()
            and not home.window.get_mapped()
        ):
            display = home.window.get_display()
            monitor = display.get_monitor_at_window(center.overlay)
            usable = monitor.get_workarea().width
            if monitor.get_scale_factor() == 1:
                w, h = home.window.get_default_size()
                target = reading_width(usable, w, center.bubble.toggle.get_size()[0])
                if target != w:
                    home.window.set_default_size(target, h)
    except errors:
        pass

    def inspect():
        try:
            original = _reading_region(home, center)
            if not original or not allowed():
                return False
            # The single existing worker does the session and server check.
            # No title, app inventory, pointer sampling, or independent thread.
            started = time.monotonic()
            task = center.worker.submit(francis_context.ready, center.binding)
        except errors:
            return False

        def commit():
            if home.closed or time.monotonic() - started > 1.5:
                task.cancel()
                return False
            if not task.done():
                return True
            try:
                if task.cancelled() or task.result() is not True:
                    return False
                current = _reading_region(home, center)
                if (
                    not current
                    or current[1:] != original[1:]
                    or not allowed()
                    or current[0]["pid"] != original[0]["pid"]
                ):
                    return False
                if post(current[0], current[1], free=False):
                    # The existing overlay preserves manual/tool holds and
                    # rejects commands while the map or STOP is active. A
                    # successful datagram does not prove actual movement.
                    watch(current[0]["pid"], current[2])
            except errors:
                pass
            return False

        GLib.timeout_add(45, commit)
        return False

    def watch(owner, xid):
        began = time.monotonic()

        def check():
            try:
                elapsed = time.monotonic() - began
                if elapsed >= 7.0 or center.closed:
                    return False
                if (
                    not center.overlay
                    or center.overlay.is_destroyed()
                    or center.story_owner != owner
                    or center.overlay.get_xid() != xid
                ):
                    return False
                status = center.read() or {}
                if status.get("pid") != owner or center.attention.sent:
                    return False
                state = (status.get("glide") or {}).get("state")
                # Allow the regular status publication to catch up once.
                # Never renew or interrupt a subsequent tool command.
                if state == "approach" or (state == "resting" and elapsed < 0.75):
                    if _reading(home, center) and allowed():
                        return True
                    post(status, None)
            except errors:
                pass
            return False

        GLib.timeout_add(180, check)

    def mapped(win, event):
        win.disconnect(handler)
        GLib.timeout_add(370, inspect)
        return False

    handler = home.window.connect("map-event", mapped)


def reading_columns(area, obstacles, gap=12):
    """Safe side widths for an inline reading, in the viewport's coordinates.

    Reserve the full vertical band for scrolling. A narrow entry summary and
    wider history can be split around the paired windows, or stacked together
    on one side. Return None when the normal full-width layout should be used.
    """
    if (
        not _rect(area)
        or type(gap) is not int
        or not 0 <= gap < 100
        or type(obstacles) not in (tuple, list)
        or not 1 <= len(obstacles) <= 3
        or not all(_rect(r) for r in obstacles)
    ):
        return None
    x, y, w, h = area
    touching = [(a, a + c) for a, b, c, d in obstacles if a < x + w and a + c > x and b < y + h and b + d > y]
    if not touching:
        return None
    left = max(0, min(a for a, _ in touching) - gap - x)
    right = max(0, x + w - max(b for _, b in touching) - gap)
    if left >= 224 and right >= 312:
        return left, right
    if left >= 360 or right >= 360:
        return (left, 0) if left >= right else (0, right)
    return None


def _paired_body(home):
    """Measure only paired Francis windows, once at the requested page change."""
    from gi.repository import Gdk, GdkX11

    c = home.center
    try:
        if (
            not c
            or c.closed
            or c.home is not home
            or not c.overlay
            or not c.follow_connected
            or home.closed
            or not home.window.get_mapped()
            or not home.body.get_mapped()
        ):
            return None
        win = home.window.get_window()
        display = win.get_display()
        if (
            not isinstance(display, GdkX11.X11Display)
            or display.get_name().split(".")[0] != c.binding.display
            or c.overlay.get_display() != display
        ):
            return None
        orb = _bounds(c.overlay)
        scale = win.get_scale_factor()
        # GDK already reports logical coordinates. Never mix scales or try
        # to infer a monitor scale from pixel dimensions.
        if (
            not orb
            or orb[2:] != (108, 108)
            or type(scale) is not int
            or scale < 1
            or c.overlay.get_scale_factor() != scale
        ):
            return None
        obstacles = [orb]
        for widget in (c.bubble.toggle, c.bubble.window):
            if not widget.get_mapped():
                continue
            native = widget.get_window()
            if not native or native.get_display() != display or native.get_scale_factor() != scale:
                return None
            if native.get_state() & Gdk.WindowState.ICONIFIED:
                continue
            rect = _bounds(native)
            if rect:
                obstacles.append(rect)
        ok, x, y = win.get_origin()
        if not ok:
            return None
        a, _ = home.body.translate_coordinates(home.window, 0, 0)
        _, b = home.scroll.translate_coordinates(home.window, 0, 0)
        area = (x + a, y + b, home.body.get_allocated_width(), home.scroll.get_allocated_height())
        if _rect(area) and all(_rect(r) for r in obstacles):
            return area, obstacles
    except (AttributeError, TypeError, ValueError, RuntimeError, OverflowError, IndexError):
        pass
    return None


def decision_space(home):
    body = _paired_body(home)
    if body:
        area, obstacles = body
        widths = reading_columns(area, obstacles)
        if widths:
            return area[2], widths


def reading_page(area, obstacles):
    """Return usable side columns and full-width space above both surfaces.

    Limit the chart to the first part of the document so scrolling up can
    only take it farther from the pair. Side columns are safe at any scroll.
    """
    if (
        not _rect(area)
        or type(obstacles) not in (list, tuple)
        or not 1 <= len(obstacles) <= 3
        or not all(_rect(r) for r in obstacles)
    ):
        return None
    x, y, w, h = area
    visible = [(a, b, c, d) for a, b, c, d in obstacles if a < x + w and a + c > x and b < y + h and b + d > y]
    if not visible:
        return None
    left = max(0, min(a for a, b, c, d in visible) - 12 - x)
    right = max(0, x + w - max(a + c for a, b, c, d in visible) - 12)
    if not (left >= 224 and right >= 230):
        if max(left, right) < 290:
            return None
        left, right = (left, 0) if left >= right else (0, right)
    clear = min(b for a, b, c, d in visible) - y - 12
    return w, left, right, min(275, clear) if clear >= 176 else 0


def page_space(home):
    body = _paired_body(home)
    if body:
        return reading_page(*body)
