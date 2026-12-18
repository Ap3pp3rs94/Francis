"""Bounded local Hive review. No external requests, task mutation or memory writes."""

from contextlib import contextmanager
from datetime import date
from pathlib import Path
import pwd
import fcntl
import json
import os
import secrets
import select
import selectors
import subprocess
import sys
import threading
import time

from francis_council import health
from francis_workspace import digest
from francis_horizon import forecast, MAX_CASES, MAX_LINKS


# Bind host tools to the login account even when tests isolate preferences via HOME.
ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

HERE = Path(__file__).resolve().parent
NATIVE = ACCOUNT_HOME / ".local/share/francis/orb-desktop-bridge/fixtures/francis-src"
STOP = ACCOUNT_HOME / ".hermes/profiles/francis/artifacts/orb-artcraft/runtime/commands/STOP"
LOAD_LIMIT = 0.85
TIME_LIMIT = 4.0
CAN_CHECK_MARKS = True
CAN_COMPARE = True
MAX_AGE = 60
MAX_INPUT = 524288
MAX_OUTPUT = 32768
ROLES = ("coordinator", "specialist", "reviewer", "recorder")
ACTIONS = ("analyze_context", "verify_evidence", "record_receipt_metadata")
PROBLEM = {
    "busy": "Another review is running. No work was queued.",
    "capacity": "Review paused. Check the available memory and CPU load on This DGX.",
    "changed": "The evidence changed. Refresh before reviewing.",
    "incomplete": "The source is incomplete. Open Evidence before relying on this plan.",
    "stopped": "Review stopped. No changes were made.",
    "timeout": "The local review timed out. No work was queued.",
    "worker": "A local check could not finish. No conclusion is available.",
    "disagree": "The independent checks disagree. Inspect the source before deciding.",
    "policy": "The Francis role check could not authorize this review.",
    "expired": "The reading expired. Refresh before reviewing.",
    "unavailable": "The isolated review service is unavailable.",
}
_NATIVE_LOCK = threading.Lock()


class ReviewError(RuntimeError):
    def __init__(self, code):
        super().__init__(PROBLEM[code])
        self.code = code


def guard(condition, code="worker"):
    if not condition:
        raise ReviewError(code)


def capacity():
    h = health()
    return (
        h["state"] == "current"
        and h["memory_available_mib"] >= max(1024, h["memory_total_mib"] * 0.10)
        and h["load_1m"] < h["logical_cpus"] * LOAD_LIMIT
    )


