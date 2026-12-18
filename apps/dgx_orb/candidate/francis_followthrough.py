"""Check a proposed action, carry out a local investigation and verify its effect.

There are only eight operations. No provider text, task bodies, chat, commands,
user identifiers or titles enter the dispatch table. Use the same calculation
for an automatic local review and a single confirmed model opinion.
"""

from dataclasses import dataclass, replace
from datetime import date, datetime
import time

from francis_evidence import trace
from francis_scenario_check import verify
from francis_workspace import rehearse, CHANGED
import francis_hive_advice as advice
import francis_hive_review as hive


def _require(condition):
    if not condition:
        raise ValueError(CHANGED)


@dataclass(frozen=True, slots=True, repr=False)
class Finding:
    scope: str
    version: str
    source: str
    day: date
    choice: str
    steps: tuple
    lines: tuple
    focus: str
    completed: tuple
    covering: tuple
    changed: tuple
    model_selected: bool = False
    authority_claim: bool = False

    def preview(self, home, view):
        """Inspect the exact assumption set on the same source, without saving it."""
        _require(
            home.view is view
            and not home.closed
            and home.scope == self.scope
            and view["scope"] == self.scope
            and view["key"] == self.version
            and self.day == date.today()
            and self.source in view["items"]
            and self.focus in view["items"]
            and not hive.STOP.exists()
        )
        current = home.model.fresh(view)
        params = dict(completed=self.completed, covering=self.covering)
        rows = rehearse(current, today=self.day, **params)
        _require(verify(current, rows, self.day, **params) == self.changed)
        home.clear_assumptions()
        home.assume.update(self.completed)
        home.covering.update(self.covering)
        home.days, home.away, home.comparing = 30, True, False
        home.pick(self.focus, "perspective")


def _check(stop, day):
    _require(not stop.is_set() and not hive.STOP.exists() and day == date.today())


