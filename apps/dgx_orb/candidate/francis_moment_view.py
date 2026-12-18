"""Private visual memory. Images enter only on Paste, persist only on Save."""

from datetime import datetime
from gi.repository import GdkPixbuf
from francis_home_view import Gtk, GLib, Gdk, txt, box, btn, rule, pack, OWNERS
from francis_workspace import require
from francis_baseline_view import _STATUS
from francis_autonomy import STOP
import francis_moments as m
from francis_still import encode, decode


def _picture(parent, pix, width, height):
    ratio = min(width / pix.get_width(), height / pix.get_height(), 1)
    if ratio < 1:
        pix = pix.scale_simple(
            max(1, int(ratio * pix.get_width())), max(1, int(ratio * pix.get_height())), GdkPixbuf.InterpType.BILINEAR
        )
    return pack(parent, Gtk.Image.new_from_pixbuf(pix))


def _stamp(row):
    return datetime.fromtimestamp(row["when"]).strftime("%b %-d, %Y    ·    %-I:%M %p")


def _facts(row):
    return "    ·    ".join(
        (_STATUS[row["status"]], OWNERS[row["owner"]], "Due " + row["due"] if row["due"] else "No date")
    )


def offer(h, view, key):
    require(not h.dialog and h.view is view and h.scope == view["scope"] and not h.closed, m.STALE)
    fresh = h.model.fresh(view)
    facts = m._facts(fresh, key)
    token = m.token_now(h.model, h.scope, view["name"])
    state = {"image": "", "waiting": False}

    def fill(p, field):
        form = h.dialog
        form.set_default_size(558, -1)
        txt(p, view["name"] + "    /    PRIVATE MOMENT", "kicker", limit=49)
        txt(p, facts["title"], "sub", limit=52)
        txt(p, _facts(facts) + f"    ·    {facts['open']} downstream", "meta", limit=60)
        field("caption", "Caption", hint="Optional · what should you remember?").set_max_length(240)
        field(
            "days",
            "Consider this relevant for up to",
            "7",
            options={"1": "24 hours", "7": "7 days", "30": "30 days", "0": "History only"},
        )
        line = box(p)
        preview = box(p, v=True, gap=4)
        info = txt(p, "Optional image from your clipboard. Paste only what you want to keep.", "meta", limit=56)

        def display(pix):
            for child in preview.get_children():
                child.destroy()
            if pix:
                _picture(preview, pix, 450, 130).show()
            remove.set_visible(bool(pix))

        def clear():
            state["image"] = ""
            display(None)
            info.set_text("No image attached.")

        def pasted(_, pix):
            if h.dialog is not form or h.closed:
                return
            state["waiting"] = False
            paste.set_sensitive(True)
            try:
                require(pix is not None, m.STALE)
                data = encode(pix)
                sample = decode(data)
                display(sample)
                state["image"] = data
                info.set_text(f"Saving this image at {sample.get_width()} × {sample.get_height()}.")
            except (ValueError, TypeError, GLib.Error, OverflowError):
                clear()
                info.set_text("No supported image. Copy a single image up to 16 megapixels.")

        def request():
            if h.dialog is not form or state["waiting"]:
                return
            clear()
            state["waiting"] = True
            paste.set_sensitive(False)
            info.set_text("Waiting for the copied image…")
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).request_image(pasted)

        paste = btn(line, "Paste image", request)
        remove = btn(line, "Remove image", clear, "minimal")
        remove.set_no_show_all(True)
        txt(
            p,
            "Saves the work details above, links for comparison, caption, date and any image in this workspace. Changes or expiry stop suggestions. The record stays until you forget it.",
            "meta",
            limit=58,
        )

    def save(data):
        require(not state["waiting"], "Wait for the image or cancel.")
        require(
            h.scope == view["scope"]
            and h.view is view
            and h.selected == key
            and not STOP.exists()
            and (not h.center or h.center.active()),
            m.STALE,
        )
        m.remember(h.model, view, key, data["caption"], int(data["days"]), state["image"], expected=token)

    h.form("Remember this moment", "Save on DGX", fill, save)


def _forget(h, scope, name, row, token):
    def fill(p, _):
        txt(p, name + "    /    " + _stamp(row), "kicker", limit=50)
        txt(p, row["title"], "sub", limit=48)
        txt(p, row["caption"] or "No caption", "body", limit=50)
        txt(
            p,
            "Remove this moment and its attached image from Francis. The original work and its decisions stay intact.",
            "meta",
            limit=52,
        )

    def remove(_):
        require(h.scope == scope, m.STALE)
        m.forget(h.model, scope, name, row, expected=token)

    h.form("Forget this moment?", "Forget moment", fill, remove, danger=True, desktop=True)


