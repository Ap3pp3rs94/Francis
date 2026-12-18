"""Choose and perform bounded local investigations. No model or task mutation.

Check at most two independent roots per pass, keeping earlier findings only
while the exact dated plan and consented guidance still match. A proposed next
step carries no execution authority.
"""

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from graphlib import CycleError, TopologicalSorter
import time
import threading
from concurrent.futures import ThreadPoolExecutor

from francis_workspace import digest, rehearse, Workspace
from francis_hive_review import review, capacity, STOP
from francis_evidence import trace
from francis_priority import choose
from francis_objective import objective
from francis_awareness import Awareness, Snapshot
from francis_horizon import MAX_CASES

_STALE = "The workspace changed. I need another reading."
_BUDGET = 8.0
_PERIOD = 60.0
_NAMES = {
    "away": "depends on you",
    "blocked": "blocked",
    "covered": "owner identified",
    "unknown": "unverified",
    "later": "after the window",
    "waiting": "waiting",
    "restored": "completion assumed",
    "done": "marked done",
}
_ACTIONS = {"handoff": "Handoff prepared", "evidence": "Evidence checked", "investigate": "Missing evidence identified"}


@dataclass(frozen=True, slots=True, repr=False)
class Ticket:
    scope: str
    key: str
    day: date
    signature: str
    view_key: str
    action: str
    status: str
    events: int
    trial: str
    changed: tuple
    released: tuple
    guidance: int
    steps: int
    packet: tuple
    observed: float
    checked: float
    elapsed: float
    limited: bool
    alternative: "Ticket|None" = None
    finding: object = None
    objective: str = field(default="", compare=False)

    @property
    def label(self):
        return _ACTIONS[self.action]


def _require(test):
    if not test:
        raise ValueError(_STALE)


def pages(first):
    """Flatten the bounded chain, retaining the original first/alternative API."""
    rows = []
    seen = set()
    t = first
    while t is not None:
        _require(
            type(t) is Ticket
            and len(rows) < MAX_CASES
            and t.key not in seen
            and t.scope == first.scope
            and t.view_key == first.view_key
            and t.day == first.day
            and t.signature == first.signature
        )
        seen.add(t.key)
        rows.append(t)
        t = t.alternative
    return tuple(rows)


def _bundle(rows, stamp):
    # Verification refreshes each checked time, never the investigation time.
    result = None
    for t in reversed(rows):
        result = replace(t, checked=stamp, alternative=result)
    return result


def _check(stop, deadline):
    _require(not stop.is_set() and time.monotonic() < deadline and not STOP.exists())


def _inputs(model, view, today):
    _require(view["state"] == "current" and date.fromtimestamp(view["read_at"]) == today)
    # Only saved guidance informs future choices. No notes, replies, unconfirmed
    # suggestions, reasons or outcomes enter the work packet or the workers.
    records = model.memory.history(view["scope"])
    _require(all(r["scope"] == view["scope"] for r in records))
    history = tuple(r for r in records if r["principle"])
    _require(all(r["choice"] and not r["superseded"] for r in history))
    # A choice without a saved principle is not guidance. It can still change
    # the attention queue, so invalidate earlier tickets without sharing text.
    now = time.time()
    choices = [
        (r["id"], r["case_id"], r["version"], r["decided_at"] <= now)
        for r in records
        if r["choice"] and not r["superseded"]
    ]
    active = [r["request"] for r in view["open"] if r.get("request") and 0 <= now - r["requested_at"] < 7 * 86400]
    sig = digest([view["scope"], view["name"], view["key"], today.isoformat(), choices, active])
    return history, sig


def _verify(model, view, signature):
    current = model.fresh(view)
    _, guard = _inputs(model, current, date.today())
    _require(guard == signature)
    return current


def recheck(ticket, model, view):
    """Use the result only against the exact source, day and guidance that produced it."""
    now = time.time()
    _require(
        type(ticket) is Ticket
        and ticket.scope == view["scope"]
        and ticket.view_key == view["key"]
        and ticket.day == date.today()
        and all(t.key in view["items"] and 0 <= now - t.checked < 2 * _PERIOD for t in pages(ticket))
        and not STOP.exists()
    )
    return _verify(model, view, ticket.signature)