@contextmanager
def exclusive():
    fd = os.open(HERE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ReviewError("busy") from None
        yield
    finally:
        os.close(fd)


def native():
    """Use Francis's installed coordinator and request evaluator without creating tasks."""
    with _NATIVE_LOCK:
        path = str(NATIVE)
        sys.path.insert(0, path)
        try:
            from francis.collective.swarm import SwarmCoordinator
            from francis.agent.delegation import DelegationPolicy, DelegationRouter, DelegationRequest

            for cls in (SwarmCoordinator, DelegationPolicy, DelegationRouter, DelegationRequest):
                guard(Path(sys.modules[cls.__module__].__file__).resolve().is_relative_to(NATIVE), "policy")
        finally:
            sys.path.remove(path)
    team = SwarmCoordinator()
    for role in ROLES:
        team.register(role)
    guard(tuple(team.list_members()) == ROLES, "policy")
    router = DelegationRouter(DelegationPolicy(allowed_capabilities=set(ACTIONS), max_ttl_sec=5))
    return team, router, DelegationRequest


def facts(view, key):
    """One selected chain, its direct open follow-ups and their prerequisites only."""
    guard(view["state"] == "current" and key in view["items"], "incomplete")
    source = view["items"]
    guard(
        len(view["cases"]) == len(source) <= MAX_CASES and sum(len(r["depends"]) for r in source.values()) <= MAX_LINKS,
        "incomplete",
    )
    needed = set()
    todo = [key] + [k for k, r in source.items() if key in r["depends"] and r["status"] in ("queued", "running")]
    while todo:
        k = todo.pop()
        if k in needed:
            continue
        row = source.get(k)
        guard(row and row["board"] == view["scope"] and row["id"] == k, "incomplete")
        needed.add(k)
        todo.extend(row["depends"])
    aliases = {k: "n" + str(i) for i, k in enumerate(sorted(needed))}
    rows = []
    for k, a in aliases.items():
        row = source[k]
        try:
            valid_due = not row["due"] or date.fromisoformat(row["due"]).isoformat() == row["due"]
        except (ValueError, TypeError):
            valid_due = False
        guard(
            valid_due
            and row["status"] in ("queued", "running", "blocked", "done", "unknown")
            and row["owner"] in ("self", "delegate", ""),
            "incomplete",
        )
        rows.append(
            dict(
                id=a,
                board="selected",
                revision=a,
                status=row["status"],
                depends=[aliases[t] for t in row["depends"]],
                due=row["due"],
                owner=row["owner"],
            )
        )
    return rows, aliases


def check_stop(cancel, deadline):
    guard(not cancel.is_set() and not STOP.exists(), "stopped")
    guard(time.monotonic() < deadline, "timeout")


def _exchange(proc, payload, cancel, deadline):
    """Track both pipes through backpressure, including a slow worker startup.

    Retrying communicate(None) after a timeout can strand unwritten input.
    Poll both ends until EOF, retaining only a bounded reply and no queue.
    """

    def interval():
        check_stop(cancel, deadline)
        return max(0.0, min(0.04, deadline - time.monotonic()))

    pending = memoryview(payload)
    output = bytearray()
    with selectors.PollSelector() as poller:
        for stream, event in ((proc.stdin, selectors.EVENT_WRITE), (proc.stdout, selectors.EVENT_READ)):
            os.set_blocking(stream.fileno(), False)
            poller.register(stream, event)
        while poller.get_map():
            for key, _ in poller.select(interval()):
                check_stop(cancel, deadline)
                try:
                    if key.fileobj is proc.stdin:
                        count = os.write(key.fd, pending[: select.PIPE_BUF])
                        guard(count > 0)
                        pending = pending[count:]
                        if pending:
                            continue
                    else:
                        chunk = os.read(key.fd, MAX_OUTPUT + 1 - len(output))
                        if chunk:
                            output.extend(chunk)
                            guard(len(output) <= MAX_OUTPUT)
                            continue
                except BlockingIOError:
                    continue
                except BrokenPipeError:
                    check_stop(cancel, deadline)
                    raise ReviewError("worker") from None
                poller.unregister(key.fd)
                key.fileobj.close()
    while proc.poll() is None:
        try:
            proc.wait(timeout=interval())
        except subprocess.TimeoutExpired:
            pass
    check_stop(cancel, deadline)
    if proc.returncode and not output:
        # The arithmetic protocol still treats every failed child as failed.
        # The model client alone can interpret a dedicated empty exit.
        failure = ReviewError("worker")
        failure.empty_exit = proc.returncode
        raise failure
    guard(proc.returncode == 0 and output)
    return output


_DESKTOP_WORKERS = False


def use_desktop_workers():
    """Called once before the registered controller starts any work."""
    global _DESKTOP_WORKERS
    _DESKTOP_WORKERS = True


def _ready(proc, cancel, deadline):
    # Wait for a positive, exact acknowledgment before transferring any facts.
    expected = b"local-calculation-v1\n"
    while expected:
        check_stop(cancel, deadline)
        readers, _, _ = select.select([proc.stdout], [], [], 0.04)
        if not readers:
            continue
        got = os.read(proc.stdout.fileno(), len(expected))
        guard(got and expected.startswith(got), "unavailable")
        expected = expected[len(got) :]
    check_stop(cancel, deadline)


def run_worker(request, cancel, deadline):
    check_stop(cancel, deadline)
    payload = json.dumps(request, separators=(",", ":")).encode()
    guard(len(payload) <= MAX_INPUT, "incomplete")
    role = request["envelope"]["receiver_role"]
    module = {"specialist": "francis_horizon", "reviewer": "francis_countercheck"}[role]
    cmd = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--ro-bind",
        "/usr/lib",
        "/usr/lib",
        "--symlink",
        "usr/lib",
        "/lib",
        "--ro-bind",
        "/usr/bin/python3.12",
        "/usr/bin/python",
        "--dir",
        "/job",
    ]
    for name in ("francis_hive_worker", module):
        src = HERE / (name + ".py")
        guard(src.resolve() == src and src.is_file(), "unavailable")
        cmd += ["--ro-bind", str(src), "/job/" + src.name]
    cmd += ["--chdir", "/job", "--remount-ro", "/", "/usr/bin/python", "-IBS", "/job/francis_hive_worker.py"]
    arithmetic = _DESKTOP_WORKERS
    if arithmetic:
        program = HERE / "francis_arithmetic.py"
        guard(program.resolve() == program and program.is_file() and role in ROLES[1:3], "unavailable")
        cmd = ["/usr/bin/python3", "-IBS", str(program), role]
    with subprocess.Popen(
        cmd, env={}, cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True
    ) as proc:
        try:
            if arithmetic:
                _ready(proc, cancel, deadline)
            output = _exchange(proc, payload, cancel, deadline)
            try:
                report = json.loads(output)
            except (ValueError, RecursionError):
                raise ReviewError("worker") from None
            guard(type(report) is dict)
            return report
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=0.75)


