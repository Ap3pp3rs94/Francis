"""Accept an owner's local coverage note without writing to the Hermes board."""

from datetime import datetime
import time
from francis_workspace import OWNERS, BOARDS, CHANGED, require
import francis_coverage as coverage


def describe(row):
    return OWNERS[row["owner"]] + "    ·    " + ("Due " + row["due"] if row["due"] else "No due date")


def edit(home, key):
    from francis_home_view import txt

    view = home.view
    case = view["items"][key]
    note = view["coverage"].get(key, {})

    def fill(p, field):
        txt(p, case["title"], "sub", limit=42)
        if case.get("coverage_clock"):
            txt(
                p,
                "This note was saved in the future. Check the clock before confirming coverage again.",
                "warn",
                limit=48,
            )
        elif case.get("coverage_state") == "stale":
            txt(p, "This source changed. The old note is excluded until you confirm it again.", "warn", limit=48)
        field("owner", "Who covers this?", note.get("owner", ""), options=OWNERS)
        field("due", "Due date", note.get("due", ""), "YYYY-MM-DD or leave blank")
        txt(
            p,
            "Save for this version only, on your DGX. This changes your forecast. No assignment is sent and the Hermes board stays intact.",
            "meta",
            limit=49,
        )

    def save(d):
        home.model.cover(view, key, d["owner"], d["due"])
        home.clear_assumptions()

    home.form("Your coverage", "Save on this DGX", fill, save)


def forget(home, key, *, saved=None):
    from francis_home_view import txt

    view = home.view if saved is None else saved
    scope = view["scope"]
    note = view["coverage"][key]

    def fill(p, field):
        txt(p, view["items"].get(key, {}).get("title", "Earlier record " + key), "body", limit=46)
        txt(p, describe(note), "ice", limit=46)
        txt(
            p,
            "Remove this local note from future reviews? The source and any separately saved decisions stay intact.",
            "body",
            limit=48,
        )

    def save(_):
        require(home.scope == scope and scope in BOARDS and home.model.scopes().get(scope) == view["name"], CHANGED)
        home.model.uncover(view, key)
        home.clear_assumptions()

    home.form("Forget coverage?", "Forget note", fill, save, danger=True, desktop=saved is not None)


def focus(home, card, case):
    from francis_home_view import txt, box, btn

    if case["local"] or case["status"] == "done":
        return
    key = case["id"]
    note = home.view["coverage"].get(key)
    line = box(card)
    if note:
        active = case["coverage_state"] == "current"
        why = (
            "Check the clock. The saved note is excluded."
            if case.get("coverage_clock")
            else "Source changed. The saved note is excluded."
        )
        txt(line, "On this DGX    ·    " + describe(note) if active else why, "ice" if active else "warn", True, 41)
    else:
        txt(line, "Who could cover this while you’re away?", "meta", True, 40)
    if home.view["state"] == "current":
        btn(line, "Review coverage" if note else "Set coverage", lambda: edit(home, key))
    if note:
        btn(line, "Forget", lambda: forget(home, key), "minimal")


def manage(home):
    from francis_home_view import txt, box, btn

    view = home.view
    if view is None:
        scope = home.scope
        if scope not in BOARDS:
            return
        try:
            name = home.model.scopes()[scope]
            saved = coverage.read(home.model.root / "coverage", scope)
        except (ValueError, OSError, KeyError):
            txt(home.body, "I couldn’t verify the saved coverage notes. Nothing was changed.", "warn")
            return
        # Dates and owner labels come only from the chosen local note file.
        # No source reading means no claim of current coverage and no edits.
        view = dict(scope=scope, name=name, items={}, coverage=saved, state="unavailable", read_at=time.time())
    if not view.get("coverage"):
        return
    panel = home.card()
    txt(panel, "Coverage on this DGX    /    " + view["name"], "sub")
    txt(panel, "These notes belong to this workspace. Changed or unavailable records are excluded.", "meta")
    for key, note in sorted(view["coverage"].items(), key=lambda row: -row[1]["recorded"]):
        c = view["items"].get(key)
        line = box(panel)
        info = box(line, True, 3, True)
        txt(info, c["title"] if c and not c["local"] else "Earlier record " + key, "body", limit=43)
        current = c and c.get("coverage_state") == "current"
        try:
            saved = datetime.fromtimestamp(note["recorded"]).strftime("%b %-d, %Y")
        except (ValueError, OverflowError, OSError):
            saved = "Check date"
        future = note["recorded"] > view["read_at"]
        label = "Applied" if current else "Excluded · Check the clock" if future else "Excluded"
        txt(info, label + "    ·    " + saved + "    ·    " + describe(note), "ice" if current else "warn", limit=52)
        if c and not c["local"] and c["status"] != "done" and view["state"] == "current":
            btn(line, "Review", lambda k=key: edit(home, k))
        btn(line, "Forget", lambda k=key: forget(home, k, saved=None if home.view is view else view), "minimal")
