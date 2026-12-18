"""Offline, manually priced simulations. Only an exact human /paper command changes state."""

from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import stat

_HEADER = "Paper simulation only. No real money or market data.\n"
_HELP = """Use invented SIM- symbols and your own hypothetical prices. Try these one at a time.

/paper new demo 1000
/paper fund demo 50
/paper buy demo SIM-RED 4 25 1
/paper mark demo SIM-RED 28
/paper sell demo SIM-RED 2 28 1
/paper show demo
/paper compare

Buy and sell take a name, symbol, whole units, price per unit and optional total fee. Use dollars with up to two decimals. Each fill or mark sets that simulation’s price. Up to eight portfolios with eight open positions each. Simulation results do not predict returns."""
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,15}")
_SYMBOL = re.compile(r"SIM-[A-Z0-9]{1,8}")
_AMOUNT = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,2})?")
_MAX_UNITS = 1_000_000
_MAX_CENTS = 10**17
_LIMIT = 8
_COUNTS = {"new": (1,), "fund": (1,), "buy": (3, 4), "sell": (3, 4), "mark": (2,), "show": (0,)}


class Rejected(Exception):
    """A local input or guard failure, with no committed change."""


def is_command(body):
    return isinstance(body, str) and (
        body == "/paper" or body.startswith("/paper") and len(body) > 6 and body[6].isspace()
    )


def _money(text, allow_zero=False):
    if not _AMOUNT.fullmatch(text):
        raise Rejected("Enter a dollar amount without commas, up to 999999999.99 with at most two decimals.")
    whole, _, fraction = text.partition(".")
    n = int(whole) * 100 + int(fraction.ljust(2, "0"))
    if not allow_zero and n == 0:
        raise Rejected("Use a positive amount.")
    return n


def _parse(body):
    if not body.isascii() or not body.isprintable() or len(body) > 128:
        raise Rejected("Send one complete command on one line.")
    if body in ("/paper", "/paper help"):
        return "help", "", ()
    if body == "/paper compare":
        return "compare", "", ()
    parts = body.split(" ")
    if len(parts) < 3 or len(parts) - 3 not in _COUNTS.get(parts[1], ()):
        raise Rejected("I didn’t recognize that command.")
    _, action, name, *args = parts
    if not _NAME.fullmatch(name):
        raise Rejected("Start a name with a letter. Use up to 16 letters, numbers, underscores or hyphens.")
    if action in ("new", "fund"):
        values = (_money(args[0]),)
    elif action == "show":
        values = ()
    else:
        symbol = args[0].upper()
        if not _SYMBOL.fullmatch(symbol):
            raise Rejected("Use an invented symbol like SIM-RED with 1–8 letters or digits after SIM-.")
        if action == "mark":
            values = (symbol, _money(args[1], allow_zero=True))
        else:
            if not re.fullmatch(r"[1-9][0-9]{0,6}", args[1]) or int(args[1]) > _MAX_UNITS:
                raise Rejected("Use 1 to 1,000,000 whole units.")
            fee = _money(args[3], allow_zero=True) if len(args) == 4 else 0
            values = (symbol, int(args[1]), _money(args[2]), fee)
    return action, name.lower(), values


def _verify(path):
    if path.resolve() != path:
        raise OSError("Unexpected simulation location")
    folder = path.parent.lstat()
    if not stat.S_ISDIR(folder.st_mode) or folder.st_uid != os.getuid() or folder.st_mode & 0o077:
        raise OSError("Private folder required")
    identity = None
    for suffix in ("", "-journal", "-shm", "-wal"):
        try:
            st = Path(str(path) + suffix).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1 or st.st_mode & 0o077:
            raise OSError("Private simulation files required")
        if not suffix:
            identity = st.st_dev, st.st_ino
    return identity


def _usd(n):
    return ("-" if n < 0 else "") + f"${abs(n) // 100:,}.{abs(n) % 100:02d}"


def _load(db, name):
    row = db.execute("SELECT cash, funded, fees FROM account WHERE name=?", (name,)).fetchone()
    if row is None:
        raise Rejected("I couldn’t find that simulation. Use /paper compare to see the names.")
    holdings = {
        s: (q, p, b)
        for s, q, p, b in db.execute(
            "SELECT symbol, units, price, basis FROM holding WHERE name=? ORDER BY symbol LIMIT 9", (name,)
        )
    }
    return (*row, holdings)


def _totals(cash, funded, fees, holdings):
    value = cash + sum(q * p for q, p, b in holdings.values())
    unrealized = sum(q * p - b for q, p, b in holdings.values())
    return value, value - funded, unrealized


def _report(name, cash, funded, fees, holdings):
    value, pnl, unrealized = _totals(cash, funded, fees, holdings)
    rows = [
        f"{name} · value {_usd(value)} · net P&L {_usd(pnl)}",
        f"Cash {_usd(cash)} · funded {_usd(funded)} · fees {_usd(fees)}",
        f"Realized {_usd(pnl - unrealized)} · unrealized {_usd(unrealized)}",
    ]
    rows.extend(
        f"{s} · {q:,} units × {_usd(p)} = {_usd(q * p)} · open P&L {_usd(q * p - b)}"
        for s, (q, p, b) in sorted(holdings.items())
    )
    return "\n".join(rows)