def gallery(h, key=None):
    if h.closed or h.dialog:
        return
    scope = h.scope
    name = h.model.scopes()[scope]
    rows, token = m.read(h.model, scope, name)
    opening = h.view

    def current():
        if opening and opening["scope"] == scope and opening["state"] == "current":
            try:
                return h.model.fresh(opening)
            except (ValueError, OSError, KeyError):
                pass
        return None

    view = current()

    def fill(p, _):
        form = h.dialog
        form.set_default_size(648, -1)
        txt(p, name + "    /    " + str(len(rows)) + " SAVED    /    PRIVATE", "kicker", limit=60)
        search = pack(p, Gtk.Entry())
        search.get_accessible().set_name("Search moments")
        search.set_max_length(120)
        search.set_placeholder_text("Search by caption, work, status or YYYY-MM-DD")
        scroll = pack(p, Gtk.ScrolledWindow(), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(355)
        body = box(v=True, gap=11)
        body.set_margin_end(14)
        scroll.add(body)
        foot = box(p, gap=10)
        active = None
        page = 0
        nearby = key is not None
        timer = 0
        stale = False

        def clear():
            for area in (body, foot):
                for child in area.get_children():
                    child.destroy()
            scroll.get_vadjustment().set_value(0)

        def valid():
            nonlocal stale
            if stale or h.closed or h.dialog is not form:
                return False
            try:
                if (
                    h.scope == scope
                    and h.view is opening
                    and token == m.token_now(h.model, scope, name)
                    and (view is None or current() is not None)
                ):
                    return True
            except (ValueError, OSError, KeyError):
                pass
            stale = True
            clear()
            search.hide()
            txt(body, m.STALE, "warn").show()
            return False

        def go(callback):
            if not valid():
                return
            form.destroy()
            h.guard(callback)

        def inspect(row):
            nonlocal active
            if not valid():
                return
            clear()
            search.hide()
            status, k = m.match(view, row)
            active = (row, status)
            txt(body, _stamp(row), "kicker")
            txt(body, row["title"], "sub", limit=57)
            if row["caption"]:
                txt(body, row["caption"], "body", limit=60)
            if row["image"]:
                try:
                    _picture(body, decode(row["image"]), 535, 180)
                except (ValueError, GLib.Error):
                    txt(body, "Saved image unavailable.", "warn")
            rule(body)
            txt(body, m.LABELS[status], "ice" if status == "matches" else "warn", limit=60)
            txt(body, "Then    /    " + _facts(row) + f"    ·    {row['open']} downstream", "meta", limit=64)
            if k:
                item = view["items"][k]
                if item["title"] != row["title"]:
                    txt(body, "Now called " + item["title"], "meta", limit=60)
                txt(body, "Now    /    " + _facts(item), "body", limit=64)
            if row["days"]:
                until = datetime.fromtimestamp(row["when"] + row["days"] * m.DAY)
                txt(
                    body,
                    f"Consider through {until:%b %-d, %Y at %-I:%M %p} only if the work still matches.",
                    "meta",
                    limit=60,
                )
            btn(foot, "Back", lambda: listing(page), "minimal")
            btn(foot, "Forget", lambda: go(lambda: _forget(h, scope, name, row, token)), "minimal")
            box(foot, grow=True)
            if k:
                btn(foot, "Open in Focus", lambda: go(lambda: h.focus_record(opening, k)), "strong")
            body.show_all()
            foot.show_all()

        def listing(offset=0):
            nonlocal page, active, nearby
            if not valid():
                return
            clear()
            page = offset
            active = None
            search.show()
            found = m.search(rows, search.get_text())

            def all_items():
                nonlocal nearby
                nearby = False
                listing()

            if nearby:
                found = [r for r in found if m.match(view, r) == ("matches", key)]
                btn(foot, "Show all", all_items)
            if not rows:
                txt(body, "Remember a moment", "sub")
                txt(
                    body,
                    "In Focus, select a piece of work and choose Remember moment. Add an optional caption or paste one image.",
                    "body",
                    limit=57,
                )
                txt(
                    body,
                    "Francis compares each moment with the latest work record. Nothing here is sent to chat or saved automatically.",
                    "meta",
                    limit=58,
                )
            elif not found:
                txt(body, "No matching moments.", "meta")
            for row in found[page : page + 5]:
                r = box(body)
                cell = box(r, v=True, gap=4, grow=True)
                status, _ = m.match(view, row)
                txt(cell, _stamp(row) + ("    ·    Image" if row["image"] else ""), "meta", limit=48)
                txt(cell, row["caption"] or row["title"], "sub", limit=47)
                if row["caption"]:
                    txt(cell, row["title"], "meta", limit=48)
                txt(cell, m.LABELS[status], "ice" if status == "matches" else "meta", limit=49)
                btn(r, "Inspect", lambda row=row: inspect(row), "minimal").set_valign(Gtk.Align.CENTER)
                rule(body)
            if found:
                txt(foot, f"{page + 1}–{min(page + 5, len(found))} of {len(found)}", "meta", True)
            if page:
                btn(foot, "Previous", lambda: listing(page - 5))
            if len(found) > page + 5:
                btn(foot, "Next", lambda: listing(page + 5))
            body.show_all()
            foot.show_all()

        def monitor():
            nonlocal timer
            if not valid():
                timer = 0
                return False
            if active and m.match(view, active[0])[0] != active[1]:
                inspect(active[0])
            elif not active and int(m.time.time()) >= expiry[0]:
                expiry[0] = next_expiry()
                listing(page)
            return True

        def next_expiry():
            now = m.time.time()
            return min(
                (r["when"] + r["days"] * m.DAY for r in rows if r["when"] + r["days"] * m.DAY > now),
                default=float("inf"),
            )

        expiry = [next_expiry()]
        search.connect("changed", lambda *_: listing())
        listing()
        timer = GLib.timeout_add_seconds(2, monitor)
        form.connect("destroy", lambda *_: GLib.source_remove(timer) if timer else None)

    h.form("Moments", None, fill)


def focus(h, p, view, key):
    if view["state"] != "current":
        return
    line = box(p, gap=9)
    from francis_recap_view import attention

    btn(line, "Needs you", lambda: h.guard(lambda: attention(h)), "minimal")
    btn(line, "Remember moment", lambda: h.guard(lambda: offer(h, view, key)), "minimal")
    btn(line, "Related moments", lambda: h.guard(lambda: gallery(h, key)), "minimal")


def access(h, p):
    btn(p, "Moments", lambda: h.guard(lambda: gallery(h)), "minimal")
