"""Read committed Reply and review records as bounded, text-free journal facts."""

from contextlib import closing
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

import francis_direction as direction

CHAT = Path.home() / ".local/share/francis/orb-desktop-bridge/candidate/runtime/conversation/messages.sqlite3"
REVIEWS = Path.home() / ".local/share/francis/operations/judgment.json"

_TOPICS = {
    "atom_refresh": "the public ATOM signup notice",
    "atom_conflict": "conflicting ATOM evidence",
    "atom_access": "ATOM signup and access",
    "atom_repeat": "repeat use of ATOM",
    "atom_cohort": "the ATOM signup funnel",
    "baseline": "the starting evidence",
    "reassess": "an alternative explanation",
}
_FACT = {"review": "I reviewed {}.", "challenge": "I reconsidered {}.", "idle": "I reviewed {} during a quiet period."}
_FORECAST = {
    "": "",
    "confirmed": "The prediction was confirmed.",
    "missed": "The prediction missed.",
    "pending": "The prediction is pending.",
    "inconclusive": "The prediction was inconclusive.",
}
_REPORT = {
    "": "",
    "supported": "You reported that the test supported the proposal.",
    "refuted": "You reported that the test refuted the proposal.",
    "unclear": "You reported that the test was unclear.",
}
_EXCLUDE = re.compile(
    r"\b(?:journal|linden quay|simulated (?:life|day|time)|life simulation|fictional (?:life|day|world))\b"
    r"|/(?:life|journal)\b|\b(?:what (?:did you do|have you done|have you been doing|did you learn)|"
    r"how (?:was|is) your day|what are you considering|what(?:'s| is) (?:in )?your diary|"
    r"(?:show me|tell me about|what(?:'s| is) in) your life|review clock)\b",
    re.I,
)
_CLOCK = re.compile(
    r"\b(?:what (?:time|date|day(?: of the week)?|date and time|time and date) (?:is it|it is|is today)|"
    r"(?:what(?:'s|s| is| are)|tell me|give me|show me|do you know) "
    r"(?:(?:the |your )?(?:(?:current|actual|real) )?(?:local )?(?:time|date|day)|today'?s date))\b",
    re.I,
)
_GOAL = re.compile(
    r"My aim is to [^\n]+\. [^\n]+\.\n\nFirst, I’d [^\n]+\. I’ll know it’s working when [^\n]+\."
    r"(?:\n\nYour correction was “[^\n]+”)?"
)
# Keep the bounded set first. SQLite can otherwise start with every NULL
# input_id in the full history index before applying the recent-row limit.
_PAIRS = """
    WITH recent AS MATERIALIZED (SELECT id,reply_to FROM message ORDER BY id DESC LIMIT 256),
    single AS (
        SELECT reply_to, min(id) AS answer FROM recent WHERE reply_to IS NOT NULL
        GROUP BY reply_to HAVING count(*)=1
    )
    SELECT u.id, u.input_id, a.id, u.body, a.body
    FROM single AS s
    CROSS JOIN message AS a ON a.id=s.answer
    CROSS JOIN message AS u ON u.id=s.reply_to
    WHERE u.author='You' AND u.status='complete' AND u.reply_to IS NULL AND u.expires IS NULL
      AND a.author='Francis' AND a.status='ready' AND a.input_id IS NULL AND a.expires IS NULL
      AND u.id IN (SELECT id FROM recent) AND u.id>0 AND a.id>u.id AND length(u.input_id)=32
      AND length(u.body) BETWEEN 1 AND 2000 AND length(a.body) BETWEEN 1 AND 4000
    ORDER BY a.id DESC
"""


_NOTICE = re.compile(
    r"The public notice listed (signup|subscription checkout|download) as closed on (\d{4}-\d\d-\d\d)\."
)


def priority(row):
    """Review contradicting evidence before other work. Ties retain source order."""
    outcome = row["outcome"]
    if _REPORT["refuted"] in outcome:
        return 0
    if _FORECAST["missed"] in outcome:
        return 1
    if _TOPICS["atom_conflict"] in row["fact"]:
        return 2
    if row["fact"] == "I proposed a goal in Reply.":
        return 3
    if outcome and outcome != _FORECAST["pending"]:
        return 4
    return 5 if _NOTICE.search(row["fact"]) else 6


def intent(row):
    """Only fixed purposes derived from typed journal facts, never proposed instructions."""
    return (
        "Reconsider the proposal you reported as refuted.",
        "Find which assumption could explain the missed forecast.",
        "Resolve conflicting evidence about ATOM access.",
        "Turn the current aim into a test with a clear success criterion.",
        "Check what the latest outcome changes.",
        "Check whether the public ATOM notice has changed.",
        "Find evidence that could change the next decision.",
    )[priority(row)]