def _milestones(model, case, now):
    if case["local"]:
        return 0, False, "This commitment comes from your local plan. No board history was assumed."
    reading = trace(model.home, case)
    _require(
        reading["state"] in ("current", "limited")
        and reading["board"] == case["board"]
        and reading["id"] == case["id"]
        and reading["revision"] == case["revision"]
        and abs(reading["observed"] - now) <= 15
    )
    events = reading["rows"]
    line = "No dated milestones were available."
    if events:
        last = events[-1]
        stamp = datetime.fromtimestamp(last["stamp"]).strftime("%b %-d, %Y at %-I:%M %p")
        line = f"Latest dated evidence · {last['label']} · {stamp}."
    return len(events), reading["state"] == "limited", line


def _attention_pick(model, view, history, day, cancel, seen, pick):
    # Keep deadline propagation and prerequisites intact. Among undated
    # roots investigate a current input request before an old generic block.
    if (
        not pick
        or not view.get("live")
        or any(r.get("due") for r in view["open"])
        or not any(r["status"] == "blocked" for r in view["open"])
    ):
        return pick
    from francis_recap import signals

    for key, lane, until in signals(model, view):
        if lane != "input" or key in seen or time.time() >= until:
            continue
        if key == pick.key:
            return pick
        if any(view["items"][k]["status"] != "done" for k in view["items"][key]["depends"]):
            continue
        others = frozenset(r["id"] for r in view["open"] if r["id"] != key)
        alternate = choose(view, history, today=day, cancel=cancel, exclude=others)
        if alternate and alternate.key == key:
            return replace(alternate, reason="The board recently requested input. Verify the current blocker first.")
    return pick


def _scenario_gaps(view, pick):
    """Recognize specific graph conflicts before attempting any assumptions.

    The full-board checker still rejects these plans. Keep the selected
    evidence available without catching an arbitrary failed verification or
    deleting a link to make a preview possible.
    """
    items = view["items"]
    item = items[pick.key]
    # A partial reading must still fail closed, even for dependencies of a
    # completed row. The workspace can also explicitly flag a missing board
    # link on a local item, in which case no stale identifier is retained.
    _require(all(p in items for r in items.values() for p in r["depends"]))
    done = {k for k, r in items.items() if r["status"] == "done"}

    def cycle(keys):
        try:
            TopologicalSorter({k: [p for p in items[k]["depends"] if p in keys] for k in keys}).prepare()
        except CycleError:
            return True
        return False

    gaps = []
    if cycle(items.keys() - done):
        member = any(p == pick.key or p in pick.downstream for p in item["depends"])
        gaps.append(
            "This item is part of a prerequisite loop. Inspect its links in Focus."
            if member
            else "This plan has a prerequisite loop. Check which dependency should come first."
        )
    # A done mark cuts off the search for open roots. The complete scenario
    # verifier independently requires *all* rows to be consistent and acyclic.
    if cycle(done):
        gaps.append("Some completed records form a loop. Verify their links before testing the plan.")
    if any(p not in done for k in done for p in items[k]["depends"]):
        gaps.append("An item marked done still has an open prerequisite. Verify the completion and its links.")
    if any(items[k].get("unverified_parent") for k in done):
        gaps.append("A completed local item has an unverified prerequisite. Check its link in Edit plan.")
    if item.get("unverified_parent"):
        gaps.append("The original prerequisite is unverified. Check the link in Edit plan before relying on it.")
    return gaps


