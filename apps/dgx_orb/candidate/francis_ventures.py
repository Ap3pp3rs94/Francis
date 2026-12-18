"""Owner-local proposals and cumulative, manually reported experiment totals.

No publishing, outreach, sales, customer records, executable templates or network calls.
Only add() creates the database or a preview. Queries open the database read-only.
"""

from contextlib import closing, contextmanager
from html import escape
import os
from pathlib import Path
import re
import sqlite3
import stat
from unicodedata import normalize

FIELDS = ("name", "buyer", "problem", "offer", "test", "success")
INVALID = (
    "I couldn’t save that draft. Use six short plain-text fields about a buyer group, "
    "without links, identifying details, tools or instructions to contact anyone."
)
UNAVAILABLE = "I couldn’t verify the private venture files. Check the local folder before trying again."
HELP = (
    "Use /venture new [brief] to draft an offer, /venture for my next pick, "
    "/venture list [page] to browse, or /venture show ID to inspect a draft. "
    "Use /venture pause ID or /venture resume ID to change priorities. "
    "Use /venture log ID VIEWS INTERESTED for cumulative counts of distinct reviewers "
    "and how many expressed interest. Leave out personal details."
)
EMPTY = "0 private drafts. Use /venture new to prepare the first offer and test."
PAGE = 10
_DB = "ventures.sqlite3"
_ERRORS = (sqlite3.Error, OSError, ValueError, RuntimeError)

# Refuse common identifying/contact details, URLs, markup and tool syntax. The
# only inputs for observations are counts. Never accept leads or reviewer notes.
_UNSAFE = re.compile(
    r"[@<>\x60{}\\]|://|\b(?:www\.|https?:|mailto:|javascript:|data:|localhost\b|mcp__|orb_operator_)"
    r"|\b(?:\d{1,3}\.){3}\d{1,3}\b"
    r"|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b|(?:\d[ ().+-]*){7}"
    r"|\b\d{1,6} (?:[a-z]+ ){1,4}(?:road|street|drive|avenue|boulevard|lane|rd|ave|st)\b"
    r"|(?:^|\s)(?:/|~/)[\w.-]+/|\b(?:mr|mrs|ms|dr)\. +[a-z]+\b"
    r"|\b(?:ssn|password|social security|api[_ -]?key|access[_ -]?token|secret[_ -]?key|"
    r"full name|phone number|home address|ignore previous|system prompt|tool_call)\b"
    r"|\b(?:send (?:an? |the )?(?:email|message|dm)|collect (?:names|emails|addresses)|"
    r"email (?:the|each|all)|publish (?:the|this)|charge (?:the|each)|accept payments)\b",
    re.I,
)


def is_command(body):
    return isinstance(body, str) and bool(re.match(r"^\s*/venture(?=\s|$)", body, re.I))


def _clean(fields):
    if type(fields) is not dict or fields.keys() != set(FIELDS):
        return None
    result = {}
    for key in FIELDS:
        value = fields[key]
        limit = 90 if key == "name" else 320
        if type(value) is not str or not value.isprintable() or len(value) > limit:
            return None
        value = " ".join(normalize("NFKC", value).split())
        if not (2 <= len(value) <= limit and re.search("[a-zA-Z]", value)) or _UNSAFE.search(value):
            return None
        result[key] = value
    return result


def _key(value):
    return "".join(c for c in value.casefold() if c.isalnum())


def _private(path, folder=False):
    meta = path.lstat()
    valid = (
        stat.S_ISDIR(meta.st_mode) and stat.S_IMODE(meta.st_mode) == 0o700
        if folder
        else stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and not meta.st_mode & 0o077
    )
    if not valid or meta.st_uid != os.getuid() or path.resolve() != path:
        raise OSError("Unexpected owner, mode or location")
    return meta.st_dev, meta.st_ino


def _verify(path):
    _private(path.parent, True)
    for ext in ("-journal", "-wal", "-shm"):
        try:
            _private(path.with_name(path.name + ext))
        except FileNotFoundError:
            pass
    try:
        return _private(path)
    except FileNotFoundError:
        return None


_SCHEMA = """CREATE TABLE IF NOT EXISTS venture (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, buyer TEXT NOT NULL, problem TEXT NOT NULL,
    offer TEXT NOT NULL, test TEXT NOT NULL, success TEXT NOT NULL,
    name_key TEXT UNIQUE NOT NULL, concept_key TEXT UNIQUE NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0 CHECK(paused IN (0,1)),
    views INTEGER NOT NULL DEFAULT 0 CHECK(views BETWEEN 0 AND 1000000),
    interested INTEGER NOT NULL DEFAULT 0 CHECK(interested BETWEEN 0 AND views)
) STRICT"""
_LOG = """CREATE TABLE IF NOT EXISTS observation (
    id INTEGER PRIMARY KEY, venture_id INTEGER NOT NULL REFERENCES venture(id),
    views INTEGER NOT NULL, interested INTEGER NOT NULL,
    observed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(venture_id,views,interested)
) STRICT"""