def _compare(db):
    rows = []
    for (name,) in db.execute("SELECT name FROM account ORDER BY name LIMIT 9"):
        cash, funded, fees, holdings = _load(db, name)
        value, pnl, _ = _totals(cash, funded, fees, holdings)
        rows.append(f"{name} · funded {_usd(funded)} · value {_usd(value)} · net P&L {_usd(pnl)}")
    return "\n".join(
        rows + ["P&L includes fees and excludes deposits. Each simulation uses its own last entered prices."]
    )


def _change(action, args, cash, funded, fees, holdings):
    if action == "fund":
        (amount,) = args
        return cash + amount, funded + amount, fees, f"Added {_usd(amount)} in simulated cash."
    symbol = args[0]
    units, _, basis = holdings.get(symbol, (0, 0, 0))
    if action == "mark":
        if not units:
            raise Rejected("That simulation has no units of this symbol.")
        holdings[symbol] = units, args[1], basis
        return cash, funded, fees, f"Set {symbol} to {_usd(args[1])} per unit."
    _, qty, price, fee = args
    if action == "buy":
        if not units and len(holdings) >= _LIMIT:
            raise Rejected("Each simulation can hold up to eight different symbols.")
        if units + qty > _MAX_UNITS:
            raise Rejected("A holding can have at most 1,000,000 units.")
        cost = qty * price + fee
        cash -= cost
        holdings[symbol] = units + qty, price, basis + cost
        verb = "Bought"
    else:
        if qty > units:
            raise Rejected("That exceeds the simulated holding. Short sales are unavailable.")
        cash += qty * price - fee
        if units == qty:
            del holdings[symbol]
        else:
            # Allocate average cost in cents, rounding the sold portion half up.
            allocated = (basis * qty + units // 2) // units
            holdings[symbol] = units - qty, price, basis - allocated
        verb = "Sold"
    if cash < 0:
        raise Rejected("There isn’t enough simulated cash to cover that amount including fees.")
    note = f"{verb} {qty:,} {symbol} at {_usd(price)} per unit with a {_usd(fee)} fee."
    return cash, funded, fees + fee, note


def _apply(db, action, name, args):
    if action == "compare":
        return _compare(db)
    if action == "new":
        if db.execute("SELECT 1 FROM account WHERE name=?", (name,)).fetchone():
            raise Rejected("That name already exists. Use /paper show with its name.")
        if db.execute("SELECT count(*) FROM account").fetchone()[0] >= _LIMIT:
            raise Rejected("There are already eight simulations.")
        cash = funded = args[0]
        fees, holdings = 0, {}
        db.execute("INSERT INTO account VALUES (?,?,?,?)", (name, cash, funded, fees))
        note = "Created a simulated portfolio."
    else:
        cash, funded, fees, holdings = _load(db, name)
        if action == "show":
            return _report(name, cash, funded, fees, holdings)
        cash, funded, fees, note = _change(action, args, cash, funded, fees, holdings)
        if max(cash, funded, fees, _totals(cash, funded, fees, holdings)[0]) > _MAX_CENTS:
            raise Rejected("That exceeds the simulation limit.")
        db.execute("UPDATE account SET cash=?, funded=?, fees=? WHERE name=?", (cash, funded, fees, name))
        if action != "fund":
            symbol = args[0]
            db.execute("DELETE FROM holding WHERE name=? AND symbol=?", (name, symbol))
            if symbol in holdings:
                db.execute("INSERT INTO holding VALUES (?,?,?,?,?)", (name, symbol, *holdings[symbol]))
    return note + "\n" + _report(name, cash, funded, fees, holdings)


def _run(path, action, name, args):
    identity = _verify(path)
    if identity is None:
        if action != "new":
            raise Rejected("No simulations yet. Try /paper new demo 1000.")
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        os.close(fd)
        identity = _verify(path)
    write = action not in ("show", "compare")
    mode = "rw" if write else "ro"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=0.3)) as db:
        if identity is None or _verify(path) != identity:
            raise OSError("Simulation changed")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if action == "new":
                db.execute("""CREATE TABLE IF NOT EXISTS account(
                    name TEXT PRIMARY KEY, cash INTEGER NOT NULL CHECK(cash>=0),
                    funded INTEGER NOT NULL CHECK(funded>0), fees INTEGER NOT NULL CHECK(fees>=0)) STRICT""")
                db.execute("""CREATE TABLE IF NOT EXISTS holding(
                    name TEXT NOT NULL REFERENCES account(name), symbol TEXT NOT NULL,
                    units INTEGER NOT NULL CHECK(units BETWEEN 1 AND 1000000),
                    price INTEGER NOT NULL CHECK(price>=0), basis INTEGER NOT NULL CHECK(basis>=0),
                    PRIMARY KEY(name, symbol)) STRICT""")
            result = _apply(db, action, name, args)
            if len(_HEADER + result) > 1800 or _verify(path) != identity:
                raise OSError("Simulation could not be verified")
        return result


def reply(body, folder):
    if not is_command(body):
        return None
    try:
        action, name, args = _parse(body)
        if action == "help":
            return _HEADER + _HELP
        return _HEADER + _run(Path(folder).absolute() / "paper.sqlite3", action, name, args)
    except Rejected as exc:
        return _HEADER + "No change. " + str(exc) + " Type /paper for examples."
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError, RuntimeError):
        return _HEADER + "I couldn’t verify the local simulation. Check /paper compare before trying again."