def _anonymous_preview(view, aliases, preview):
    # Validate the entire user choice locally. Omit assumptions on records
    # outside this review, even from counts. Keep the same graph boundary.
    guard(
        type(preview) is dict
        and preview.keys() == {"days", "away", "done", "backups"}
        and type(preview["days"]) is int
        and preview["days"] in (7, 30, 90)
        and type(preview["away"]) is bool,
        "incomplete",
    )
    options = dict(days=preview["days"], away=preview["away"])
    for name in ("done", "backups"):
        keys = preview[name]
        guard(
            type(keys) is frozenset
            and len(keys) <= MAX_CASES
            and all(
                type(k) is str
                and k in view["items"]
                and view["items"][k]["status"] != "done"
                and (name != "backups" or view["items"][k]["owner"] in ("", "self"))
                for k in keys
            ),
            "incomplete",
        )
        options[name] = sorted(aliases[k] for k in keys if k in aliases)
    guard(preview["done"].isdisjoint(preview["backups"]), "incomplete")
    return options


def followups(view, key):
    """Check exact direct edges against the current, unaliased workspace.

    Blocked and unknown work have separate status checks. Only queued and
    running dependents can lose their last recorded prerequisite here.
    """
    cards = view["items"]
    guard(view["state"] == "current" and key in cards, "incomplete")
    released = []
    waiting = {}
    groups = dict(self=[], delegate=[], unknown=[], undated=[])
    if cards[key]["status"] != "done":
        for target in sorted(cards):
            item = cards[target]
            if target == key or key not in item["depends"] or item["status"] not in ("queued", "running"):
                continue
            remaining = []
            for parent in item["depends"]:
                guard(parent in cards, "incomplete")
                if parent != key and cards[parent]["status"] != "done":
                    remaining.append(parent)
            if remaining:
                waiting[target] = sorted(remaining)
            else:
                released.append(target)
                groups[item["owner"] or "unknown"].append(target)
                if not item["due"]:
                    groups["undated"].append(target)
    return dict(released=released, waiting=waiting, coverage=groups)


def _agreed_links(view, key, ids, main, verify):
    expected = followups(view, key)

    def anonymous(keys):
        return sorted(ids[k] for k in keys)

    aliases = dict(
        released=anonymous(expected["released"]),
        waiting={ids[k]: anonymous(v) for k, v in expected["waiting"].items()},
        coverage={k: anonymous(v) for k, v in expected["coverage"].items()},
    )
    for report in (main, verify):
        guard(all(report.get(k) == v for k, v in aliases.items()), "disagree")
    return expected


