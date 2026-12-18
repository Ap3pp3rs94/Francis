"""Owner-local inbox shared by the Orb bubble and Francis's Orb tools."""

from __future__ import annotations

from contextlib import closing, contextmanager
import os
import hashlib
from typing import NamedTuple
from pathlib import Path
import sqlite3
import stat
import time
import uuid


_MAX_ROWS = 10000


class Full(RuntimeError):
    """An explicit owner decision is required before new messages can fit."""


class HistoryChanged(RuntimeError):
    """The displayed exchange is no longer eligible for removal."""


class Exchange(NamedTuple):
    key: int
    stamp: bytes
    messages: tuple
    older: bool
    newer: bool
    stored: int
    capacity: int
    removable: bool


def _table(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _text(value, limit):
    if (
        not isinstance(value, str)
        or not 1 <= len(value.strip()) <= limit
        or any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value)
    ):
        raise ValueError("A message with bounded plain text is required")
    return value.strip()


class OrbMessages:
    def __init__(self, runtime):
        root = Path(runtime) / "conversation"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("Orb conversation requires owner-only storage")
        self.file = root / "messages.sqlite3"
        fd = os.open(self.file, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise RuntimeError("Orb messages require an owner-only database")
            self._identity = (info.st_dev, info.st_ino)
        finally:
            os.close(fd)
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS message (
                id INTEGER PRIMARY KEY, author TEXT NOT NULL, body TEXT NOT NULL,
                status TEXT NOT NULL, reply_to INTEGER, expires REAL, input_id TEXT UNIQUE)""")

    def _verify_owner(self):
        root = self.file.parent
        for path in (
            root,
            self.file,
            *(self.file.with_name(self.file.name + ext) for ext in ("-journal", "-shm", "-wal")),
        ):
            try:
                info = path.lstat()
            except FileNotFoundError:
                if path not in (root, self.file):
                    continue
                raise HistoryChanged("Local history is no longer available.")
            if (
                info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or (
                    not stat.S_ISDIR(info.st_mode)
                    if path == root
                    else not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                )
                or (path == self.file and (info.st_dev, info.st_ino) != self._identity)
            ):
                raise HistoryChanged("Cannot verify local history.")

    @contextmanager
    def _transaction(self, write=True):
        self._verify_owner()
        with closing(sqlite3.connect(self.file, timeout=0.3)) as db:
            self._verify_owner()
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            with db:
                yield db
                if write:
                    self._verify_owner()

    @staticmethod
    def _append(db, author, body, status="ready", reply_to=None, expires=None, input_id=None):
        # Protect the reply slot *before* dispatch. A background post may
        # arrive between a question and its answer, or during an ordinary turn.
        stamp = time.time()
        used, reserved = db.execute(
            "SELECT count(*),coalesce(sum(status='sending' OR (status='waiting' AND expires>?)),0) FROM message",
            (stamp,),
        ).fetchone()
        needed = 1 + int(status in ("sending", "waiting"))
        if reply_to is not None:
            reserved -= db.execute(
                "SELECT count(*) FROM message WHERE id=? AND (status='sending' OR (status='waiting' AND expires>?))",
                (reply_to, stamp),
            ).fetchone()[0]
        if used + reserved + needed > _MAX_ROWS:
            raise Full("Local Reply history is full. Review saved exchanges in History.")
        # A polling reader holds the last id, even when the owner removes
        # the newest exchange. Never recycle an id after deletion.
        peak = db.execute("SELECT coalesce(max(id),0) FROM message").fetchone()[0]
        if _table(db, "reply_watermark"):
            row = db.execute("SELECT high FROM reply_watermark WHERE slot=1").fetchone()
            if not row or type(row[0]) is not int or row[0] < 1:
                raise RuntimeError("Could not verify the local message sequence.")
            peak = max(peak, row[0])
        cursor = db.execute(
            "INSERT INTO message(id,author,body,status,reply_to,expires,input_id) VALUES(?,?,?,?,?,?,?)",
            (peak + 1, author, body, status, reply_to, expires, input_id),
        )
        return cursor.lastrowid

    @staticmethod
    def _open_question(db):
        return db.execute(
            """SELECT id FROM message WHERE status='waiting' AND expires > ?
                           ORDER BY id LIMIT 1""",
            (time.time(),),
        ).fetchone()

    def speak(self, text):
        with self._transaction() as db:
            return self._append(db, "Francis", _text(text, 1200))

    def ask(self, text, seconds):
        if type(seconds) is not int or not 5 <= seconds <= 90:
            raise ValueError("An Orb question can wait from 5 to 90 seconds")
        with self._transaction() as db:
            if self._open_question(db) is not None:
                raise RuntimeError("The Orb already has a pending question")
            return self._append(db, "Francis", _text(text, 1200), "waiting", expires=time.time() + seconds)

    def answer(self, question):
        with self._transaction(False) as db:
            row = db.execute("SELECT body FROM message WHERE reply_to=? AND author='You'", (question,)).fetchone()
            return row["body"] if row else None

    def close_question(self, question):
        with self._transaction() as db:
            db.execute("UPDATE message SET status='closed' WHERE id=? AND status='waiting'", (question,))

    def pending_question(self):
        with self._transaction(False) as db:
            question = self._open_question(db)
            return question["id"] if question else None

    def post_human(self, text, *, expected_question=...):
        body = _text(text, 2000)
        with self._transaction() as db:
            question = self._open_question(db)
            if expected_question is not ... and expected_question != (question["id"] if question else None):
                raise RuntimeError("Question changed. Review the draft before sending again.")
            if question:
                ident = self._append(db, "You", body, reply_to=question["id"])
                db.execute("UPDATE message SET status='closed' WHERE id=?", (question["id"],))
                return {"id": ident, "question": question["id"]}
            if db.execute("SELECT 1 FROM message WHERE status='sending' LIMIT 1").fetchone():
                raise RuntimeError("Francis is already responding")
            input_id = uuid.uuid4().hex
            ident = self._append(db, "You", body, "sending", input_id=input_id)
            return {"id": ident, "input_id": input_id, "text": body}

    def settle(self, ident, *, reply=None, visit=None):
        with self._transaction() as db:
            state = db.execute("SELECT status FROM message WHERE id=? AND author='You'", (ident,)).fetchone()
            if not state or state["status"] != "sending":
                raise RuntimeError("Orb conversation reply is no longer pending")
            if reply:
                new_id = self._append(db, "Francis", _text(reply, 4000), reply_to=ident)
                if visit is not None:
                    from francis_visit_receipt import safe_label

                    label = safe_label(visit) or "Visit unconfirmed · Check Presence"
                    # A fixed local status attached to this reply. No app name,
                    # window information, visit token or chat identifiers.
                    db.execute("CREATE TABLE IF NOT EXISTS reply_visit (id INTEGER PRIMARY KEY, label TEXT NOT NULL)")
                    db.execute("INSERT INTO reply_visit VALUES(?,?)", (new_id, label))
            db.execute("UPDATE message SET status=? WHERE id=?", ("complete" if reply else "unconfirmed", ident))

    def mark_interrupted(self):
        with self._transaction() as db:
            db.execute("UPDATE message SET status='unconfirmed' WHERE status='sending'")

    def rows(self, after=None):
        with self._transaction(False) as db:
            if after is None:
                rows = reversed(db.execute("SELECT * FROM message ORDER BY id DESC LIMIT 30").fetchall())
            else:
                rows = db.execute("SELECT * FROM message WHERE id > ? ORDER BY id LIMIT 30", (after,))
            result = [dict(row) for row in rows]
            self._notes(db, result)
            return result

    @staticmethod
    def _notes(db, rows):
        if not rows or not _table(db, "reply_visit"):
            return
        from francis_visit_receipt import safe_label

        keys = tuple(r["id"] for r in rows)
        marks = ",".join("?" for _ in keys)
        labels = dict(db.execute(f"SELECT id,label FROM reply_visit WHERE id IN ({marks})", keys))
        for row in rows:
            if row["id"] in labels and row["author"] == "Francis":
                row["visit"] = safe_label(labels[row["id"]]) or "Visit unconfirmed · Check Presence"

    def _exchange(self, db, key, older, newer):
        rows = [
            dict(r)
            for r in db.execute("SELECT * FROM message WHERE id=? OR reply_to=? ORDER BY id LIMIT 3", (key, key))
        ]
        if (
            not 1 <= len(rows) <= 2
            or rows[0]["reply_to"] is not None
            or rows[0]["id"] != key
            or any(
                r["author"] not in ("Francis", "You") or type(r["body"]) is not str or not 0 < len(r["body"]) <= 4000
                for r in rows
            )
            or (len(rows) == 2 and (rows[0]["author"] == rows[1]["author"] or rows[1]["reply_to"] != key))
        ):
            raise HistoryChanged("Cannot verify this exchange.")
        self._notes(db, rows)
        info = self.file.stat()
        # Recheck the full row, including reply/parent relationship, on commit.
        digest = hashlib.sha256(repr((info.st_dev, info.st_ino, rows)).encode()).digest()
        total = db.execute("SELECT count(*) FROM message").fetchone()[0]
        readable = tuple((r["author"], r["body"], r["status"], r.get("visit")) for r in rows)
        held = db.execute(
            "SELECT 1 FROM message WHERE status='sending' OR (status='waiting' AND expires>?) LIMIT 1", (time.time(),)
        ).fetchone()
        removable = not held and all(
            r["status"] in ("ready", "closed", "unconfirmed", "complete", "waiting")
            and (r["expires"] is None or r["expires"] < time.time())
            for r in rows
        )
        return Exchange(key, digest, readable, older, newer, total, _MAX_ROWS, removable)

    def history(self, query="", *, anchor=None, direction="latest"):
        """Read one local exchange at a time. Return no provider/session metadata."""
        if (
            type(query) is not str
            or len(query) > 100
            or direction not in ("latest", "older", "newer")
            or (direction != "latest" and (type(anchor) is not int or anchor < 1))
        ):
            raise ValueError("Invalid local history request.")
        with self._transaction(False) as db:
            if query.strip():
                db.create_function("local_match", 1, lambda body: query.strip().casefold() in body.casefold())
                where = "WHERE local_match(body)"
            else:
                where = ""
            # At most the existing storage bound of ids. Only the selected
            # message bodies are handed to the view.
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT DISTINCT coalesce(reply_to,id) AS parent FROM message "
                    + where
                    + " ORDER BY parent DESC LIMIT ?",
                    (_MAX_ROWS + 1,),
                )
            ]
            if len(ids) > _MAX_ROWS:
                raise HistoryChanged("Could not verify local history.")
            if direction == "latest":
                if not ids:
                    return None
                index = 0
            else:
                if anchor not in ids:
                    raise HistoryChanged("History changed.")
                index = ids.index(anchor) + (1 if direction == "older" else -1)
                if not 0 <= index < len(ids):
                    raise HistoryChanged("History changed.")
            return self._exchange(db, ids[index], index + 1 < len(ids), index > 0)

    def forget_exchange(self, shown):
        """Remove only the exact local rows the owner reviewed. No chat dispatch."""
        if type(shown) is not Exchange or not shown.removable:
            raise HistoryChanged("Choose a saved exchange.")
        with self._transaction() as db:
            current = self._exchange(db, shown.key, False, False)
            if current.stamp != shown.stamp or not current.removable or shown.messages != current.messages:
                raise HistoryChanged("The exchange changed or is being used.")
            db.execute("PRAGMA secure_delete=ON")
            db.execute(
                "CREATE TABLE IF NOT EXISTS reply_watermark (slot INTEGER PRIMARY KEY CHECK(slot=1), high INTEGER NOT NULL)"
            )
            db.execute(
                "INSERT INTO reply_watermark VALUES(1,(SELECT max(id) FROM message)) "
                "ON CONFLICT(slot) DO UPDATE SET high=max(high,excluded.high)"
            )
            ids = (shown.key, shown.key)
            removed = tuple(
                r[0] for r in db.execute("SELECT id FROM message WHERE id=? OR reply_to=? ORDER BY id", ids)
            )
            if db.execute(
                "SELECT 1 FROM message WHERE reply_to IN (SELECT id FROM message WHERE reply_to=?)", (shown.key,)
            ).fetchone():
                raise HistoryChanged("Unexpected exchange structure.")
            if _table(db, "reply_visit"):
                db.execute("DELETE FROM reply_visit WHERE id IN (SELECT id FROM message WHERE id=? OR reply_to=?)", ids)
            n = db.execute("DELETE FROM message WHERE id=? OR reply_to=?", ids).rowcount
            if n != len(current.messages):
                raise HistoryChanged("History changed.")
        return removed
