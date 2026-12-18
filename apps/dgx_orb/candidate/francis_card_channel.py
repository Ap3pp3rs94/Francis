"""One read-only candidate between the map's click and the visible Reply.

Only the original board/key and short-lived control messages cross this
channel. The map and Reply each check data_version on their own connection.
The two observations overlap, and neither holds an open SQLite transaction.
"""

from dataclasses import dataclass
from pathlib import Path
import re
import sqlite3

import francis_horizon as board
from francis_discussion import Ticket
from francis_workspace import Workspace

_ERRORS = (
    AttributeError,
    IndexError,
    KeyError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
    OverflowError,
    sqlite3.Error,
)
_KEY = re.compile(r"[0-9a-f]{24}")
_TASK = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")


class Observation:
    def __init__(self, model, scope):
        self.scope = scope
        self.path = Path(model.home) / ".hermes" / board._BOARDS[scope]
        self.identity = board._identity(self.path, scope)
        self.closed_wal = board._closed_wal(self.path)
        self.db = None
        # With a checkpointed, idle WAL, opening a normal reader could
        # create files. Require unchanged main file and absent sidecars.
        if self.closed_wal is None:
            self.db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.05)
            try:
                self.db.execute("PRAGMA query_only=ON")
                self.db.execute("PRAGMA trusted_schema=OFF")
                self.version = self.db.execute("PRAGMA main.data_version").fetchone()
            except BaseException:
                self.close()
                raise

    def verify(self):
        if (
            board._identity(self.path, self.scope) != self.identity
            or board._closed_wal(self.path) != self.closed_wal
            or self.closed_wal is None
            and (
                self.db is None
                or self.db.in_transaction
                or self.db.execute("PRAGMA main.data_version").fetchone() != self.version
            )
        ):
            raise ValueError("The reviewed board changed.")

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None


@dataclass(slots=True, repr=False)
class Pending:
    nonce: str
    started: float
    owner: tuple
    inbox: object
    edit: int
    ticket: Ticket
    model: Workspace
    observation: Observation


def send(sock, status, nonce):
    try:
        wire = (status + " " + nonce).encode("ascii")
        return sock.send(wire) == len(wire)
    except OSError:
        return False


def discard(c):
    p = getattr(c, "pending_card", None)
    c.pending_card = None
    if p is not None:
        p.observation.close()


def current(c):
    info = c.read() or {}
    story = info.get("map_story")
    return (
        c.guarded
        and c.pair_stamp is None
        and c.inbox is not None
        and isinstance(story, dict)
        and story.get("state") == "current"
        and story.get("review_protocol") == 2
        and info.get("galaxy_open") is True
        and not info.get("snapshot_error")
        and info.get("pid") == c.story_owner
        and c.channel_id == (c.story_owner, story.get("port"))
    )


def expire(c, now):
    p = c.pending_card
    if p is not None and (
        not 0 <= now - p.started < 3 or c.inbox is not p.inbox or c.channel_id != p.owner or not current(c)
    ):
        discard(c)


def process(c, parts, clock):
    if len(parts) not in (2, 5) or not _KEY.fullmatch(parts[1]) or not current(c):
        return
    command, nonce = parts[:2]
    p = c.pending_card
    if command == "prepare" and len(parts) == 5:
        _, _, stamp, scope, key = parts
        if scope not in board._BOARDS or not _TASK.fullmatch(key):
            return
        try:
            started = float(stamp)
        except (ValueError, OverflowError):
            return
        if not 0 <= clock() - started < 3 or started <= c.last_prepare:
            return
        # Strictly increasing start times bind replay protection to this
        # paired channel without keeping a collection of old requests.
        c.last_prepare = started
        if p is not None:
            if p.nonce != nonce:
                send(c.inbox, "busy", nonce)
            return
        observer = None
        try:
            if not c.card_available() or getattr(c, "last_input_at", -1) >= started:
                send(c.inbox, "busy", nonce)
                return
            serial = c.edit_serial
            ticket, model = c.prepare_card(scope, key)
            if type(ticket) is not Ticket or (ticket.scope, ticket.key) != (scope, key):
                raise ValueError
            observer = Observation(model, scope)
            observer.verify()
            if not current(c) or not 0 <= clock() - started < 3:
                return
            if send(c.inbox, "ready", nonce):
                c.pending_card = Pending(nonce, started, c.channel_id, c.inbox, serial, ticket, model, observer)
                observer = None
        except _ERRORS:
            send(c.inbox, "changed", nonce)
        finally:
            if observer is not None:
                observer.close()
        return

    if len(parts) != 2 or p is None or nonce != p.nonce or command not in ("cancel", "release"):
        return
    if command == "cancel":
        discard(c)
        return
    # Detach before touching GTK. A reentrant signal or duplicate release
    # cannot consume the same request twice.
    c.pending_card = None
    try:
        p.ticket.validate(p.model)
        p.observation.verify()
        if not current(c) or p.owner != c.channel_id or p.inbox is not c.inbox or not 0 <= clock() - p.started < 3:
            status = "unavailable"
        elif p.edit != c.edit_serial or not c.card_available():
            status = "busy"
        elif c.home and not c.home.closed and c.home.model is not p.model:
            status = "changed"
        else:
            p.observation.verify()
            status = "opened" if 0 <= clock() - p.started < 3 and c.present_card(p.ticket, p.model) else "busy"
    except _ERRORS:
        status = "changed"
    finally:
        p.observation.close()
    send(p.inbox, status, nonce)
