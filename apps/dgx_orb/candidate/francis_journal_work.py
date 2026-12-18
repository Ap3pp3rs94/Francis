"""Rehearse bounded checks, compare real evidence and produce an owner-only brief."""

from datetime import date, datetime
import hashlib
import os
import re
import sqlite3
import tempfile
import time

import francis_archive as archive
import francis_atom_check as atom
import francis_goal_work as goals
import francis_inquiry as inquiry
import francis_judgment as judgment
import francis_life_state as state
import francis_predictions as forecasts
import francis_work_snapshot as desk
from francis_warm import STOP

_ERRORS = (*state._ERRORS, RuntimeError, sqlite3.Error)
_NOTICE = re.compile(
    r"The public notice listed (signup|subscription checkout|download) as closed on (\d{4}-\d\d-\d\d)\."
)
_PUBLIC_GAP = 86400
_FIELDS = {"signup": "signup", "subscription checkout": "checkout", "download": "download"}


def _note(data, source):
    key = state.version(source)
    return next((note for note in reversed(data["history"]) if note["source"] == key), None)


def pending(data):
    """Only a retained review can lead to work. Never parse generated text as instructions."""
    if not data or not data["work_enabled"] or data["paused_at"] or STOP.exists():
        return None
    for row in state._distinct(state.sources.read()):
        note = _note(data, row)
        if not note or "work" in note or row["kind"] == "reply":
            continue
        if row["kind"] == "goal" and not goals.worksheet(row):
            continue
        if _NOTICE.search(row["fact"]) and data["last_public"] and time.time() - data["last_public"] < _PUBLIC_GAP:
            continue
        return row
    return None


def _rehearse(row):
    if notice := _NOTICE.search(row["fact"]):
        return (
            "atom-access",
            "Read the public ATOM homepage and compare it with the dated notice.",
            f"If the notice is unchanged, it will still list {notice[1]} as closed.",
            "A matching notice supports continuity. A different or missing statement requires a new access check. Neither explains the cause.",
        )
    if row["kind"] == "goal":
        return (
            "goal",
            "Check the current Reply aim and prepare a trial worksheet.",
            "The proposal should still be active and include a first experiment and a success test.",
            "If the aim changed, was withdrawn or has no test, stop before creating a worksheet.",
        )
    return (
        "review",
        "Recheck the saved review against current local evidence.",
        "A matching source can support the next test. A forecast needs an independent follow-up.",
        "A new sample can support or contradict a prediction. Without it, leave the question open.",
    )


def _access(row):
    notice = _NOTICE.search(row["fact"])
    result = atom.observe_access()
    status = result["status"]
    if not judgment.business._valid_status(status) or any(
        type(result[k]) is not bool for k in ("maintenance", "error")
    ):
        raise ValueError
    signs = [label for key, label in (("maintenance", "maintenance"), ("error", "service error")) if result[key]]
    observed = (
        "The homepage still lists " + notice[1] + " as closed."
        if status[_FIELDS[notice[1]]] == "closed"
        else "The homepage did not confirm the previous closure."
    )
    observed += (
        " Matched text about " + " and ".join(signs) + "."
        if signs
        else " No explicit maintenance or service-error notice matched."
    )
    verdict = (
        "The closure notice matched. Its cause is unresolved."
        if status[_FIELDS[notice[1]]] == "closed"
        else "Inconclusive. Changed wording cannot establish whether access works."
    )
    next_step = (
        "Check the published incident window against the intended launch plan."
        if signs
        else "Confirm which access route is intended before testing signup with a test account."
    )
    lines = [
        "## Access review",
        "",
        "[Public ATOM homepage](https://buildwithatom.com/)",
        "",
        "| Step | Stated on the homepage |",
        "| --- | --- |",
    ]
    for key, name in (("signup", "Public signup"), ("checkout", "Checkout"), ("download", "Account-linked downloads")):
        lines.append(f"| {name} | " + ("Closed or unavailable" if status[key] == "closed" else "Unconfirmed") + " |")
    lines += [
        "",
        "Only public homepage text was checked. No account, signup form, checkout or download was tested.",
        "",
        "## Decision to make",
        "",
        "- **If access is intentionally restricted**, keep the primary action consistent with that restriction. State who can enter and how visitors can get an update.",
        "- **If signup should be open**, compare the published notice with the approved release configuration. A successful test requires a separate test account and an actual confirmation.",
        "- **If the plan is unclear**, hold any announcement that signup works.",
        "",
    ]
    if status["signup"] == "closed":
        lines += [
            "## Suggested homepage copy for an intentional closure",
            "",
            "Public signup isn’t open yet. We’ll update this page when registration opens.",
            "",
        ]
    return observed, verdict, next_step, lines