def run(model, view, cancel, previous=None, *, _after=None, resident=False):
    """No candidate or unchanged evidence returns None. Errors never authorize a fallback."""
    started = time.monotonic()
    until = started + _BUDGET
    day = date.today()
    _check(cancel, until)
    _require(capacity())
    current = model.fresh(view)
    history, signature = _inputs(model, current, day)
    _check(cancel, until)
    if not current["open"]:
        return None
    if (
        type(previous) is Ticket
        and previous.signature == signature
        and previous.day == day
        and previous.scope == current["scope"]
        and previous.key in current["items"]
    ):
        return None
    if _after is None:
        pick = choose(current, history, today=day, cancel=cancel)
    else:
        _require(
            _after.scope == current["scope"]
            and _after.signature == signature
            and _after.day == day
            and _after.view_key == current["key"]
        )
        seen = frozenset(t.key for t in pages(_after))
        pick = choose(current, history, today=day, cancel=cancel, exclude=seen)
        if pick is None:
            return None
        _require(pick.key not in seen)
    _require(pick is not None)
    pick = _attention_pick(model, current, history, day, cancel, seen if _after else frozenset(), pick)
    key = pick.key
    case = current["items"][key]
    _require(case in current["open"] and case["board"] == current["scope"])
    _check(cancel, until)
    events, limited, milestone = _milestones(model, case, current["read_at"])
    _check(cancel, until)
    checked = review(model, current, key, cancel)
    _require(
        checked["state"] in ("agree", "uncertain")
        and checked["authority_claim"] is False
        and checked["selection"] == key
        and checked["scope"] == current["scope"]
        and checked["day"] == day.isoformat()
        and checked["view_key"] == current["key"]
        and checked["baseline"] == pick.risk
        and sorted(checked["released"]) == sorted(pick.released)
    )
    steps = checked["steps"]
    _require(
        tuple(s["receiver_role"] for s in steps) == ("specialist", "reviewer", "recorder")
        and all(s["received"] is True and s["authority_claim"] is False for s in steps)
    )
    _check(cancel, until)
    _require(pick.trial in ("completion", "backup"))
    gaps = _scenario_gaps(current, pick)
    if gaps:
        # Both workers checked the selected record above. Do not infer that
        # the whole workspace was verified or a scenario can be applied.
        packet = [milestone]
        if limited:
            packet.append("The board timeline is incomplete.")
        if case["status"] == "blocked":
            packet.append("This item is marked blocked. Confirm what would clear it.")
        elif case["due"]:
            packet.append("Recorded deadline · " + case["due"] + ".")
        packet.extend(gaps)
        packet.append("No scenario was tested. Check the source before making a decision.")
        _verify(model, current, signature)
        _check(cancel, until)
        _require(day == date.today())
        ticket = Ticket(
            current["scope"],
            key,
            day,
            signature,
            current["key"],
            "investigate",
            checked["state"],
            events,
            "diagnostic",
            (),
            (),
            pick.guidance,
            2,
            tuple(packet),
            current["read_at"],
            time.time(),
            time.monotonic() - started,
            limited,
        )
        return replace(ticket, objective=objective(ticket, current))
    assumption = {"completed": (key,)} if pick.trial == "completion" else {"covering": (key,)}
    trial = rehearse(current, today=day, **assumption)
    row = trial[key]
    _require(row["without_assumptions"] == pick.risk)
    changed = tuple(sorted(k for k, t in trial.items() if k != key and t["state"] != t["without_assumptions"]))
    from francis_followthrough import automatic

    finding = automatic(
        model, current, checked, pick, trial, cancel, resident=resident and time.monotonic() < until - 3.5
    )
    _require(set(changed) <= set(pick.downstream))
    tip = model._review(current, key, list(history))
    _require(tip["state"] == "current")
    # Missing evidence takes priority over a smooth-looking what-if.
    uncertain = limited or checked["state"] == "uncertain" or case["status"] == "unknown"
    if uncertain:
        action = "investigate"
        next_step = "Confirm the missing evidence before acting. Keep the current assignment in place."
    elif pick.trial == "backup":
        action = "handoff"
        when = ("by " + case["due"]) if case["due"] else "within the next 30 days"
        next_step = (
            f"Draft for a backup · Could you take responsibility {when} and confirm what you need before accepting?"
        )
    else:
        action = "evidence"
        next_step = tip["recommendation"]
    count = len(changed)
    sim = "Assuming completion" if pick.trial == "completion" else "Assuming backup coverage"
    effect = (
        f"30-day preview · {_NAMES[pick.risk].capitalize()}. "
        if pick.trial == "completion"
        else f"30-day preview with a backup · {_NAMES[pick.risk]} → {_NAMES[row['state']]}. "
    )
    if count:
        effect += f"{sim} changes the outlook for {count} other " + ("item." if count == 1 else "items.")
    else:
        effect += sim + " leaves the other projected statuses unchanged."
    packet = [pick.reason, milestone]
    if limited:
        packet.append("The board timeline is incomplete.")
    if pick.guidance:
        packet.append(
            f"{pick.guidance} linked {'decision has' if pick.guidance == 1 else 'decisions have'} saved guidance. Check the source in Memory."
        )
    from francis_timing import notice

    warning = notice(current, key, day)
    if warning:
        packet.append(warning)
    packet.append(effect)
    if pick.released and pick.trial == "completion":
        n = len(pick.released)
        packet.append(
            f"{n} direct {'follow-up would' if n == 1 else 'follow-ups would'} have no remaining open prerequisites."
        )
    packet.extend((next_step, "Second opinion · " + tip["dissent"]))
    packet.extend(finding.lines)
    _verify(model, current, signature)
    _check(cancel, until)
    _require(day == date.today())
    ticket = Ticket(
        current["scope"],
        key,
        day,
        signature,
        current["key"],
        action,
        checked["state"],
        events,
        pick.trial,
        changed,
        tuple(pick.released),
        pick.guidance,
        2,
        tuple(packet),
        current["read_at"],
        time.time(),
        time.monotonic() - started,
        limited,
        finding=finding,
    )
    return replace(ticket, objective=objective(ticket, current))