@contextmanager
def _open(folder, *, write=False, create=False):
    path = Path(folder) / _DB
    identity = _verify(path)
    if identity is None:
        if not create:
            yield None
            return
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
        except FileExistsError:
            pass
        identity = _verify(path)
        if not identity:
            raise OSError("Database disappeared")
    uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        if _verify(path) != identity:
            raise OSError("Database changed")
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA foreign_keys=ON")
        if not write:
            db.execute("PRAGMA query_only=ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if create:
                db.execute(_SCHEMA)
                db.execute(_LOG)
            yield db
            if _verify(path) != identity:
                raise OSError("Database changed")


def _preview(fields):
    name, buyer, problem, offer, test, success = (escape(fields[k]) for k in FIELDS)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name} · Private offer draft</title>
<style>
body {{margin:0; color:#162623; background:#f7f6ed; font:18px/1.55 system-ui,sans-serif}}
main {{max-width:43rem; margin:auto; padding:clamp(1rem,5vw,4rem); overflow-wrap:anywhere}}
header {{font-size:.85rem; font-weight:700; letter-spacing:.09em; color:#216453}}
h1 {{font:normal clamp(2.2rem,6vw,4.2rem)/1.03 Georgia,serif; margin:.75em 0 .4em}}
h2 {{font-size:1.05rem; margin:1.5em 0 .25em}}
p {{margin:.3em 0 1em}}
section {{border-top:2px solid #216453; margin:2em 0; padding:.6em 0}}
footer {{font-size:.92rem; color:#354f46}}
</style></head><body><main>
<header>PRIVATE DRAFT · UNPUBLISHED</header>
<h1>{name}</h1><p>{buyer}</p>
<h2>The problem</h2><p>{problem}</p>
<h2>The proposed offer</h2><p>{offer}</p>
<section><h2>First test</h2><p>{test}</p>
<h2>Proposed success criterion</h2><p>{success}</p>
<h2>What to count</h2>
<p>If you decide to test this offer, count distinct people who reviewed it.
Of those, count how many explicitly asked to try it. Keep only the two totals.
Interest alone does not establish a sale.</p></section>
<footer>This private preview collects no data and accepts no orders.
The offer and test are proposals. No results are implied.</footer>
</main></body></html>"""


def _file(folder, ident):
    return Path(folder) / f"offer-{ident}.html"


def _write(path, fields):
    data = _preview(fields).encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        return _private(path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


# Rank offer tests, never commercial outcomes. Ten reviewers and one in five
# interested are a transparent triage rule, separate from a proposal's own test.
_RANK = """CASE WHEN views >= 10 AND 5 * interested >= views THEN 0
               WHEN views BETWEEN 1 AND 9 THEN 1
               WHEN views >= 10 THEN 2 ELSE 3 END"""


def _next(row):
    if row["paused"]:
        return f"Paused. Use /venture resume {row['id']} to reconsider it."
    n, count = row["views"], row["interested"]
    if n == 0:
        return "Review the preview against the buyer’s problem. Proposed test — " + row["test"]
    if n < 10:
        return "Check the signal again at 10 distinct reviewers before drawing conclusions."
    if 5 * count >= n:
        return "Estimate the time and cost of one manual pilot before considering a commitment."
    if count:
        return "Draft a narrower version of the offer and compare the two with separate counts."
    return "Recheck the buyer’s problem and revise the offer before another test."


def _counts(row):
    noun = "reviewer" if row["views"] == 1 else "reviewers"
    return f"{row['interested']} interested out of {row['views']} {noun}"


def _render(folder, row, note):
    preview = _file(folder, row["id"])
    _private(preview)
    return (
        f"{note} #{row['id']} · {row['name']}\nPrivate · Unpublished\n"
        f"Buyer — {row['buyer']}\nProblem — {row['problem']}\nOffer — {row['offer']}\n"
        f"Proposed success criterion — {row['success']}\n"
        + (f"Proposed test — {row['test']}\n" if row["views"] or row["paused"] else "")
        + f"Reported totals — {_counts(row)}. No sales recorded here.\n"
        f"Next — {_next(row)}\nPreview — {preview}\n"
        f"Use /venture log {row['id']} VIEWS INTERESTED with cumulative totals."
    )


def add(folder, fields):
    """Save a proposal and an inert HTML preview. Only the six public fields are accepted."""
    fields = _clean(fields)
    if not fields:
        return INVALID
    name = _key(fields["name"])
    concept = "|".join(_key(fields[k]) for k in ("buyer", "problem", "offer"))
    created = None
    try:
        with _open(folder, write=True, create=True) as db:
            match = db.execute(
                "SELECT * FROM venture WHERE name_key=? OR concept_key=? ORDER BY id LIMIT 1", (name, concept)
            ).fetchone()
            if match:
                return _render(folder, match, "Existing draft")
            ident = db.execute(
                "INSERT INTO venture(name,buyer,problem,offer,test,success,name_key,concept_key) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (*fields.values(), name, concept),
            ).lastrowid
            path = _file(folder, ident)
            created = _write(path, fields)
            row = db.execute("SELECT * FROM venture WHERE id=?", (ident,)).fetchone()
            return _render(folder, row, "Saved draft")
    except _ERRORS:
        if created:
            try:
                if _private(path) == created:
                    path.unlink()
            except _ERRORS:
                pass
        return UNAVAILABLE


def summary(folder):
    try:
        with _open(folder) as db:
            if db is None:
                return EMPTY
            n, paused, tested = db.execute("SELECT COUNT(*), SUM(paused), SUM(views>0) FROM venture").fetchone()
            if not n:
                return EMPTY
            noun = "draft" if n == 1 else "drafts"
            counts = f"{n} private {noun} · {n - paused} active · {paused} paused · {tested} with reported counts."
            row = db.execute(
                f"SELECT * FROM venture WHERE paused=0 ORDER BY {_RANK}, interested DESC, views DESC, id LIMIT 1"
            ).fetchone()
            if not row:
                return counts + " All paused. Use /venture list to choose a draft to resume."
            return f"{counts}\nMy pick is #{row['id']} · {row['name']} ({_counts(row)}). {_next(row)}"
    except _ERRORS:
        return UNAVAILABLE


def _list(db, page):
    n = db.execute("SELECT COUNT(*) FROM venture").fetchone()[0]
    pages = (n + PAGE - 1) // PAGE
    if not n:
        return EMPTY
    if page > pages:
        return f"Choose a page from 1 to {pages}."
    lines = [f"Private drafts · Page {page} of {pages}"]
    for row in db.execute(
        "SELECT id,name,paused,views,interested FROM venture ORDER BY id LIMIT ? OFFSET ?", (PAGE, (page - 1) * PAGE)
    ):
        status = "paused" if row["paused"] else "active"
        lines.append(f"#{row['id']} · {row['name']} · {status} · {_counts(row)}")
    return "\n".join(lines)


def reply(body, folder):
    """Handle one standalone local command. The caller routes /venture new separately."""
    if not is_command(body) or not body.isprintable() or len(body) > 2000:
        return HELP
    text = " ".join(body.casefold().split())
    if text == "/venture":
        return summary(folder)
    listing = re.fullmatch(r"/venture list(?: ([1-9][0-9]{0,8}))?", text)
    action = re.fullmatch(r"/venture (show|pause|resume|log) #?([1-9][0-9]{0,11})(?: ([0-9]{1,7}) ([0-9]{1,7}))?", text)
    if not listing and (not action or (action[1] == "log") != bool(action[3])):
        return HELP
    try:
        with _open(folder, write=bool(action and action[1] != "show")) as db:
            if db is None:
                return EMPTY
            if listing:
                return _list(db, int(listing[1] or 1))
            op, number, total, interested = action.groups()
            ident = int(number)
            row = db.execute("SELECT * FROM venture WHERE id=?", (ident,)).fetchone()
            if not row:
                return f"I couldn’t find draft #{ident}. Use /venture list."
            if op == "show":
                return _render(folder, row, "Draft")
            if op == "log":
                n, count = int(total), int(interested)
                if row["paused"]:
                    return _next(row)
                if not (row["views"] <= n <= 1_000_000 and row["interested"] <= count <= n):
                    return (
                        "Use cumulative counts up to 1,000,000. Interest cannot exceed reviews, "
                        "and totals cannot decrease. I kept the existing counts."
                    )
                if (n, count) == (row["views"], row["interested"]):
                    return f"Unchanged for #{ident} · {_counts(row)}. {_next(row)}"
                db.execute("INSERT INTO observation(venture_id,views,interested) VALUES(?,?,?)", (ident, n, count))
                db.execute("UPDATE venture SET views=?,interested=? WHERE id=?", (n, count, ident))
                note = "Recorded cumulative counts"
            else:
                db.execute("UPDATE venture SET paused=? WHERE id=?", (int(op == "pause"), ident))
                note = "Paused" if op == "pause" else "Resumed"
            row = db.execute("SELECT * FROM venture WHERE id=?", (ident,)).fetchone()
            return f"{note} for #{ident} · {_counts(row)}. {_next(row)}"
    except _ERRORS:
        return UNAVAILABLE
