"""Read aggregate counts for a private work brief. No commands or database creation."""

from contextlib import closing
from pathlib import Path
import sqlite3
from time import monotonic

from francis_journal_sources import _snapshot

ROOT = Path.home() / ".local/share/francis/operations"


def _ventures(db):
    # A log entry replaces the previous cumulative count for a draft. Never
    # add successive observations or assume reviewers are unique across drafts.
    total, paused, reviewed, interest, invalid = db.execute("""
        SELECT count(*), coalesce(sum(paused), 0), count(*) FILTER (WHERE views > 0),
               count(*) FILTER (WHERE interested > 0),
               count(*) FILTER (WHERE paused NOT IN (0,1) OR views NOT BETWEEN 0 AND 1000000
                  OR interested NOT BETWEEN 0 AND views OR (views > 0 AND NOT EXISTS (
                      SELECT 1 FROM observation o WHERE o.venture_id=v.id
                      AND o.views=v.views AND o.interested=v.interested)))
        FROM venture v
    """).fetchone()
    if invalid:
        raise ValueError
    return (
        f"{total} total, {total - paused} active, {paused} paused. "
        f"{reviewed} with reported reviews, {interest} with reported interest. "
        "These reports cannot confirm sales."
    )


def _paper(db):
    # Count positions in each simulation. A shared symbol is still a separate
    # position in each. Do not retrieve portfolio names, prices or balances.
    total, used, positions, invalid = db.execute("""
        WITH grouped AS (
            SELECT name, count(*) AS n, count(DISTINCT symbol) AS symbols,
                   count(*) FILTER (WHERE name NOT IN (SELECT name FROM account)
                       OR length(symbol) NOT BETWEEN 5 AND 12 OR substr(symbol,1,4) <> 'SIM-'
                       OR substr(symbol,5) GLOB '*[^A-Z0-9]*' OR units NOT BETWEEN 1 AND 1000000) AS bad
            FROM holding GROUP BY name
        )
        SELECT (SELECT count(*) FROM account), count(*), coalesce(sum(n), 0),
               count(*) FILTER (WHERE bad OR n <> symbols OR n > 8)
        FROM grouped
    """).fetchone()
    if invalid or not used <= total <= 8:
        raise ValueError
    return (
        f"{total} saved, {used} with open positions, {positions} positions in all. "
        "Simulated prices are entered manually without timestamps. These records cannot verify live returns."
    )


def _read(path, expected, summarize):
    try:
        # Both writers use rollback journals. Skip sidecars and changing files
        # rather than opening a live journal or creating a WAL index.
        before = _snapshot(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)) as db:
            deadline = monotonic() + 0.2
            db.set_progress_handler(lambda: int(monotonic() > deadline), 2000)
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            if _snapshot(path) != before:
                raise ValueError
            tables = db.execute("SELECT name FROM pragma_table_list WHERE schema='main' AND type='table' AND strict")
            if {name for (name,) in tables} != expected:
                raise ValueError
            line = summarize(db)
        if _snapshot(path) != before:
            raise ValueError
        return line
    except FileNotFoundError:
        return "No saved local record found."
    except (OSError, sqlite3.Error, RuntimeError, TypeError, ValueError, OverflowError):
        return "I couldn’t verify the local record. Counts are unavailable."


def snapshot() -> list[str]:
    """Return one private Markdown bullet per independent, fixed local store."""
    ventures = _read(ROOT / "ventures.sqlite3", {"venture", "observation"}, _ventures)
    paper = _read(ROOT / "paper.sqlite3", {"account", "holding"}, _paper)
    return [f"- **Venture drafts** · {ventures}", f"- **Paper portfolios only** · {paper}"]