def _key(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def _verify(path, limit):
    if path.resolve() != path:
        raise ValueError
    folder, item = path.parent.lstat(), path.lstat()
    if any(st.st_uid != os.getuid() or st.st_mode & 0o077 for st in (folder, item)):
        raise ValueError
    if not stat.S_ISDIR(folder.st_mode) or not stat.S_ISREG(item.st_mode) or item.st_nlink != 1:
        raise ValueError
    if not 0 < item.st_size <= limit:
        raise ValueError
    return folder.st_dev, folder.st_ino, item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns


class ReplyBusy(ValueError):
    """Reply has a recent rollback journal. Leave the database to its writer."""


def _snapshot(path):
    # The Reply writer uses rollback journals. Skip an in-progress commit or
    # an unsupported WAL store instead of opening or creating any sidecars.
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            info = Path(str(path) + suffix).lstat()
        except FileNotFoundError:
            continue
        # A leftover journal should not make every subsequent check look busy.
        # Both paths leave the database and all its sidecars untouched.
        if (
            suffix == "-journal"
            and stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_nlink == 1
            and not info.st_mode & 0o077
            and 0 <= time.time() - info.st_mtime <= 300
        ):
            raise ReplyBusy
        raise ValueError
    return _verify(path, 256 * 1024 * 1024)


def _replies():
    before = _snapshot(CHAT)
    rows = []
    with closing(sqlite3.connect(CHAT.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        if _snapshot(CHAT) != before or db.execute(
            "SELECT type FROM sqlite_schema WHERE name='message'"
        ).fetchone() != ("table",):
            raise ValueError
        for ident, token, answer, question, response in db.execute(_PAIRS):
            if type(ident) is not int or type(answer) is not int or not re.fullmatch("[a-f0-9]{32}", token):
                continue
            prompt = question.strip().replace("’", "'")
            if not prompt or not response.strip() or _EXCLUDE.search(prompt) or _CLOCK.search(prompt):
                continue
            if response.startswith(("On this Spark, it’s ", "On this Spark, it's ")) or _EXCLUDE.search(response):
                continue
            goal = bool(_GOAL.fullmatch(response))
            # A status echo cannot stand in for the original proposal, even
            # after enough repeats to crowd it out of the eight source rows.
            if goal and direction.command(question) == "ask":
                continue
            if prompt.startswith("/") and not (goal and prompt in ("/goal new", "/goal rethink")):
                continue
            rows.append(
                dict(
                    key=_key("reply", ident, token, answer),
                    kind="goal" if goal else "reply",
                    day="",
                    fact="I proposed a goal in Reply." if goal else "I answered a message in Reply.",
                    outcome="",
                )
            )
            if len(rows) == 8:
                break
    if _snapshot(CHAT) != before:
        raise ValueError
    return rows


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _notice(event, when):
    """Recover the fixed observation from the review, without copying other prose."""
    if event["key"] not in ("atom_access", "atom_conflict"):
        return ""
    match = re.match(
        r"ATOM’s public notice on (\d{4}-\d\d-\d\d) lists (signup|subscription checkout|download) as closed\.",
        event.get("evidence", ""),
    )
    if match and date.fromisoformat(match[1]) <= when:
        return f" The public notice listed {match[2]} as closed on {match[1]}."
    return ""


def _reviews(*, subjects=None):
    before = _verify(REVIEWS, 2_000_000)
    with os.fdopen(os.open(REVIEWS, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino) != before[2:4]:
            raise ValueError
        state = json.loads(stream.read(2_000_001), object_pairs_hook=_unique)
    if _verify(REVIEWS, 2_000_000) != before or set(state) != {"events", "serial", "paused", "last_idle"}:
        raise ValueError
    events, serial = state["events"], state["serial"]
    if (
        type(state["paused"]) is not bool
        or type(events) is not list
        or type(serial) is not int
        or not len(events) <= min(serial, 96)
    ):
        raise ValueError
    if state["paused"]:
        return []
    if state["last_idle"]:
        date.fromisoformat(state["last_idle"])
    rows = []
    for index, event in enumerate(reversed(events)):
        num, kind, day = event["id"], event["kind"], event["day"]
        snapshot, topic = event["snapshot"], event["key"]
        when = date.fromisoformat(day)
        if type(num) is not int or num != serial - index or when.isoformat() != day or when > date.today():
            raise ValueError
        if not re.fullmatch("[a-f0-9]{64}", snapshot):
            raise ValueError
        prediction, score = event["prediction"], event["scorecard"]
        if bool(prediction) != bool(score) or (prediction and prediction["key"] != topic):
            raise ValueError
        category = "a venture test" if re.fullmatch(r"venture_[1-9][0-9]{0,11}", topic) else _TOPICS[topic]
        key = _key("review", num, kind, day, topic, snapshot)
        if subjects is not None and topic not in ("baseline", "reassess"):
            # Private comparison only. Preserve the public row and its existing version hash.
            subjects[key] = _key("subject", topic)
        outcome = " ".join(filter(None, (_FORECAST[score], _REPORT[event["result"]])))
        rows.append(
            dict(
                key=key,
                kind=kind,
                day=day,
                fact=_FACT[kind].format(category) + _notice(event, when),
                outcome=outcome,
            )
        )
    return rows[:12]


def read():
    """Newest first within each source. Reply has no timestamp for cross-source ordering."""
    rows = []
    for source in (_replies, _reviews):
        try:
            rows.extend(source())
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError, sqlite3.Error):
            continue
    return rows