def _run(model, view, receipt, choice, stop, *, initial=None):
    day = date.today()
    _check(stop, day)
    facts = advice.prepare(model, view, receipt)
    _require(choice in advice.choices(facts))
    key = receipt["selection"]
    items = view["items"]
    case = items[key]
    _require(receipt["authority_claim"] is False and case["board"] == view["scope"])
    steps, lines = [], []
    completed, covering, focus = (), (), key

    def test(done=(), backups=(), reuse=None):
        _check(stop, day)
        args = dict(completed=done, covering=backups)
        trial = rehearse(view, today=day, **args) if reuse is None else reuse
        changed = verify(view, trial, day, **args)
        _require(trial[key]["without_assumptions"] == receipt["baseline"])
        steps.append(
            "complete+backup" if backups and done else "backup" if backups else "complete" if done else "baseline"
        )
        return trial, changed

    # Every automatic trial is checked in full, even when the first question
    # concerns a date or the source rather than a projected outcome.
    if initial is not None:
        pick, supplied = initial
        _require(pick.key == key and pick.trial in ("backup", "completion"))
        if pick.trial == "backup":
            covering = (key,)
        else:
            completed = (key,)
        rows, changed = test(completed, covering, supplied)
    else:
        rows, changed = test()

    def order(k):
        return (items[k]["due"] or "9999-12-31", k)

    def evidence(k):
        _check(stop, day)
        if items[k]["local"]:
            steps.append("plan")
            lines.append("Local plan only. No independent completion record is attached.")
            return
        reading = trace(model.home, items[k])
        _require(
            reading["state"] in ("current", "limited")
            and reading["board"] == view["scope"]
            and reading["revision"] == items[k]["revision"]
            and reading["id"] == k
            and 0 <= time.time() - reading["observed"] < 15
        )
        steps.append("timeline")
        events = reading["rows"]
        if reading["state"] == "limited":
            lines.append("The timeline has gaps. Confirm the source before acting.")
        if not events:
            lines.append("I found no dated milestone to support the next step.")
            return
        last = events[-1]
        stamp = datetime.fromtimestamp(last["stamp"]).strftime("%b %-d, %Y")
        lines.append(f"Last entry on {stamp} · {last['label']}.")
        stalls = [
            e["stamp"]
            for e in events
            if e["kind"] == "blocked" or (e["kind"] == "run_end" and e["detail"].startswith("Blocked"))
        ]
        if items[k]["status"] == "blocked" and stalls:
            latest = max(stalls)
            later = sum(e["stamp"] > latest for e in events)
            elapsed = (day - date.fromtimestamp(latest)).days
            lines.append(
                f"Last recorded block · {elapsed} days ago. Later milestones · {later}. "
                "The current status is still blocked."
            )

    def schedule(k):
        # A follow-up deadline is evidence of exposure, never a due date
        # for its prerequisite. Completed tasks cut the search path.
        children = {t: [] for t in items}
        for row in view["open"]:
            for parent in row["depends"]:
                children[parent].append(row["id"])
        reached, stack = set(), [k]
        while stack:
            node = stack.pop()
            if node not in reached:
                reached.add(node)
                stack.extend(children[node])
        dated = [t for t in reached if items[t]["due"]]
        steps.append("dates")
        if not dated:
            lines.append(
                "No deadline is recorded here or on an open follow-up. Ask for a date before promising delivery."
            )
            return k
        earliest = min(dated, key=order)
        when = items[earliest]["due"]
        days = (date.fromisoformat(when) - day).days
        timing = f"{-days} days overdue" if days < 0 else "today" if not days else f"in {days} days"
        if earliest == k:
            lines.append(f"Earliest recorded deadline · {when} ({timing}).")
        else:
            lines.append(f"A follow-up is due {when} ({timing}). That date is for the follow-up only.")
        return earliest

    def prerequisite():
        todo, seen, roots = list(case["depends"]), set(), []
        while todo:
            node = todo.pop()
            if node in seen or items[node]["status"] == "done":
                continue
            seen.add(node)
            pending = [k for k in items[node]["depends"] if items[k]["status"] != "done"]
            if pending:
                todo.extend(pending)
            else:
                roots.append(node)
        _require(roots)
        steps.append("prerequisites")
        first = min(roots, key=lambda k: (items[k]["status"] != "blocked", order(k)))
        lines.append(
            f"Open prerequisites · {len(seen)}. Independent starting points · {len(roots)}. "
            "I traced the chain to the first blocker or earliest dated starting point."
        )
        evidence(first)
        return first

    if choice in ("outcome", "source", "blocker"):
        evidence(key)
        if choice == "outcome":
            lines.append("The completion flag is recorded. Compare the actual output with the acceptance criteria.")
        elif choice == "blocker":
            if case["owner"] in ("", "self"):
                alternate, _ = test(backups=(key,))
                _require(alternate[key]["state"] == "blocked")
                lines.append("I also tested a backup. Changing the owner alone leaves this blocked.")
                if initial is None:
                    covering, rows = (key,), alternate
                    changed = tuple(
                        sorted(k for k in rows if k != key and rows[k]["state"] != rows[k]["without_assumptions"])
                    )
            lines.append("Draft question · What evidence would clear this block, and who can verify it?")
        elif case["status"] == "unknown":
            lines.append("Draft question · What is the current status and when was it last confirmed?")
    elif choice == "dependency":
        focus = prerequisite()
    elif choice == "timing":
        focus = schedule(key)
    elif choice == "acceptance":
        _require(case["owner"] == "delegate")
        steps.append("ownership")
        schedule(key)
        lines.append(
            "A delegate is listed. Draft question · Can you confirm availability and flag anything that could delay delivery?"
        )
    elif choice == "backup":
        if covering != (key,):
            completed, covering = (), (key,)
            rows, changed = test(backups=covering)
        if rows[key]["state"] == "covered":
            schedule(key)
            if receipt["state"] == "uncertain":
                lines.append("A backup could cover this in the preview. Confirm the owner and timing first.")
            else:
                lines.append("The backup would cover this item in the preview. Availability is unconfirmed.")
        elif facts["prerequisites"] == "open":
            lines.append("A backup alone did not resolve the prerequisites.")
            focus = prerequisite()
        else:
            lines.append("A backup alone did not establish coverage. I checked the status instead.")
            evidence(key)
    elif choice == "impact":
        if completed != (key,):
            completed, covering = (key,), ()
            rows, changed = test(done=completed)
        released = receipt["released"]
        _require(released and all(rows[k]["state"] in ("covered", "away", "unknown", "later") for k in released))
        gaps = [k for k in released if rows[k]["state"] in ("away", "unknown")]
        steps.append("ownership")
        focus = min(gaps or released, key=order)
        if gaps:
            lines.append(
                f"After assumed completion, {len(gaps)} of {len(released)} follow-ups still need you or lack an owner."
            )
            covering = (focus,)
            rows, changed = test(completed, covering)
            _require(rows[focus]["state"] == "covered")
            lines.append(
                "I tested a backup on the earliest of those follow-ups. It gains coverage in the preview only."
            )
            schedule(focus)
        else:
            lines.append(
                "No immediate ownership gap appeared on the released follow-ups. Delivery still needs checking."
            )
            schedule(focus)
    else:
        raise ValueError(CHANGED)
    _check(stop, day)
    _require(model.fresh(view)["key"] == view["key"] and len(steps) <= 6)
    _check(stop, day)
    return Finding(
        view["scope"], view["key"], key, day, choice, tuple(steps), tuple(lines), focus, completed, covering, changed
    )