def _local(row):
    if row["kind"] == "goal":
        lines = goals.worksheet(row)
        if not lines:
            raise ValueError
        return (
            "The retained aim includes a first step and a success test.",
            "The trial is defined. Its outcome remains unverified.",
            "Record the first observable result against the criterion in the worksheet.",
            lines,
        )
    # Match the opaque source identity before using any local business records.
    event = next(
        (
            r
            for r in judgment._load()["events"]
            if state.sources._key("review", r["id"], r["kind"], r["day"], r["key"], r["snapshot"]) == row["key"]
        ),
        None,
    )
    if not event:
        raise ValueError
    today = date.today()
    root = judgment.business.ROOT
    finding = next((f for f in inquiry.collect(root, today=today) if f.key == event["key"]), None)
    lines = ["## Local evidence", ""]
    if event["scorecard"] == "pending":
        result, why = forecasts.evaluate(root, event["prediction"], today=today)
        observed = "Local forecast comparison · " + result + "."
        verdict = {
            "confirmed": "The follow-up supports the forecast.",
            "missed": "The follow-up contradicted the forecast.",
            "pending": "No qualifying follow-up yet.",
            "inconclusive": "No conclusive comparison is available.",
        }[result]
        lines += [why, ""]
    elif finding:
        observed = "The current local records still identify the same subject."
        verdict = "The subject still warrants review. The proposed test has no new verified result."
    else:
        observed = "The earlier subject was absent from the current shortlist."
        verdict = "This does not establish whether the issue was resolved."
    if finding:
        lines += [
            finding.evidence,
            "",
            "## A competing explanation",
            "",
            finding.alternative,
            "",
            "## Proposed test",
            "",
            finding.test,
            "",
            "## What would change the decision",
            "",
            finding.reversal,
        ]
    else:
        lines += ["Review the latest records before carrying the previous priority forward."]
    return observed, verdict, "Revisit the decision when independent evidence arrives.", lines


def _save(work, kind, raw):
    """Publish complete bytes without replacing an existing file."""
    folder = state.ROOT / "work"
    folder.mkdir(mode=0o700, exist_ok=True)
    state._check(folder.lstat(), True)
    digest = hashlib.sha256(raw).hexdigest()
    name = f"{kind}-{digest[:16]}.md"
    dest = folder / name
    if not 0 < len(raw) <= 32768:
        raise ValueError
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
        tmp = out.name
        try:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
            os.link(tmp, dest)
        finally:
            os.unlink(tmp)
    saved = dict(work, status="saved", artifact=name, digest=digest)
    if state.work_file(saved) != dest:
        raise ValueError
    return saved


def _guard(data, ticket, row):
    if data["turn"] != ticket or data["paused_at"] or not data["work_enabled"] or STOP.exists():
        raise ValueError
    note = _note(data, row)
    if not note or row not in state.sources.read() or not state.current(data):
        raise ValueError
    return note


def run(row):
    """Each step rechecks owner control and the record. Never dispatch model-supplied actions."""
    ticket = None
    try:
        kind, plan, expected, alternative = _rehearse(row)
        pid = os.getpid()
        now = time.time()
        with state.edit() as data:
            if state.current(data) or pending(data) != row:
                return False
            ticket = data["turn"] = dict(
                pid=pid, start=state._started(pid), at=now, phase="rehearsing", engine="", source=state.version(row)
            )
            note = _note(data, row)
            note["work"] = dict(
                status="planned",
                plan=plan,
                expected=expected,
                observed="",
                verdict="",
                next="",
                when=state.clock.stamp(now),
                artifact="",
                digest="",
            )
            data["slot"] = state.clock.slot(data["start"], now)
        with state.edit() as data:
            note = _guard(data, ticket, row)
            if kind == "atom-access":
                data["last_public"] = time.time()
            note["work"]["status"] = "checking"
            ticket = data["turn"] = dict(ticket, phase="checking")
        observed, verdict, next_step, lines = _access(row) if kind == "atom-access" else _local(row)
        with state.edit() as data:
            note = _guard(data, ticket, row)
            ticket = data["turn"] = dict(ticket, phase="verifying")
        snapshot = desk.snapshot()
        if kind == "goal" and goals.worksheet(row) != lines:
            raise ValueError
        with state.edit() as data:
            note = _guard(data, ticket, row)
            note["work"].update(status="verified", observed=observed, verdict=verdict, next=next_step)
            ticket = data["turn"] = dict(ticket, phase="writing")
        title = {"atom-access": "ATOM access decision", "goal": "First experiment", "review": "Evidence review"}[kind]
        report = [
            f"# {title}",
            "",
            datetime.now().astimezone().strftime("%B %d, %Y · %H:%M:%S %Z · Private"),
            "",
            "## Starting record",
            "",
            row["fact"],
            row["outcome"],
            "",
            "## Before the check",
            "",
            expected,
            "",
            alternative,
            "",
            "## What I checked",
            "",
            plan,
            "",
            observed,
            "",
            verdict,
            "",
            "## Suggested next step",
            "",
            next_step,
            "",
            *lines,
            "",
            "## Other local records",
            "",
            *snapshot,
            "",
        ]
        with state.edit() as data:
            note = _guard(data, ticket, row)
            saved = note["work"] = _save(note["work"], kind, "\n".join(report).encode())
            copying = (state.ROOT / "archive.json").is_file()
            if copying:
                ticket = data["turn"] = dict(ticket, phase="archiving")
            else:
                data["turn"] = None
        if copying:
            archive.store(saved)
            with state.edit() as data:
                if data["turn"] == ticket:
                    data["turn"] = None
        ticket = None
        return True
    except _ERRORS:
        return False
    finally:
        if ticket:
            try:
                with state.edit() as data:
                    if data["turn"] == ticket:
                        note = _note(data, row)
                        if note and "work" in note and note["work"]["status"] != "saved":
                            note["work"].update(
                                status="incomplete", next="Check interrupted or unverifiable. No saved file confirmed."
                            )
                        data["turn"] = None
            except _ERRORS:
                pass
