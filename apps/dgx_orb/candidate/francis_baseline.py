"""One workspace's 30-day absence baseline, without storage or external reads.

The caller supplies a fresh Workspace.snapshot at each observation. Fingerprints
allow local comparison within one saved reading. The stored salt is public, so
these are pseudonyms, not encryption or authentication. A change of evidence
cannot establish why a task moved or whether an absence actually occurred.
"""

from datetime import date
import hashlib
import json
import re
import secrets

from francis_horizon import MAX_CASES, forecast


_SCOPE = re.compile(r"personal|default|artcraft-repairs|org-[0-9a-f]{20}")
_OPEN = ("blocked", "queued", "running", "unknown")
_OWNERS = ("", "self", "delegate")
_FORECASTS = ("blocked", "away", "waiting", "unknown", "later", "covered")
_PERIODS = ("within", "overdue", "later", "unknown")


def _require(ok, message="Invalid absence comparison."):
    if not ok:
        raise ValueError(message)


def _hex(value, length=64):
    return type(value) is str and len(value) == length and re.fullmatch("[0-9a-f]+", value) is not None


def _reading(view, start, salt):
    """Bind each record to its own evidence and its entire prerequisite graph."""
    _require(
        type(view) is dict and view.get("state") == "current",
        "Refresh this workspace. A complete current reading is required.",
    )
    scope, cases, notes = view.get("scope"), view.get("cases"), view.get("coverage", {})
    _require(type(scope) is str and _SCOPE.fullmatch(scope) and type(notes) is dict)
    _require(type(start) is date and (date.max - start).days >= 30)
    _require(type(cases) in (list, tuple) and len(cases) <= MAX_CASES)
    for case in cases:
        _require(
            type(case) is dict
            and case.get("board") == scope
            and _hex(case.get("revision"))
            and case.get("status") in (*_OPEN, "done")
            and case.get("owner") in _OWNERS
            and type(case.get("due")) is str
            and type(case.get("depends")) in (list, tuple)
        )
    # Workspace already blanks expired notes. Don't let their old owner or
    # date affect this record or a dependent if supplied in a stale reading.
    cases = [dict(c, owner="", due="") if c.get("coverage_state") == "stale" else c for c in cases]
    # Horizon also checks IDs, duplicate rows/links, link bounds and ISO dates.
    outlook = forecast(cases, days=30, absent=True, restored=(), today=start)

    def digest(domain, *facts):
        raw = json.dumps(["francis.absence.1", scope, salt, domain, *facts], separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()

    facts, parents = {}, {}
    for case in cases:
        key = case["id"]
        coverage = case.get("coverage_state", "none")
        _require(coverage in ("none", "stale", "current"))
        change = None
        if coverage == "current":
            note = notes.get(key)
            _require(
                type(note) is dict
                and _hex(note.get("change"), 24)
                and note.get("source") == case["revision"]
                and case["status"] != "done"
                and note.get("due") == case["due"]
                and note.get("owner") == case["owner"]
            )
            change = note["change"]
        parents[key] = sorted(case["depends"])
        facts[key] = digest(
            "fact", key, case["revision"], case["status"], parents[key], case["owner"], case["due"], coverage, change
        )

    def revision(key):
        # Visit cycles once. An absent prerequisite has its own ID in the
        # referring fact and a null revision until that evidence is available.
        seen, pending = set(), [key]
        while pending:
            parent = pending.pop()
            if parent not in seen:
                seen.add(parent)
                pending.extend(parents.get(parent, ()))
        return digest("revision", key, [facts.get(p) for p in sorted(seen)])

    def cohort(case):
        if "source_key" not in case:
            return digest("item", case["id"])
        # Keep only the independently salted reading. A reused ID alone
        # cannot put a new item inside an older 30-day comparison.
        return digest("source-1", case["id"], case["source_key"] or case["revision"])

    return [
        (
            case,
            dict(
                item=cohort(case),
                revision=revision(case["id"]),
                status=case["status"],
                forecast=row["state"],
                period=row["period"],
                owner=case["owner"],
            ),
        )
        for case, row in zip(cases, outlook)
    ]


SUPPORTS_CAPTURE = True
SUPPORTS_LINKS = True


def capture_day(stamp):
    _require(type(stamp) is int and 0 < stamp < 253402300800)
    try:
        return date.fromtimestamp(stamp)
    except (OverflowError, OSError, ValueError):
        raise ValueError("Check the forecast date and time.") from None


def build(view, start: date, *, captured_at=None, remember_links=False) -> dict:
    """Capture only open cases, in Workspace.open order, without any what-ifs."""
    _require(type(remember_links) is bool and (not remember_links or captured_at is not None))
    salt = secrets.token_hex(16)
    reading = _reading(view, start, salt)
    reading.sort(key=lambda pair: (pair[0]["status"] != "blocked", pair[0]["due"] or "9999-12-31"))
    rows = [row for _, row in reading if row["status"] != "done"]
    _require(rows, "Choose a workspace with open work before starting a comparison.")
    result = dict(version=1, scope=view["scope"], start=start.isoformat(), salt=salt, rows=rows)
    # Date-only API callers include historical projections. Never give those
    # an invented timestamp. The consent form binds the new version to a fresh read.
    if captured_at is not None:
        _require(
            capture_day(captured_at) == start
            and type(view.get("read_at")) in (int, float)
            and captured_at <= view["read_at"] < captured_at + 1
        )
        result.update(version=2, captured_at=captured_at)
        if remember_links:
            import francis_return_links as direct

            _, refs = direct.snapshot(reading)
            for case, row in reading:
                if row["status"] != "done":
                    row["links"] = refs[case["id"]]
            direct.validate(rows)
            result["version"] = 3
    return result


def _validate(payload):
    _require(type(payload) is dict and type(payload.get("version")) is int and payload["version"] in (1, 2, 3))
    fields = {"version", "scope", "start", "salt", "rows"}
    if payload["version"] >= 2:
        fields.add("captured_at")
    _require(
        payload.keys() == fields
        and type(payload["scope"]) is str
        and _SCOPE.fullmatch(payload["scope"])
        and _hex(payload["salt"], 32)
        and type(payload["start"]) is str
        and len(payload["start"]) == 10
        and type(payload["rows"]) is list
        and 0 < len(payload["rows"]) <= MAX_CASES
    )
    start = date.fromisoformat(payload["start"])
    _require(start.isoformat() == payload["start"])
    if payload["version"] >= 2:
        _require(capture_day(payload["captured_at"]) == start, "Check the DGX clock and time zone.")
    seen = set()
    columns = {"item", "revision", "status", "forecast", "period", "owner"}
    if payload["version"] == 3:
        columns.add("links")
    for row in payload["rows"]:
        _require(
            type(row) is dict
            and row.keys() == columns
            and _hex(row["item"])
            and row["item"] not in seen
            and _hex(row["revision"])
            and row["status"] in _OPEN
            and row["forecast"] in _FORECASTS
            and row["period"] in _PERIODS
            and row["owner"] in _OWNERS
        )
        seen.add(row["item"])
    if payload["version"] == 3:
        import francis_return_links as direct

        direct.validate(payload["rows"])
    return start


def compare_window(view, payload, today: date) -> list:
    """Reapply the latest open plans to the saved dates, in saved order.

    Status is observed. The optional plan is a projection, including after
    day 30. It cannot establish past coverage, deadlines met or absence.
    """
    start = _validate(payload)
    _require(type(today) is date and today >= start, "Check the date. The baseline is in the future.")
    _require(
        type(view) is dict and payload["scope"] == view.get("scope"),
        "Choose the original workspace to compare its records.",
    )
    if payload["version"] >= 2:
        _require(
            type(view.get("read_at")) in (int, float) and payload["captured_at"] <= view["read_at"],
            "The forecast is newer than this reading. Check the DGX clock.",
        )
    # Keep the original window fixed. Elapsed time alone is not a revision.
    reading = _reading(view, start, payload["salt"])
    current = {row["item"]: (case, row) for case, row in reading}
    # A legacy board forecast stored a salted ID, without the birth tag.
    # A matching complete evidence graph can still prove the link. Labels,
    # status, and the original date alone cannot.
    legacy = {}
    for case, row in reading:
        if "source_key" in case:
            raw = json.dumps(
                ["francis.absence.1", view["scope"], payload["salt"], "item", case["id"]], separators=(",", ":")
            )
            legacy[(hashlib.sha256(raw.encode()).hexdigest(), row["revision"])] = (case, row)
    with_links = payload["version"] == 3
    if with_links:
        import francis_return_links as direct

        known, refs = direct.snapshot(reading)
    result = []
    for saved in payload["rows"]:
        hit = current.get(saved["item"])
        if not hit and not with_links:
            hit = legacy.get((saved["item"], saved["revision"]))
        if not hit:
            result.append(dict(key=None, status="missing", changed=None, plan=None))
            continue
        case, row = hit
        plan = None
        if row["status"] != "done":
            plan = dict(
                owner=row["owner"],
                period=row["period"],
                forecast=row["forecast"],
                stale=case.get("coverage_state") == "stale",
            )
        result.append(
            dict(key=case["id"], status=row["status"], changed=row["revision"] != saved["revision"], plan=plan)
        )
        if with_links:
            result[-1]["direct"] = direct.compare(saved["links"], refs[case["id"]], known)
    return result


def compare(view, payload, today: date) -> list:
    """Keep the three-field observation contract separate from the projection."""
    return [dict(key=r["key"], status=r["status"], changed=r["changed"]) for r in compare_window(view, payload, today)]


def checked_comparison(view, data, day, *, saving=False):
    """Check current rows against the original dates. Saved history stays historical."""
    from francis_workspace import rehearse, CHANGED, require
    from francis_scenario_check import verify

    start = date.fromisoformat(data["start"])
    if saving:
        require(start == day, CHANGED)
        if data.get("version") in (2, 3):
            stamp = data.get("captured_at")
            require(
                type(stamp) is int
                and type(view.get("read_at")) in (int, float)
                and stamp <= view["read_at"] < stamp + 1,
                CHANGED,
            )
    rows = compare_window(view, data, day)
    if not view["cases"]:
        require(
            not saving and not view["items"] and not view["open"] and all(r["status"] == "missing" for r in rows),
            CHANGED,
        )
        return rows
    trial = rehearse(view, today=start)
    verify(view, trial, start)
    if saving:
        if data["version"] == 3:
            import francis_return_links as direct

            _, refs = direct.snapshot(_reading(view, start, data["salt"]))
            require(
                all(
                    r["key"] in refs and old["links"] == refs[r["key"]]
                    for r, old in zip(rows, data["rows"], strict=True)
                ),
                CHANGED,
            )
        require({r["key"] for r in rows} == {item["id"] for item in view["open"]}, CHANGED)
    for old, row in zip(data["rows"], rows, strict=True):
        if row["key"] is None:
            require(not saving and row["status"] == "missing", CHANGED)
            continue
        key = row["key"]
        current = view["items"][key]
        require(row["status"] == current["status"], CHANGED)
        if current["status"] == "done":
            require(not saving and row["plan"] is None, CHANGED)
            continue
        facts = dict(owner=current["owner"], forecast=trial[key]["state"], period=trial[key]["period"])
        require(all(row["plan"][k] == value for k, value in facts.items()), CHANGED)
        if saving:
            require(
                row["changed"] is False
                and old["status"] == row["status"]
                and all(old[k] == value for k, value in facts.items()),
                CHANGED,
            )
    return rows