@dataclass(frozen=True, slots=True, repr=False)
class Outcome:
    ticket: Ticket | None
    reused: bool
    snapshot: Snapshot | None = None


def follow(model, view, cancel, first, *, _prior=()):
    """A finished dead end can trigger one more investigation, never a task write."""
    if (
        first.action == "handoff"
        or first.released
        or first.changed
        or len(view["open"]) <= len(_prior) + 1
        or first.alternative is not None
    ):
        return first
    _require(0 <= time.time() - first.checked <= 4.0)
    if first.elapsed >= 4.0:
        return first
    seen = _bundle((*_prior, first), first.checked) if _prior else first
    other = run(model, view, cancel, _after=seen)
    if other is None:
        return first
    _require(
        first.signature == other.signature
        and first.scope == other.scope
        and first.key != other.key
        and other.day == first.day
    )
    return replace(first, alternative=other)


def prepare(model, scope, cancel, previous, *, resident=False):
    deadline = time.monotonic() + _BUDGET
    _check(cancel, deadline)
    _require(capacity())
    view = model.snapshot(scope)
    _require(view["scope"] == scope)
    day = date.today()
    _, signature = _inputs(model, view, day)
    _check(cancel, deadline)
    if not view["open"]:
        current = _verify(model, view, signature)
        _check(cancel, deadline)
        return Outcome(None, False, Snapshot.capture(current))
    prior = ()
    now = time.time()
    if (
        type(previous) is Ticket
        and previous.scope == scope
        and previous.day == day
        and previous.view_key == view["key"]
        and previous.signature == signature
        and 0 <= now - previous.checked < 2 * _PERIOD
    ):
        prior = pages(previous)
        _require(all(0 <= now - t.checked < 2 * _PERIOD for t in prior))
    found = run(model, view, cancel, _after=previous if prior else None, resident=resident)
    _check(cancel, deadline)
    added = ()
    if found is not None:
        _require(found.signature == signature)
        added = pages(follow(model, view, cancel, found, _prior=prior))
    current = _verify(model, view, signature)
    _check(cancel, deadline)
    _require(day == date.today())
    from francis_recap import signals

    attention = signals(model, current)
    _check(cancel, deadline)
    return Outcome(
        _bundle(prior + added, time.time()), not added, replace(Snapshot.capture(current), signals=attention)
    )


