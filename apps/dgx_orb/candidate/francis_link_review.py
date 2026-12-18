"""Open a scoped reading of changes to one saved task's direct links."""

from datetime import date
from time import monotonic, time

from francis_autonomy import STOP
from francis_baseline_view import _STATUS
from francis_home_view import Gtk, box, btn, pack, txt, rule
from francis_unlock_view import _watch, _ERRORS
import francis_baseline_store as storage

SUPPORTS_DECISIONS = True
_PAGE = 4
_STALE = "These records changed or expired. Close and refresh Living Future."
_RELATION = dict(
    added="Added",
    removed="Removed",
    unmatched="Earlier parent unmatched",
    done="Now marked done",
    open="Open again",
    changed="Status changed",
    same="Unchanged",
)


def offer(home, parent, now, token):
    change = now["direct"]
    view, key = home.view, now["key"]
    if change.edges or not change.known:
        txt(parent, change.summary(), "ice" if change.known else "warn")
    if not change.edges:
        return

    def inspect():
        if home.dialog:
            return

        def fill(panel, _):
            dialog = home.dialog
            dialog.set_default_size(666, -1)
            pane = box(panel, True, 9, True)
            deadline = monotonic() + 120
            retired = False

            def active():
                if retired or home.dialog is not dialog:
                    return False
                try:
                    if (
                        home.closed
                        or STOP.exists()
                        or home.view is not view
                        or view["scope"] != home.scope
                        or home.tab != "outlook"
                        or not home.comparing
                        or not 0 < deadline - monotonic() <= 120
                        or home.center
                        and (not home.center.active() or home.center.engine.error)
                    ):
                        return False
                    from francis_recap import _fresh

                    current = _fresh(home.model, view)
                    record = storage.read(home.model, view["scope"], view["name"])
                    return (
                        record
                        and record[0]
                        and record[1] == token
                        and current["read_at"] >= view["read_at"]
                        and view["read_at"] <= time()
                        and date.fromtimestamp(view["read_at"]) == date.today()
                        and not STOP.exists()
                        and monotonic() < deadline
                    )
                except _ERRORS:
                    return False

            def retire():
                nonlocal retired
                if retired or home.dialog is not dialog:
                    return
                retired = True
                if pane.get_mapped():
                    pane.set_size_request(pane.get_allocated_width(), pane.get_allocated_height())
                for child in pane.get_children():
                    child.destroy()
                txt(pane, _STALE, "warn", limit=55).show()

            def visit(target):
                if not active():
                    retire()
                    return
                dialog.destroy()
                home.focus_record(view, target)

            if not active():
                retire()
                return
            txt(pane, view["items"][key]["title"], "sub", limit=54)
            txt(pane, change.summary(), "ice", limit=64)
            txt(
                pane,
                "Saved forecast → current reading. Only direct links are compared. A removed link does not mean the task was completed.",
                "meta",
                limit=70,
            )
            scroll = pack(pane, Gtk.ScrolledWindow(), True)
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_min_content_height(322)
            sheet = box(v=True, gap=8)
            sheet.set_margin_end(16)
            scroll.add(sheet)
            controls = box(pane, gap=9)

            def page(offset):
                if not active():
                    retire()
                    return
                for container in (sheet, controls):
                    for w in container.get_children():
                        w.destroy()
                scroll.get_vadjustment().set_value(0)
                draw(sheet, change, offset, view, visit)
                end = min(offset + _PAGE, len(change.edges))
                txt(controls, f"{offset + 1}–{end} of {len(change.edges)}", "meta", True)
                if offset:
                    btn(controls, "Previous", lambda: page(offset - _PAGE))
                if end < len(change.edges):
                    btn(controls, "Next", lambda: page(end))
                pane.show_all()

            page(0)
            _watch(dialog, active, retire)

        home.form("Direct prerequisites", None, fill)

    btn(box(parent), "Review prerequisites", inspect, "minimal")


def draw(sheet, change, offset, view, visit, *, histories=None, inspect=None):
    for edge in change.edges[offset : offset + _PAGE]:
        rule(sheet)
        band = box(sheet)
        desc = box(band, True, 3, True)
        role = _RELATION[edge.relation]
        if edge.key is None:
            txt(desc, role, "warn")
            txt(desc, "Saved as " + _STATUS[edge.before] + ". No verified record now.", "meta", limit=44)
            continue
        available = bool(inspect and histories and histories.get(edge.key))
        txt(desc, view["items"][edge.key]["title"], "body", limit=32 if available else 40)
        before = _STATUS[edge.before] if edge.before else "No link"
        after = _STATUS[edge.now] if edge.relation != "removed" else "No link"
        txt(desc, role + "    ·    " + before + " → " + after, "meta", limit=34 if available else 44)
        if available:
            btn(band, "Decisions", lambda e=edge, r=role: inspect(e, r), "minimal").set_valign(Gtk.Align.CENTER)
        btn(band, "Open in Focus", lambda k=edge.key: visit(k)).set_valign(Gtk.Align.CENTER)


def inline(body, controls, view, change, focus, reset, valid, back, offset=0, *, histories=None, inspect=None):
    if not valid():
        return
    reset()
    txt(body, "Direct prerequisites", "sub")
    txt(body, change.summary(), "ice", limit=59)

    def page(start):
        inline(body, controls, view, change, focus, reset, valid, back, start, histories=histories, inspect=inspect)

    def decisions(edge, role):
        inspect(edge, role, lambda: page(offset))

    draw(body, change, offset, view, focus, histories=histories, inspect=decisions if inspect else None)
    btn(controls, "Back", back, "minimal")
    end = min(offset + _PAGE, len(change.edges))
    txt(controls, f"{offset + 1}–{end} of {len(change.edges)}", "meta", True)
    if offset:
        btn(controls, "Previous", lambda: page(offset - _PAGE))
    if end < len(change.edges):
        btn(controls, "Next", lambda: page(end))
    body.show_all()
    controls.show_all()