def analyze(model, view, key, cancel, progress=lambda _: None, *, preview=None, timeline=None, compare=False):
    with exclusive():
        start = time.monotonic()
        end = start + TIME_LIMIT
        check_stop(cancel, end)
        guard(capacity(), "capacity")
        guard(0 <= time.time() - view["read_at"] <= MAX_AGE, "expired")
        original = model.fresh(view)
        guard(type(compare) is bool and not (compare and timeline is not None), "incomplete")
        if compare:
            from francis_unlock import compare as compare_links, agrees, binding

            try:
                assumed = preview["done"] if preview is not None else frozenset()
                expected_links = compare_links(original, key, assumed)
                bound = binding(original, key, preview)
            except (KeyError, TypeError, ValueError):
                raise ReviewError("incomplete") from None
        rows, ids = facts(original, key)
        inv = {v: k for k, v in ids.items()}
        day = date.today()
        scenario = _anonymous_preview(original, ids, preview) if preview is not None else None
        if compare and scenario is not None:
            # Reject unsupported previews, including loops and contradictory
            # done marks, before launching workers or reporting a comparison.
            from francis_countercheck import preview_check

            try:
                preview_check(rows, ids[key], day, scenario)
            except ValueError:
                raise ReviewError("incomplete") from None
        basis = [original["key"], key, day.isoformat(), rows]
        if scenario is not None:
            # Bind the complete choice to this receipt, including a change
            # outside the selected chain, without passing identifiers.
            basis.extend([scenario, sorted(preview["done"]), sorted(preview["backups"])])
        if timeline is not None:
            guard(scenario is None, "incomplete")
            from francis_outcomes import packet

            marks, expected_marks, saved = packet(model, original, key, timeline)
            basis.extend(["saved-status", saved, marks])
        if compare:
            basis.append("direct-followups-v1")
        frozen = digest(basis)
        trace_id = secrets.token_hex(12)
        team, router, Request = native()
        log = []
        selected = ids[key]
        reference = forecast(rows, days=30, absent=True, today=day)
        baseline = [{k: r[k] for k in ("id", "revision", "board", "state", "period", "due", "path")} for r in reference]
        by_id = {r["id"]: r for r in baseline}

        def dispatch(step):
            check_stop(cancel, end)
            sender, receiver = ROLES[step : step + 2]
            action = ACTIONS[step]
            guard(sender in team.list_members() and receiver in team.list_members(), "policy")
            job = dict(
                message_id=secrets.token_hex(12),
                parent_message_id=log[-1]["message_id"] if log else None,
                swarm_trace_id=trace_id,
                sender_role=sender,
                receiver_role=receiver,
                objective=(
                    "Compare one more completion on the selected direct follow-ups"
                    if compare
                    else "Check dated task marks and the current absence projection"
                    if timeline is not None
                    else "Check a 30-day absence from one bounded selection"
                    if scenario is None
                    else "Check the selected forecast and test its assumptions"
                ),
                evidence_refs=[frozen],
                requested_action=action,
                authority_claim=False,
                handoff_receipt_required=True,
            )
            decision = router.evaluate(Request(sender, action, job["objective"], inputs=job, ttl_sec=5))
            guard(decision.action == "accept", "policy")
            start_ms = round(1000 * (time.monotonic() - start), 2)
            if receiver == "recorder":
                log.append(dict(**job, rss_kib=None, start_ms=start_ms, end_ms=start_ms, received=True))
                return
            progress(receiver)
            check_stop(cancel, end)
            prompt = dict(facts=rows, selected=selected, day=day.isoformat(), envelope=job)
            if compare:
                prompt["compare"] = True
            if receiver == "reviewer":
                prompt["baseline"] = baseline
            if scenario is not None:
                prompt["preview"] = dict(scenario, done=list(scenario["done"]), backups=list(scenario["backups"]))
            if timeline is not None:
                prompt["marks"] = dict(marks, rows=[pair[:] for pair in marks["rows"]])
            report = run_worker(prompt, cancel, end)
            check_stop(cancel, end)
            guard(
                report["authority_claim"] is False
                and report["receipt_for"] == job["message_id"]
                and report["trace"] == trace_id
                and report["evidence"] == [frozen]
                and report["role"] == receiver
                and type(report["rss_kib"]) is int
                and 0 < report["rss_kib"] <= 98304
            )
            log.append(
                dict(
                    **job,
                    start_ms=start_ms,
                    end_ms=round(1000 * (time.monotonic() - start), 2),
                    received=True,
                    rss_kib=report["rss_kib"],
                )
            )
            return report["result"]

        main = dispatch(0)
        guard(capacity(), "capacity")
        verify = dispatch(1)
        check = verify["check"]
        guard(check["state"] not in ("mismatch", "unavailable"), "disagree")
        guard(check["state"] in ("agree", "uncertain"))
        # Validate the display vocabulary and result structure against the local
        # reviewer module as well. No values from arbitrary child stdout reach GTK.
        from francis_countercheck import countercheck

        expected = countercheck(next(r for r in rows if r["id"] == selected), rows, baseline, today=day)
        guard(check == expected, "disagree")
        links = _agreed_links(original, key, ids, main, verify)
        row = by_id[selected]
        guard(
            main["baseline"] == row["state"]
            and main["period"] == row["period"]
            and main["decisive_path"] == row["path"]
            and main["released"] == verify["released"]
            and (check["expected"] is None or check["expected"] == row["state"]),
            "disagree",
        )
        extra = {}
        if compare:
            guard(agrees(expected_links, ids, main.get("comparison"), verify.get("comparison")), "disagree")
            extra.update(comparison=expected_links, comparison_key=bound, comparison_until=start + MAX_AGE)
        if scenario is not None:
            from francis_countercheck import preview_check

            try:
                actual = preview_check(rows, selected, day, scenario)
            except ValueError:
                raise ReviewError("incomplete") from None
            guard(main.get("preview") == verify.get("preview") == actual, "disagree")
            extra["preview"] = dict(actual, path=[inv[k] for k in actual["path"]])
        if timeline is not None:
            for response in (main, verify):
                result = response.get("marks")
                # A numerical equality check alone would accept False as zero.
                guard(
                    type(result) is dict
                    and result == expected_marks
                    and all(type(result[k]) is type(v) for k, v in expected_marks.items()),
                    "disagree",
                )
            guard(packet(model, original, key, timeline) == (marks, expected_marks, saved), "changed")
            extra["marks"] = expected_marks
        fresh = model.fresh(original)
        guard(
            date.today() == day
            and fresh["key"] == original["key"]
            and fresh["scope"] == original["scope"]
            and facts(fresh, key) == (rows, ids)
            and followups(fresh, key) == links,
            "changed",
        )
        if compare:
            guard(
                compare_links(fresh, key, assumed) == expected_links
                and binding(fresh, key, preview) == bound
                and (preview is None or _anonymous_preview(fresh, ids, preview) == scenario),
                "changed",
            )
        check_stop(cancel, end)
        dispatch(2)
        return dict(
            state=check["state"],
            summary=check["summary"],
            checks=check["checks"],
            trace=trace_id,
            steps=log,
            **links,
            baseline=main["baseline"],
            period=main["period"],
            seen=time.time(),
            observed=original["read_at"],
            facts=len(rows),
            day=day.isoformat(),
            elapsed_ms=round(1000 * (time.monotonic() - start), 2),
            view_key=original["key"],
            selection=key,
            scope=original["scope"],
            authority_claim=False,
            **extra,
        )


def review(model, view, key, cancel=None, progress=lambda _: None, *, preview=None, timeline=None, compare=False):
    try:
        return analyze(
            model, view, key, cancel or threading.Event(), progress, preview=preview, timeline=timeline, compare=compare
        )
    except ReviewError as exc:
        code = exc.code
    except ValueError:
        code = "changed"
    except (KeyError, TypeError, RecursionError, AttributeError):
        code = "worker"
    except (OSError, RuntimeError, ImportError, subprocess.SubprocessError):
        code = "unavailable"
    return dict(state=code, summary=PROBLEM[code], authority_claim=False)