class Coordinator:
    """A single product-owned local work slot. No queue, popups, writes or chat."""

    def __init__(self, model=None, clock=time.monotonic, *, resident=False):
        self.resident = resident is True
        self.model = model or Workspace()
        self.clock = clock
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="francis-review")
        self.job = None
        self.cancel = None
        self.scope = None
        self.ticket = None
        self.closed = False
        self.wake = 0
        self.state = "waiting"
        self.awareness = Awareness()
        self.runs = 0
        self.reused = 0

    def status(self):
        # Public desktop health is strictly operational. No workspace, local
        # text, item identifiers, dates, urgency or activity details leave here.
        return self.state, self.runs, self.reused

    def health(self):
        return (*self.status(), len(pages(self.ticket)))

    def model_checks(self):
        return sum(1 for t in pages(self.ticket) if t.finding and t.finding.model_selected)

    def reset(self, state="paused"):
        self.awareness.clear()
        if self.cancel:
            self.cancel.set()
        self.ticket = None
        self.scope = None
        self.wake = 0
        self.state = state

    def local_change(self, model, view):
        """Invalidate an in-flight review and replace only its attention reading.

        A choice, correction or deletion can leave the board version unchanged.
        Never publish a calculation that started before that edit. Do not launch
        a model or a worker from this callback. The next normal poll does that.
        """
        if self.closed:
            return
        if self.cancel:
            self.cancel.set()
        self.ticket = None
        self.state = "waiting"
        self.wake = self.clock() + 1.5
        if (
            not self.scope
            or not view
            or self.scope != view["scope"]
            or STOP.exists()
            or self.model.root != model.root
            or self.model.home != model.home
        ):
            self.awareness.clear()
            return
        try:
            from francis_recap import signals

            snap = Snapshot.capture(view)
            self.awareness.accept(replace(snap, signals=signals(model, view)), None)
        except (ValueError, KeyError, OSError, RuntimeError, TypeError, AttributeError):
            self.awareness.clear()

    def poll(self, scope, enabled=True, busy=False):
        if self.closed:
            return
        if not enabled or not scope or STOP.exists():
            self.reset()
            return
        now = self.clock()
        if self.scope != scope:
            self.reset("waiting")
            self.scope = scope
            self.wake = now + 1.5
        if self.job is not None:
            if not self.job.done():
                if now - self.started >= _BUDGET + 1:
                    self.cancel.set()
                    self.awareness.clear()
                    self.ticket = None
                    self.state = "deferred"
                return
            job, self.job = self.job, None
            if not self.cancel.is_set():
                try:
                    result = job.result()
                    t = result.ticket
                    _require(
                        not t or (t.scope == scope and t.day == date.today() and 0 <= time.time() - t.checked < _PERIOD)
                    )
                    self.awareness.accept(result.snapshot, t.key if t else None)
                    self.ticket = t
                    self.state = "checked" if t else "clear"
                    self.runs += int(t is not None and not result.reused)
                    self.reused += int(result.reused)
                except Exception:
                    self.awareness.clear()
                    self.ticket = None
                    self.state = "deferred"
                self.wake = now + _PERIOD
            elif self.state == "deferred":
                self.wake = now + _PERIOD
            self.cancel = None
        t = self.ticket
        if t and (t.day != date.today() or not 0 <= time.time() - t.checked < 2 * _PERIOD):
            self.awareness.clear()
            self.ticket = None
            self.state = "waiting"
            self.wake = 0
        if busy or now < self.wake:
            return
        self.cancel = threading.Event()
        self.started = now
        params = {"resident": True} if self.resident else {}
        self.job = self.pool.submit(prepare, self.model, scope, self.cancel, self.ticket, **params)
        self.state = "checking"

    def inspect(self, model, view):
        if self.closed or self.scope != view["scope"] or not self.ticket:
            return None
        try:
            _require(model.root == self.model.root)
            recheck(self.ticket, model, view)
            return self.ticket
        except (ValueError, KeyError, OSError, RuntimeError):
            self.reset("waiting")
            return None

    def close(self):
        self.reset("stopped")
        self.closed = True
        self.pool.shutdown(wait=False, cancel_futures=True)