def automatic(model, view, checked, pick, trial, cancel, *, resident=False):
    """No hosted request. Use the result of a verified trial to decide what to do next."""
    case = view["items"][pick.key]
    if pick.released:
        selected = "impact"
    elif case["status"] == "blocked":
        selected = "blocker"
    elif case["status"] == "unknown":
        selected = "source"
    elif pick.trial == "backup":
        selected = "backup"
    elif case["owner"] == "delegate":
        selected = "acceptance"
    else:
        selected = "timing"
    # One short, local-only choice for a fresh priority while Bolt is resident.
    # A veto, stale revision or pause must never turn into another model call.
    chosen = False
    if resident:
        token = advice.Once(model, view, checked)
        proposal = advice.consult(model, view, checked, token, cancel, resident=True)
        _check(cancel, date.fromisoformat(checked["day"]))
        if proposal["state"] == "suggested":
            _require(
                proposal["authority_claim"] is False
                and token.used
                and proposal["parent"] == checked["trace"]
                and proposal["model"] == advice.MODEL
                and proposal["choice"] in advice.choices(token.validate(model, view, checked))
            )
            selected = proposal["choice"]
            chosen = True
        elif proposal["state"] not in ("timeout", "offline", "busy", "invalid_answer", "unavailable", "limit"):
            raise ValueError(CHANGED)
    result = _run(model, view, checked, selected, cancel, initial=(pick, trial))
    source = "Bolt chose this check" if chosen else "Local rule"
    return replace(result, model_selected=chosen, lines=(source + " · " + advice.CHOICES[selected], *result.lines))


def execute_once(model, view, receipt, ticket, stop):
    """One validated model choice can run local calculations only, never another request."""
    result = advice.consult(model, view, receipt, ticket, stop)
    if result.get("state") != "suggested":
        return result
    try:
        with hive.exclusive():
            if stop.is_set():
                return dict(state="cancelled")
            if not hive.capacity():
                return dict(state="capacity")
            facts = ticket.validate(model, view, receipt)
            _require(
                ticket.used
                and result["parent"] == receipt["trace"]
                and result["authority_claim"] is False
                and result["model"] == advice.MODEL
                and result["choice"] in advice.choices(facts)
            )
            finding = _run(model, view, receipt, result["choice"], stop)
            ticket.validate(model, view, receipt)
            if stop.is_set():
                return dict(state="cancelled")
            return dict(result, finding=finding)
    except hive.ReviewError as exc:
        return dict(state=exc.code)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError):
        return dict(state="cancelled" if stop.is_set() else "invalid")
