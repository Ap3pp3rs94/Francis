"""One explicit, reversible simulation per workspace. Recalculate on the day of use.

Never load a simulation into the active preview without a separate operator action.
A saved simulation cannot change coverage, board facts, memory or forecast history.
"""

from datetime import date, datetime
import json
import re
import secrets

import francis_baseline_store as files
import francis_scenario_check as check
from francis_workspace import CHANGED, MAX_CASES, _load, _unique, digest, rehearse, require

_INVALID = "The saved scenario could not be verified."
_CHANGED = "The saved scenario changed. Refresh before using it."
_STALE = "Work has changed. Start a new scenario from the current reading."
_FIELDS = {"version", "salt", "start", "work", "away", "days", "completed", "covering"}


def paths(scope):
    path = "scenario-" + digest(scope) + ".json"
    return path, "." + path + ".new"


def _storage():
    require(hasattr(files, "_publish") and hasattr(files, "_remove"), "Reopen Francis to use saved scenarios.")


def _decode(raw):
    try:
        data = json.loads(raw.decode("ascii"), object_pairs_hook=_unique)
        if not (
            type(data) is dict
            and data.keys() == _FIELDS
            and type(data["version"]) is int
            and data["version"] == 1
            and files._hash(data["work"])
            and re.fullmatch("[0-9a-f]{32}", data["salt"])
            and type(data["days"]) is int
            and data["days"] in (7, 30, 90)
            and type(data["away"]) is bool
            and date.fromisoformat(data["start"]).isoformat() == data["start"]
            and all(type(data[k]) is list for k in ("completed", "covering"))
        ):
            return None
        tags = data["completed"] + data["covering"]
        if 0 < len(tags) <= MAX_CASES and all(files._hash(k) for k in tags) and len(set(tags)) == len(tags):
            return data
    except (TypeError, ValueError, RecursionError, OverflowError):
        pass
    return None


def _tag(view, salt, key):
    row = view["items"][key]
    # A new row using a departed task's ID never inherits a saved assumption.
    return digest([salt, view["scope"], key, row.get("source_key"), row["revision"]])


def _work(view, data):
    return digest(
        [
            "preview-1",
            data["salt"],
            view["scope"],
            view["name"],
            view["key"],
            sorted(_tag(view, data["salt"], k) for k in view["items"]),
            data["start"],
            data["days"],
            data["away"],
            data["completed"],
            data["covering"],
        ]
    )


def _current(workspace, view):
    current = workspace.fresh(view)
    today = date.today()
    require(
        current["state"] == "current"
        and current["open"]
        and datetime.fromtimestamp(view["read_at"]).date() == today
        and datetime.fromtimestamp(current["read_at"]).date() == today,
        CHANGED,
    )
    return current, today


def _verified(view, day, *, days, away, completed, covering):
    require(
        type(days) is int
        and days in (7, 30, 90)
        and type(away) is bool
        and all(type(v) in (set, frozenset) for v in (completed, covering))
        and 0 < len(completed) + len(covering) <= MAX_CASES
        and all(type(k) is str and k in view["items"] for k in completed | covering),
        _INVALID,
    )
    require(
        all(view["items"][k]["local"] or view["items"][k].get("source_key") for k in completed | covering),
        "These assumptions need verifiable task creation dates.",
    )
    rows = rehearse(view, days, away, completed, day, covering=covering)
    check.verify(view, rows, day, days=days, away=away, completed=completed, covering=covering)


def read(workspace, scope, name):
    _storage()
    with files._record(workspace, scope, name, paths=paths) as (fd, path, _):
        result = files._read(fd, path)
        if result is not None:
            raw, token, _ = result
            return _decode(raw), token
    return None


def save(workspace, view, *, days, away, completed, covering):
    _storage()
    latest, day = _current(workspace, view)
    _verified(latest, day, days=days, away=away, completed=completed, covering=covering)
    scope = latest["scope"]
    salt = secrets.token_hex(16)
    data = dict(
        version=1,
        salt=salt,
        start=day.isoformat(),
        days=days,
        away=away,
        completed=sorted(_tag(latest, salt, k) for k in completed),
        covering=sorted(_tag(latest, salt, k) for k in covering),
    )
    data["work"] = _work(latest, data)
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    require(len(raw) <= files._LIMIT and _decode(raw) == data, _INVALID)
    with files._record(workspace, scope, latest["name"], paths=paths, edit=True, new=True) as (fd, path, pending):
        workspace._check_local(latest, _load(fd, scope))
        require(day == date.today(), CHANGED)
        require(files._stat(fd, path) is None, "Forget the previous scenario before saving another.")
        files._publish(fd, path, pending, raw)


def matches(view, data):
    return bool(
        data
        and view
        and view["state"] == "current"
        and view["open"]
        and data["start"] <= date.today().isoformat()
        and secrets.compare_digest(_work(view, data), data["work"])
    )


def same(view, data, *, days, away, completed, covering):
    return (
        matches(view, data)
        and days == data["days"]
        and away is data["away"]
        and completed | covering <= view["items"].keys()
        and all(
            sorted(_tag(view, data["salt"], k) for k in group) == data[name]
            for name, group in (("completed", completed), ("covering", covering))
        )
    )


def resume(workspace, view, token):
    latest, day = _current(workspace, view)
    record = read(workspace, latest["scope"], latest["name"])
    require(files._hash(token) and record and secrets.compare_digest(token, record[1]), _CHANGED)
    data = record[0]
    require(matches(latest, data), _STALE)
    ids = {_tag(latest, data["salt"], k): k for k in latest["items"]}
    require(all(t in ids for t in data["completed"] + data["covering"]), _INVALID)
    trial = dict(
        days=data["days"],
        away=data["away"],
        covering={ids[t] for t in data["covering"]},
        completed={ids[t] for t in data["completed"]},
    )
    _verified(latest, day, **trial)
    # The second check catches edits while the independent calculation ran.
    require(workspace.fresh(latest)["state"] == "current" and date.today() == day, CHANGED)
    require(read(workspace, latest["scope"], latest["name"]) == record, _CHANGED)
    return trial


def forget(workspace, scope, name, token):
    _storage()
    require(files._hash(token), _CHANGED)
    with files._record(workspace, scope, name, paths=paths, edit=True) as (fd, path, _):
        files._remove(fd, path, token)
