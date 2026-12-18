"""One local, user-requested comment in the foreground Evidence window.

Opening the form only resolves keys. Never put content in a case, advice,
memory, worker request, log, option label or HTML/markup renderer.
"""

from dataclasses import dataclass
import hashlib
import sqlite3
import time
import unicodedata

import francis_horizon as board_reader

MAX_TIES = 32
MAX_TEXT = 12000
VALID_FOR = 120
VISIBLE_FOR = 60


@dataclass(frozen=True, repr=False)
class Reference:
    board: str
    task: str
    revision: str
    stamp: int
    keys: tuple
    issued: float

    @property
    def count(self):
        return len(self.keys)


def _require(ok):
    if not ok:
        raise ValueError("Refresh the source before opening a comment.")


def _current(ref):
    return 0 <= time.monotonic() - ref.issued < VALID_FOR


def _match(db, now, token, case):
    board, key = case["board"], case["id"]
    # Never resolve the text through a view, generated field or composite key.
    tables = db.execute("PRAGMA main.table_list('task_comments')").fetchall()
    _require(len(tables) == 1 and tables[0][:3] == ("main", "task_comments", "table"))
    cols = {c[1]: (c[2].upper(), c[5], c[6]) for c in db.execute("PRAGMA main.table_xinfo(task_comments)")}
    _require(
        cols.get("id") == ("INTEGER", 1, 0)
        and cols.get("task_id") == ("TEXT", 0, 0)
        and cols.get("created_at") == ("INTEGER", 0, 0)
        and cols.get("body") == ("TEXT", 0, 0)
        and sum(bool(c[1]) for c in cols.values()) == 1
    )
    cards, partial = board_reader._rows(db, now)
    _require(
        not partial
        and key in cards
        and key not in cards.uncertain
        and all(p in cards for entry in cards.values() for p in entry[3])
    )
    row, state = cards[key][:2]
    _require(state == case["status"] and type(row[3]) is int and 0 < row[3] <= now)
    source = hashlib.sha256(repr(("source-1", token, board, key, row[3])).encode()).hexdigest()[:24]
    revision = dict(board_reader._revisions(token, board, cards))[key]
    _require(case["source_key"] == source and case["revision"] == revision)
    if row[14] is None:
        return None
    stamp = row[16]
    _require(type(stamp) is int and row[3] <= stamp <= now)
    _require(
        db.execute(
            """SELECT 1 FROM task_comments WHERE task_id=? AND
        (task_id COLLATE BINARY != ? OR typeof(created_at) != 'integer'
         OR created_at < ? OR created_at > ?) LIMIT 1""",
            (key, key, row[3], now),
        ).fetchone()
        is None
    )
    # MAX(id) and MAX(created_at) can refer to different comments after a backfill.
    keys = tuple(
        n
        for (n,) in db.execute(
            """SELECT id FROM task_comments
        WHERE task_id COLLATE BINARY=? AND created_at=? ORDER BY id LIMIT ?""",
            (key, stamp, MAX_TIES + 1),
        )
    )
    _require(0 < len(keys) <= MAX_TIES and all(type(k) is int and k > 0 for k in keys))
    return Reference(board, key, revision, stamp, keys, time.monotonic())


def _plain(value):
    _require(type(value) is str and 0 < len(value) <= MAX_TEXT and value.strip())
    _require(
        all(
            c in "\n\r\t"
            or (
                unicodedata.category(c) != "Cc"
                and unicodedata.bidirectional(c) not in ("LRO", "RLO", "LRE", "RLE", "PDF", "LRI", "RLI", "FSI", "PDI")
            )
            for c in value
        )
    )
    return value


def _lookup(home, case, ref=None, index=None):
    try:
        _require(
            isinstance(case, dict)
            and case.get("local") is False
            and case["board"] in board_reader._BOARDS
            and board_reader._ID.fullmatch(case["id"])
        )
        with board_reader._source(home, case["board"]) as (db, now, token, limit):
            fresh = _match(db, now, token, case)
            _require(time.monotonic() < limit)
            if ref is None:
                return fresh
            _require(
                fresh is not None
                and _current(ref)
                and (fresh.board, fresh.task, fresh.revision, fresh.stamp, fresh.keys)
                == (ref.board, ref.task, ref.revision, ref.stamp, ref.keys)
            )
            rows = db.execute(
                """SELECT body FROM main.task_comments
                WHERE id=? AND task_id COLLATE BINARY=? AND created_at=? LIMIT 2""",
                (fresh.keys[index], fresh.task, fresh.stamp),
            ).fetchall()
            _require(len(rows) == 1 and time.monotonic() < limit and _current(ref))
            return _plain(rows[0][0])
    except (IndexError, KeyError, TypeError, ValueError, RuntimeError, OSError, OverflowError, sqlite3.Error):
        raise ValueError("Comment unavailable. Refresh and check the source.") from None


