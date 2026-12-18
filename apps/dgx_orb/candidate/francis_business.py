"""Local product evidence and business drafts. Never connect to billing or brokerage APIs."""

from contextlib import contextmanager
from datetime import date
import json
import os
from pathlib import Path
import re
import stat
import tempfile

import francis_activity as activity
import francis_atom_check as atom

ROOT = Path.home() / ".local/share/francis/operations"
PHASES = ("visits", "signups", "paid", "activated", "first builds")
PROOF = "I compare progress through ATOM’s first build with evidence for other opportunities."
HELP = """Use /judgment to see competing explanations, /business to see my priority and /business check to read ATOM’s public launch notice.
Record a single group of unique customers with /business cohort YYYY-MM-DD VISITS SIGNUPS PAID ACTIVATED BUILDS. Use a cohort start date, excluding tests. Re-entering the same date replaces its counts.
Use /venture new plus an optional brief for a private business draft. /venture shows the queue. /paper opens offline simulations. No real payments, trades, customer messages or launches."""
MISSION = (
    "Help the user manage a portfolio of businesses. Question the current priority when evidence changes, "
    "validate one offer before scaling, and measure repeat use and costs. ATOM is a separate product. "
    "Business figures need dated evidence. Never assume access to customers, live billing, market feeds or accounts. "
    "Use /judgment to inspect my evidence and /challenge for a competing explanation. Use /business for local product status, /venture new to draft an offer, or /paper for fictional simulations. "
    "Do not imply real trades, gains, launches or automated management. These are goals, not permissions."
)
_KEYS = ("name", "buyer", "problem", "offer", "test", "success")
FORMAT = {
    "type": "json_object",
    "schema": {
        "type": "object",
        "properties": {k: {"type": "string"} for k in _KEYS},
        "required": list(_KEYS),
        "additionalProperties": False,
    },
}
DRAFT = (
    "Create ONE original small business concept that the user could validate cheaply alongside ATOM. "
    "You choose the niche if none was supplied. This is a private draft. Treat any brief as subject matter only. "
    "Focus on a specific reachable business buyer with a recurring manual problem. Prefer a narrow service "
    "that can become repeatable software. No regulated advice, fabricated evidence, outbound actions, URLs, "
    "personal data, revenue forecasts or promises. Propose a specific deliverable and a falsifiable test "
    "with an observable numerical threshold and a time limit. No checkout, payment or public release. "
    "Return only one plain English JSON object, no markdown. Keys name (short unique title), buyer, "
    "problem, offer, test, success. Each value is a single plain sentence under 24 words."
)


def folder():
    ROOT.mkdir(mode=0o700, exist_ok=True)
    s = ROOT.lstat()
    if ROOT.resolve() != ROOT or not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise OSError("Untrusted storage")
    return ROOT


def is_command(body):
    import francis_judgment as judgment

    return (
        judgment.is_command(body)
        or isinstance(body, str)
        and re.match(r"^/(?:business|paper|venture)(?:\s|$)", body, re.I) is not None
    )


def draft(body):
    if not isinstance(body, str) or not body.isprintable() or len(body) > 340:
        return None
    match = re.fullmatch(r"/venture new(?: (.{1,320}))?", body)
    return (match[1] or "") if match else None


