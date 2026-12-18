"""Single read-only analysis job. Receives anonymous graph facts through stdin."""

import json
import os
import resource
import sys
from datetime import date

MAX_BYTES = 524288


def specialist(facts, selected, today):
    from francis_horizon import forecast

    projection = forecast(facts, days=30, absent=True, today=today)
    base = {r["id"]: r for r in projection}
    outcome = base[selected]
    # Which FOLLOW-UPS lose their last recorded prerequisite if this gets done?
    # Even a ready follow-up may have no date, no owner, or a blocker of its own.
    trial = forecast(facts, days=30, absent=True, restored=[selected], today=today)
    after = {r["id"]: r for r in trial}
    immediate = []
    pending = {}
    ownership = dict(self=[], delegate=[], unknown=[], undated=[])
    for item in facts:
        child = item["id"]
        if (
            child == selected
            or selected not in item["depends"]
            or outcome["state"] == "done"
            or item["status"] not in ("running", "queued")
        ):
            continue
        waiting = sorted(p for p in item["depends"] if after[p]["state"] not in ("done", "restored"))
        if waiting:
            pending[child] = waiting
        else:
            immediate.append(child)
            ownership[item["owner"] or "unknown"].append(child)
            if not item["due"]:
                ownership["undated"].append(child)
    return dict(
        baseline=outcome["state"],
        period=outcome["period"],
        decisive_path=outcome["path"],
        released=sorted(immediate),
        waiting=pending,
        coverage={k: sorted(v) for k, v in ownership.items()},
    )


def reviewer(facts, selected, today, forecast):
    from francis_countercheck import countercheck

    by_id = {r["id"]: r for r in facts}
    check = countercheck(by_id[selected], facts, forecast, today=today)
    # No specialist output enters this process. Work backwards from the
    # recorded open edges independently of the forecast calculation.
    unfinished = {k for k, row in by_id.items() if row["status"] != "done"}
    parents = {
        k: set(row["depends"]) & unfinished
        for k, row in by_id.items()
        if row["status"] in ("running", "queued") and k != selected
    }
    ready = sorted(k for k, open_set in parents.items() if open_set == {selected})
    pending = {
        k: sorted(open_set - {selected})
        for k, open_set in parents.items()
        if selected in open_set and len(open_set) > 1
    }
    groups = {
        label: [k for k in ready if by_id[k]["owner"] == owner]
        for label, owner in (("unknown", ""), ("delegate", "delegate"), ("self", "self"))
    }
    groups["undated"] = [k for k in ready if not by_id[k]["due"]]
    return dict(check=check, released=ready, waiting=pending, coverage=groups)


def preview_projection(rows, selected, today, choice):
    """Run the scenario independently of the other process, with no user text."""
    from francis_horizon import forecast

    done, backups = choice["done"], set(choice["backups"])

    def project(completed, covering):
        trial = [dict(r, owner="delegate") if r["id"] in covering else r for r in rows] if covering else rows
        results = forecast(trial, days=choice["days"], absent=choice["away"], restored=completed, today=today)
        return next(r for r in results if r["id"] == selected)

    before = project([], set())
    full = project(done, backups)
    return dict(
        state=full["state"],
        period=full["period"],
        path=full["path"],
        prior=before["state"],
        no_backups=project(done, set())["state"] if done else before["state"],
        no_completions=project([], backups)["state"] if backups else before["state"],
    )


def execute(data):
    stamp = data["envelope"]
    role = stamp["receiver_role"]
    if (
        stamp["authority_claim"] is not False
        or stamp["handoff_receipt_required"] is not True
        or stamp["requested_action"] != {"specialist": "analyze_context", "reviewer": "verify_evidence"}[role]
    ):
        raise ValueError
    args = (data["facts"], data["selected"], date.fromisoformat(data["day"]))
    result = specialist(*args) if role == "specialist" else reviewer(*args, data["baseline"])
    if "marks" in data:
        if "preview" in data:
            raise ValueError
        if role == "specialist":
            from francis_horizon import check_marks
        else:
            from francis_countercheck import check_marks
        result["marks"] = check_marks(data["marks"])
    if "preview" in data:
        if role == "specialist":
            result["preview"] = preview_projection(*args, data["preview"])
        else:
            from francis_countercheck import preview_check

            result["preview"] = preview_check(*args, data["preview"])
    if "compare" in data:
        if data["compare"] is not True or "marks" in data:
            raise ValueError
        if role == "specialist":
            from francis_horizon import unlock_trial as compare
        else:
            from francis_countercheck import unlock_check as compare
        result["comparison"] = compare(args[0], args[1], data.get("preview", {}).get("done", []))
    return dict(
        receipt_for=stamp["message_id"],
        trace=stamp["swarm_trace_id"],
        evidence=stamp["evidence_refs"],
        role=role,
        result=result,
        authority_claim=False,
        rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (96 << 20, 96 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (1, 1))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (24, 24))
    if not sys.flags.isolated or not sys.flags.no_site or os.getcwd() != "/job":
        sys.exit(1)
    sys.path.insert(0, "/job")
    raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        sys.exit(1)
    encoded = json.dumps(execute(json.loads(raw)), separators=(",", ":"))
    if len(encoded) > 32768:
        sys.exit(1)
    sys.stdout.write(encoded)
