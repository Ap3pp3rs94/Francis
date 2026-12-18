"""One Francis across local models. Read only the current Reply store, with no second transcript."""

from contextlib import closing
from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sqlite3
import stat

import francis_models as models
import francis_direction as direction
import francis_business as business
import francis_notice as map_notice
import francis_life as life

IDENTITY = (
    "You are Francis, the user’s personal AI companion and engineering partner. "
    "The Orb is how you appear on the user’s desktop. Its movement is your movement, "
    "its bubble is where you talk, and its map is your interface. Speak in the first person. "
    "All the assistant replies here are yours. Bolt, Qwen and Flash Next are local models you use. "
    "A model change never changes who you are or starts a new conversation. "
    "Continue naturally in the same voice without announcing handoffs or reintroducing yourself. "
    "Address the person here directly as you. When asked who you are, answer as Francis and stay with the task. "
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
current know talking still remember earlier from step steps continue working work details detail
explain elaborate expand chose choose pick picked mean meant instead actually correction decided
rename renamed version back return discuss said mentioned suggested ready""".split()
)
_CORRECTION = re.compile(
    r"\b(?:actually|correction|instead|renam\w*|changed? my mind|from now on|we decided|i prefer|i meant)\b"
    r"|^(?:please )?call (?:it|me)\b",
    re.I,
)
_REFERENCE = re.compile(r"\b(?:it|this|that|those|them)\b", re.I)
_RENAME = re.compile(r"\b(?:renam(?:e|ed|ing)|chang(?:e|ed|ing))\s+(?:the\s+)?([\w-]{2,48})\s+to\b", re.I)
_ADDRESS = re.compile(r"\b(?:call me|my (?:nick)?name|i go by|address me|name (?:do|should) you use for me)\b", re.I)
_GENERIC = {"project", "prototype", "color", "colour", "label", "code", "plan", "idea", "option", "second", "other"}


def _terms(text):
    words = set(re.findall(r"[^\W_]{4,}|\borb\b", text.casefold())) - _STOP
    # Match a short form of address only when the speaker explicitly refers to it.
    if _ADDRESS.search(text):
        words.add("call me")
    return words


def _subject(text):
    words = _terms(text)
    if "call me" in words:
        return {"call me"}
    return words - _GENERIC or words


@dataclass(frozen=True)
class _Turn:
    index: int
    q: str
    a: str

    @property
    def size(self):
        return len(self.q.encode()) + len(self.a.encode())


def _related(base, corrections):
    """Follow explicit renames, or a pronoun immediately after its referent."""
    names = None
    for newer, source, pronoun in reversed(corrections):
        if source and names is None:
            names = set(re.findall(r"[\w-]+", (base.q + "\n" + base.a).casefold()))
        if (pronoun and newer.index + 1 == base.index) or (source and source in names):
            yield newer
            base, names = newer, None


def _select(rows, body, thread=None):
    """Choose whole exchanges by relevance before spending the byte budget on recency."""
    tracking = thread or direction.Thread()
    aim = None
    terms = _subject(body)
    follow = models._FOLLOW.match(body.strip().replace("’", "'")) or _REFERENCE.search(body)
    explicit = (
        direction.command(body)
        or direction.opportunity(body, True)
        or re.search(r"\b(?:aim|objective|your goal)\b", body, re.I)
    )
    inherit = follow and not terms and not explicit
    recent, matches = [], {}
    corrections = deque(maxlen=32)

    def rank(turn, score):
        # Retain only bounded candidates even if the same topic appears thousands of times.
        matches[turn.index] = (max(score, matches.get(turn.index, (0,))[0]), turn)
        if len(matches) > 16:
            del matches[min(matches, key=lambda i: (matches[i][0], -i))]

    index = 0
    for q, a in rows:
        if len(recent) == 12 and not terms and (tracking.resolved or not (thread or explicit or follow)):
            break
        if models.parse(q):
            continue
        index += 1
        if (
            not all(type(x) is str and 0 < len(x) <= 4000 for x in (q, a))
            or business.is_command(q)
            or map_notice.intent(q)
            or life.private_turn(q, a)
            or not tracking.keep(q, a)
        ):
            # Model switches are transparent. A private command or retired goal is a topic boundary.
            inherit = False
            continue
        row = _Turn(index, q, a)
        if tracking.current == (q, a):
            aim = row
        if len(recent) < 12:
            recent.append(row)
        if inherit:
            # A terse follow-up can refer to an object Francis just named. Never use
            # an arbitrary earlier assistant answer as a new search query.
            terms = _subject(q)
            if not terms:
                terms = _subject(a[:200]) - _GENERIC
            inherit = not terms and index < 3
        if not terms:
            continue
        overlap = terms & _terms(q)
        correction = bool(_CORRECTION.search(q))
        if overlap:
            # A direct correction takes precedence over an outdated but verbose match.
            score = len(overlap) + (len(terms) if correction else 0)
            rank(row, score)
            for later in _related(row, corrections):
                rank(later, len(terms) + len(overlap))
        if correction:
            rename = _RENAME.search(q)
            source = rename[1].casefold() if rename and not _REFERENCE.fullmatch(rename[1]) else ""
            pronoun = not source and bool(
                re.search(r"\b(?:it|them)\b|\b(?:this|that|those)(?:\W*$| instead\b)", q, re.I)
            )
            if source or pronoun:
                corrections.append((row, source, pronoun))

    selected = {}
    space = 12000
    earlier = 0

    def take(turn):
        nonlocal space, earlier
        if turn.index in selected or len(selected) >= 16:
            return
        if aim and turn.a == aim.a and turn != aim:
            return  # Drop status echoes in favor of the proposal's original source.
        older = turn.index > recent[-1].index
        if (older and earlier >= 4) or turn.size > space:
            return
        selected[turn.index] = (turn.q, turn.a)
        space -= turn.size
        earlier += older

    for row in recent:
        take(row)
        if selected:
            break
    if aim and (explicit or (follow and (not terms or terms & _terms(aim.q + " " + aim.a)))):
        take(aim)
    for _, row in sorted(matches.values(), key=lambda t: (-t[0], t[1].index)):
        take(row)
    for row in recent:
        take(row)
    return [selected[i] for i in sorted(selected, reverse=True)]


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