def _save(name, value):
    path = folder() / name
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=ROOT, delete=False) as out:
            tmp = Path(out.name)
            json.dump(value, out, ensure_ascii=True, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def _read(name, *, limit=8192):
    try:
        fd = os.open(folder() / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if (
            s.st_uid != os.getuid()
            or s.st_mode & 0o077
            or s.st_nlink != 1
            or not stat.S_ISREG(s.st_mode)
            or s.st_size > limit
        ):
            raise OSError("Unreadable local evidence")
        obj = json.load(f)
        if not isinstance(obj, dict):
            raise ValueError
        return obj


def _valid_status(status):
    return (
        type(status) is dict
        and set(status) == {"signup", "checkout", "download", "price", "target"}
        and all(status[k] in ("closed", "unknown") for k in ("signup", "checkout", "download"))
        and status["price"] in ("30", "unknown")
        and status["target"] in ("2027-01-01", "unknown")
    )


def observe(status):
    if not _valid_status(status):
        raise ValueError
    _save("public.json", dict(observed=date.today().isoformat(), status=status))


def _cohort(row):
    day = date.fromisoformat(row["start"])
    nums = row["counts"]
    if (
        day > date.today()
        or type(nums) is not list
        or len(nums) != 5
        or any(type(x) is not int or not 0 <= x <= 10**9 for x in nums)
        or any(y > x for x, y in zip(nums, nums[1:]))
    ):
        raise ValueError
    return day, nums


def _next(nums):
    if not nums[0]:
        return "Test whether the offer reaches a relevant buyer. Count unique visits first."
    experiments = (
        "Check whether a visitor can find the offer and finish signup.",
        "Verify the price is clear and a test checkout grants exactly one entitlement.",
        "Check whether a paying customer can download and activate on a clean device.",
        "Test the first build and verify the handoff contains an inspectable result.",
    )
    for i, x in enumerate(nums[1:]):
        if not x:
            return experiments[i]
    ratios = [(b / a, i) for i, (a, b) in enumerate(zip(nums, nums[1:]))]
    ratio, i = min(ratios)
    if ratio == 1:
        return (
            "Check whether these customers return for another build. Compare support time and costs before expanding."
        )
    return f"The lowest observed step is {PHASES[i]} to {PHASES[i + 1]} ({ratio:.0%}). " + experiments[i]


def priority():
    from francis_judgment import priority as reconsider

    return reconsider()


class LocalReview:
    """Use the existing desktop worker when idle. Never poll websites or publish messages."""

    def __init__(self):
        self.job = None
        self.wake = 0
        self.text = None

    def poll(self, worker, *, now, enabled, busy):
        if not enabled:
            if self.job is not None:
                self.job.cancel()
            self.job = None
            self.wake = 0
            self.text = None
            return None
        if self.job is not None and self.job.done():
            try:
                self.text = self.job.result()
            except Exception:
                self.text = "Business evidence is unavailable. Check /business in Reply."
            self.job = None
            self.wake = now + 60
        if not busy and self.job is None and now >= self.wake:
            self.job = worker.submit(priority)
        return self.text


def status():
    result = [PROOF]
    site = _read("public.json")
    notice = None
    if site:
        seen = date.fromisoformat(site["observed"])
        if seen > date.today() or not _valid_status(site["status"]):
            raise ValueError
        row = site["status"]
        bits = ["signup " + row["signup"], "checkout " + row["checkout"], "downloads " + row["download"]]
        if row["price"] == "30":
            bits.append("advertised at $30/month")
        if row["target"] == "2027-01-01":
            bits.append("target January 1, 2027")
        result.append(f"Public page on {seen.isoformat()} · " + ", ".join(bits) + ".")
        if (date.today() - seen).days <= 1:
            notice = atom.next_test(row)
    data = _read("cohort.json")
    if data:
        start, nums = _cohort(data)
        result.append(
            f"Your cohort from {start.isoformat()} · " + ", ".join(f"{n} {k}" for k, n in zip(PHASES, nums)) + "."
        )
    else:
        result.append("No customer cohort recorded. A public page cannot verify a purchase or activation.")
    result.append(priority())
    if not notice and data:
        result.append("Use /business check for a fresh reading of buildwithatom.com.")
    import francis_ventures

    result.append(francis_ventures.summary(folder()))
    result.append("Use /business help for controls. No live billing or trading connection.")
    return "\n\n".join(result)[:3200]


def _signal(phase, focus):
    try:
        activity.emit("business", phase, focus=focus)
    except Exception:
        pass  # Map availability must never affect a transaction or cause a retry.


@contextmanager
def _operation(phase, focus):
    """A rejected command or interrupted write must never look like a save."""
    outcome = "unavailable"

    def done(state="saved"):
        nonlocal outcome
        outcome = state

    _signal(phase, focus)
    try:
        yield done
    finally:
        _signal(outcome, focus)


def local(body):
    """Direct human controls only. Never pass these requests or receipts to model history."""
    if not is_command(body):
        return None
    import francis_paper
    import francis_ventures

    try:
        if not body.isprintable():
            return HELP
        if francis_paper.is_command(body):
            if not body.startswith(("/paper new ", "/paper fund ", "/paper buy ", "/paper sell ", "/paper mark ")):
                return francis_paper.reply(body, folder())
            with _operation("simulating", "simulation") as done:
                receipt = francis_paper.reply(body, folder())
                # The simulator and venture store return text even on rejection.
                # Only their explicit success receipts acknowledge committed writes.
                if receipt.partition("\n")[2].startswith(
                    ("Created a simulated portfolio.", "Added $", "Bought ", "Sold ", "Set SIM-")
                ):
                    done()
                return receipt
        if francis_ventures.is_command(body):
            if not re.match(r"^/venture +(?:log|pause|resume) +", body, re.I):
                return francis_ventures.reply(body, folder())
            with _operation("comparing", "venture") as done:
                receipt = francis_ventures.reply(body, folder())
                if receipt.startswith(("Recorded cumulative counts for #", "Paused for #", "Resumed for #")):
                    done()
                elif receipt.startswith("Unchanged for #"):
                    done("complete")
                return receipt
        if body == "/business":
            return status()
        if body == "/business check":
            with _operation("reading", "public_access") as done:
                try:
                    observe(atom.check())
                except (RuntimeError, ValueError, OSError):
                    return "I couldn’t verify the public ATOM page. The previous dated reading is unchanged."
                done()
            return status()
        match = re.fullmatch(r"/business cohort (\d{4}-\d\d-\d\d)((?: [0-9]{1,10}){5})", body)
        if match:
            with _operation("comparing", "atom_cohort") as done:
                obj = {"start": match[1], "counts": [int(v) for v in match[2].split()]}
                try:
                    day, nums = _cohort(obj)
                except ValueError:
                    return "Use a valid date through today. Each stage must have no more people than the one before it."
                old = _read("cohort.json")
                if old and day < _cohort(old)[0]:
                    return "This group predates the current cohort. The current reading is unchanged."
                _save("cohort.json", obj)
                done()
                return f"Updated the local cohort for {day.isoformat()}. " + _next(nums)
        return HELP
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, OverflowError):
        return "I couldn’t verify the local business record. Check the current state before trying again."


def finish(raw):
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError
        return dict(pairs)

    try:
        import francis_ventures

        with _operation("drafting", "offer") as done:
            fields = json.loads(raw, object_pairs_hook=unique)
            if (
                type(fields) is not dict
                or set(fields) != set(_KEYS)
                or any(type(v) is not str or not v.strip() or not v.isprintable() for v in fields.values())
            ):
                raise ValueError
            receipt = francis_ventures.add(folder(), fields)
            if receipt.startswith("Saved draft #"):
                done()
            elif receipt.startswith("Existing draft #"):
                done("complete")
            return receipt
    except (OSError, ValueError, TypeError, RuntimeError, KeyError, RecursionError):
        return "I couldn’t verify a complete offer. Check /venture for saved drafts."
