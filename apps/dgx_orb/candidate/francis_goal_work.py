"""Prepare a private trial worksheet from the current, retained Reply proposal."""

from contextlib import closing
import html
import json
import re
import sqlite3

import francis_direction as direction
import francis_journal_sources as sources


_PROPOSAL = re.compile(
    r"My aim is to (?P<aim>[^\n]{4,220}?)\. (?P<reason>[^\n]{4,220})\.\n\n"
    r"First, I’d (?P<first>[^\n]{4,220})\. I’ll know it’s working when (?P<success>[^\n]{4,220})\."
    r"(?:\n\nYour correction was “(?P<constraint>[^\n]{1,700})”)?"
)
_LINK = re.compile(r"(?i)://|\b(?:https?|mailto|data|javascript|file|tel):|\b(?:[\w-]+\.)+[a-z]{2,}\b|\S+@\S+")


def _active(db, key):
    thread = direction.Thread()
    for ident, token, answer, question, response in db.execute(sources._PAIRS):
        if (
            type(ident) is not int
            or type(answer) is not int
            or not re.fullmatch("[a-f0-9]{32}", token)
            or type(question) is not str
            or type(response) is not str
        ):
            return None
        keep = thread.keep(question, response)
        command = direction.command(question)
        if command in ("done", "clear"):
            return None
        if not keep or thread.current != (question, response) or command == "ask":
            # A status echo can identify an earlier original, never stand in for a deleted one.
            continue
        prompt = question.strip().replace("’", "'")
        if (
            key != sources._key("reply", ident, token, answer)
            or sources._EXCLUDE.search(prompt)
            or sources._CLOCK.search(prompt)
            or sources._EXCLUDE.search(response)
            or (prompt.startswith("/") and prompt not in ("/goal new", "/goal rethink"))
        ):
            return None
        return question, response
    return None


def _resolve(key):
    path = sources.CHAT
    before = sources._snapshot(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        if sources._snapshot(path) != before or db.execute(
            "SELECT type FROM sqlite_schema WHERE name='message'"
        ).fetchone() != ("table",):
            return None
        current = _active(db, key)
    return current if sources._snapshot(path) == before else None


def _plain(text):
    return re.sub(r"([\\`*_{}\[\]()#!|~])", r"\\\1", html.escape(text, quote=False))


def worksheet(row):
    """Return Markdown lines only. The caller owns any subsequent private file write."""
    try:
        if not isinstance(row, dict) or row.get("kind") != "goal" or not re.fullmatch("[0-9a-f]{64}", row["key"]):
            return []
        current = _resolve(row["key"])
        if current is None:
            return []
        question, response = current
        match = _PROPOSAL.fullmatch(response)
        if not match or _LINK.search(response):
            return []
        fields = match.groupdict()
        constraint = fields.pop("constraint")
        # The only user-supplied text retained is a correction appearing verbatim in
        # the accepted proposal. Re-rendering also rejects malformed fields and suffixes.
        if direction.render(json.dumps(fields), correction=question) != response:
            return []
        if question.strip().rstrip(".?!").casefold() in " ".join(fields.values()).casefold():
            return []
        fields = {name: _plain(value) for name, value in fields.items()}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError, sqlite3.Error):
        return []
    lines = [
        "## First-step worksheet",
        "",
        f"**Proposed goal** · {fields['aim']}.",
        f"**Rationale to check** · {fields['reason']}.",
        "Treat any numbers in the proposal as targets or assumptions until measured.",
        "",
        "### Private comparison",
        "",
        f"**Proposed first step** · {fields['first']}.",
        "**Constraint** · Use one private example. Leave live systems unchanged and send nothing.",
    ]
    if constraint:
        lines.append(f"**Recorded correction** · “{_plain(constraint)}”")
    lines.extend(
        [
            "",
            "- [ ] Describe a representative example and record how it works today.",
            "- [ ] Draft the proposed change against the same example. Hold other conditions fixed.",
            "- [ ] Record what changed and any evidence against the proposal.",
            "",
            "| Same example | Current approach | Private trial |",
            "| --- | --- | --- |",
            "| Input and conditions | ___ | ___ |",
            "| Observed behavior | ___ | ___ |",
            "| Evidence for the acceptance test | ___ | ___ |",
            "",
            "### Acceptance test",
            "",
            f"Pass only if the comparison shows that {fields['success']} and all constraints hold.",
            "Reject a change that breaks a constraint. Leave the result open if evidence is missing or mixed.",
            "",
            "**Result** · Unverified. This worksheet contains no trial measurements.",
        ]
    )
    return lines