def locate(home, case):
    """Resolve only a current, scoped set of same-second comment IDs."""
    return _lookup(home, case)


def read(home, case, ref, index=0):
    """Read current text of one chosen row in the same transaction as revalidation."""
    _require(type(ref) is Reference and type(index) is int and 0 <= index < ref.count)
    return _lookup(home, case, ref, index)


def details(home, view, case, parent, facts):
    """Return the summary container. The private page is never part of that summary."""
    from gi.repository import GLib, Gtk
    from francis_home_view import box, btn, combo, pack, txt

    dialog = home.dialog
    comments = [row for row in facts["rows"] if row["kind"] == "comment"]
    ref = None
    if comments:
        try:
            _require(view["state"] == "current" and view["scope"] == case["board"])
            ref = locate(home.model.home, case)
            _require(ref is not None and len(comments) == 1 and ref.stamp == comments[0]["stamp"])
        except ValueError:
            ref = None
            txt(parent, "Comment unavailable. Refresh or check the original board.", "warn", limit=50)

    def scroller():
        pane = Gtk.ScrolledWindow()
        pane.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        pane.set_min_content_height(284)
        return pane

    stack = Gtk.Stack()
    summary, metadata = box(v=True, gap=9), box(v=True, gap=8)
    pane = scroller()
    pane.add(metadata)
    pack(summary, pane, True)
    stack.add_named(summary, "summary")
    if view.get("state") == "current" and case.get("source_key") and facts.get("state") in ("current", "limited"):
        from francis_run_view import focus

        focus(home, view, case, summary, stack)
    if not ref:
        pack(parent, stack)
        return metadata

    date = time.strftime("%b %-d, %Y  ·  %-I:%M:%S %p %Z", time.localtime(ref.stamp))
    txt(parent, "Latest comment    /    " + date, "ice", limit=52)
    pack(parent, stack)
    page = box(v=True, gap=9)
    stack.add_named(page, "private")
    body = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
    body.set_can_focus(False)
    body.set_left_margin(14)
    body.set_right_margin(14)
    body.set_top_margin(12)
    body.set_bottom_margin(12)
    body.set_pixels_below_lines(3)
    # No automatic links, selections, primary clipboard or editable surface.
    body.connect("button-press-event", lambda *_: True)
    body.get_accessible().set_name("Selected Hermes comment")
    private = scroller()
    private.add(body)
    pack(page, private, True)
    line = box(summary)
    select = None
    if ref.count > 1:
        options = {"": "Choose a comment"}
        options.update({str(i): f"Comment {i + 1} of {ref.count}" for i in range(ref.count)})
        select = combo(line, options, "")
    else:
        txt(line, "Visible here only. Hidden on window switch.", "meta", True, limit=30)
    info = txt(page, "", "meta", limit=50)
    timer = None
    until = 0

    def valid():
        return (
            not home.closed
            and home.dialog is dialog
            and dialog.get_mapped()
            and dialog.is_active()
            and home.view is view
            and home.scope == view["scope"]
            and home.selected == case["id"]
            and view["items"].get(case["id"]) is case
            and (not home.center or not getattr(home.center, "stopping", False))
            and _current(ref)
        )

    def hide(*_):
        nonlocal timer
        if timer is not None:
            GLib.source_remove(timer)
            timer = None
        body.get_buffer().set_text("")
        stack.set_visible_child_name("summary")
        return False

    def check():
        nonlocal timer
        if time.monotonic() < until and valid():
            return True
        timer = None
        return hide()

    def show():
        nonlocal timer, until
        if timer is not None:
            return
        index = 0
        if select:
            chosen = select.get_active_id()
            if not chosen:
                return
            index = int(chosen)
        try:
            _require(valid())
            current = home.model.fresh(view)
            _require(current["state"] == "current")
            content = read(home.model.home, current["items"][case["id"]], ref, index)
            _require(valid())
        except (KeyError, ValueError, RuntimeError, OSError):
            reveal.set_sensitive(False)
            if select:
                select.set_sensitive(False)
            txt(summary, "Comment unavailable. Close and refresh the source.", "warn", limit=50).show()
            return
        until = min(time.monotonic() + VISIBLE_FOR, ref.issued + VALID_FOR)
        info.set_text(f"Comment {index + 1} of {ref.count}   ·   Live text at opening. Hidden within a minute.")
        body.get_buffer().set_text(content)
        body.get_buffer().place_cursor(body.get_buffer().get_start_iter())
        private.get_vadjustment().set_value(0)
        stack.set_visible_child_name("private")
        timer = GLib.timeout_add(200, check)

    reveal = btn(line, "Show comment", show, "strong")
    if select:
        reveal.set_sensitive(False)
        select.connect("changed", lambda w: reveal.set_sensitive(bool(w.get_active_id())))
    btn(box(page), "Hide comment", hide)
    dialog.connect("focus-out-event", hide)
    dialog.connect("unmap", hide)
    dialog.connect("destroy", hide)
    return metadata
