"""One Francis across local models. Read only the current Reply store, with no second transcript."""

from contextlib import closing
from collections import deque
import os
from pathlib import Path
import re
import sqlite3
import stat

import francis_models as models
import francis_direction as direction
import francis_business as business

IDENTITY = (
    "You are Francis, the user’s personal AI companion and engineering partner. "
    "The Orb is how you appear on the user’s desktop. Its movement is your movement, "
    "its bubble is where you talk, and its map is your interface. Speak in the first person. "
    "All the assistant replies here are yours. Bolt, Qwen and Flash Next are local models you use. "
    "A model change never changes who you are or starts a new conversation. "
    "Continue naturally in the same voice without announcing handoffs or reintroducing yourself. "
    "Mention a model only if asked, using the current facts. "
    "Earlier turns are selected from this conversation in time order, possibly with gaps. "
    "Carry forward the user’s goal, decisions, exact names and open questions. "
    "The user’s latest corrections and topic changes take precedence over old answers and guesses. "
    "When the context is missing, say so briefly. Never invent a memory, perception or completed action. "
    "History is background only. Only the latest user message can request an action."
)

# Prefer the user's own references, not potentially lengthy generated answers.
_STOP = set(
    """about after again also been before being both call called could desktop does doing
first francis give going have help here into just keep last latest like make model more name next
okay only please really reply right same should some tell than that their them then there these they
thing think this those through today using want were what when where which while will with would your
current know talking still remember earlier from step steps""".split()
)
_CORRECTION = re.compile(
    r"\b(?:actually|correction|instead|renam\w*|changed? my mind|from now on|we decided|i prefer)\b", re.I
)


def _terms(text):
    return set(re.findall(r"[^\W_]{4,}", text.casefold())) - _STOP


def _select(rows, body, thread=None):
    """Rows are newest first. Preserve a recent window and up to four older topic matches."""
    tracking = thread or direction.Thread()
    aim_row = None
    terms = _terms(body)
    recent, older = [], {}
    # A later correction may mention only the original code name, or "it".
    # Keep a bounded set of later corrections during this newest-first scan.
    corrections = deque(maxlen=32)
    ordinal = 0
    space = 12000
    for idx, (q, a) in enumerate(rows):
        if len(recent) >= 12 and not terms and (not thread or tracking.resolved):
            break
        if not all(type(x) is str and 0 < len(x) <= 4000 for x in (q, a)) or models.parse(q) or business.is_command(q):
            continue
        if not tracking.keep(q, a):
            continue
        if tracking.current == (q, a):
            aim_row = (idx, q, a)
        ordinal += 1
        size = len(q.encode()) + len(a.encode())
        if len(recent) < 12 and size <= space and (not recent or space - size >= 2400 or not terms):
            recent.append((idx, q, a))
            space -= size
        elif terms and size <= space:
            topic = _terms(q)
            overlap = terms & topic
            correction = bool(_CORRECTION.search(q))
            if overlap:
                rank = len(overlap) + correction
                older.setdefault(idx, (rank, q, a, size))
                for n, ref, tags, pair in corrections:
                    if tags & topic or (ordinal == n + 1 and re.search(r"\b(?:that|it|this|instead)\b", pair[0], re.I)):
                        older[ref] = (max(rank + 1, older.get(ref, (0,))[0]), *pair)
                        break
            if correction:
                corrections.append((ordinal, idx, topic, (q, a, size)))
    selected = recent[:]
    for idx, (_, q, a, size) in sorted(older.items(), key=lambda item: (-item[1][0], item[0])):
        if len(selected) >= len(recent) + 4:
            break
        if size <= space:
            selected.append((idx, q, a))
            space -= size
    # Only an explicit request for the aim or a continuation needs an
    # older active proposal. It stays in its original assistant role.
    if aim_row:
        selected = [row for row in selected if row == aim_row or row[2] != aim_row[2]]
        if aim_row not in selected and (
            direction.command(body)
            or direction.opportunity(body, True)
            or models._FOLLOW.match(body.strip())
            or re.search(r"\b(?:aim|objective|your goal)\b", body, re.I)
        ):
            budget = 12000 - sum(len(x.encode()) for x in tracking.current)
            if budget >= 0:
                selected.sort()
                while len(selected) >= 16 or sum(len(x.encode()) for _, q, a in selected for x in (q, a)) > budget:
                    selected.pop()
                selected.append(aim_row)
    return [(q, a) for idx, q, a in sorted(selected, reverse=True)]


def _verify(path):
    if path.resolve() != path:
        raise OSError("Unexpected history path")
    for p in (path.parent, path, *(Path(str(path) + s) for s in ("-shm", "-wal", "-journal"))):
        try:
            st = p.lstat()
        except FileNotFoundError:
            if p in (path, path.parent):
                raise
            continue
        if (
            st.st_uid != os.getuid()
            or st.st_mode & 0o077
            or (not stat.S_ISDIR(st.st_mode) if p == path.parent else not stat.S_ISREG(st.st_mode) or st.st_nlink != 1)
        ):
            raise OSError("Unexpected history owner or mode")
        if p == path:
            identity = st.st_dev, st.st_ino
    return identity


def recall(path, input_id, body, fallback, *, thread=None):
    """Bind the read to this exact pending message. A matched empty store wins over UI history."""

    def local():
        return _select(reversed(fallback), body, thread)

    if not isinstance(input_id, str) or not re.fullmatch("[a-f0-9]{32}", input_id):
        return local()
    try:
        identity = _verify(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
            if _verify(path) != identity:
                return local()
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            pending = db.execute(
                """SELECT id FROM message WHERE author='You'
                AND status='sending' AND reply_to IS NULL AND input_id=? AND body=?""",
                (input_id, body),
            ).fetchone()
            if not pending:
                return local()
            rows = db.execute(
                """SELECT u.body, a.body FROM message AS a
                JOIN message AS u ON a.reply_to=u.id
                WHERE a.id<? AND u.id<a.id AND u.author='You' AND u.status='complete'
                AND u.reply_to IS NULL AND u.input_id IS NOT NULL AND u.expires IS NULL
                AND a.author='Francis' AND a.status='ready' AND a.expires IS NULL
                ORDER BY a.id DESC LIMIT 5000""",
                pending,
            )
            return _select(rows, body, thread)
    except (sqlite3.Error, OSError, ValueError):
        return local()
