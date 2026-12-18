"""Compare local evidence without reading customer identities, proposal text or chat.

Scores prioritize follow-up tests, never a financial return or a probability.
An access notice ages out after one day. Groups older than 30 days and offers
without a recent report need fresh observations before comparison.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from fractions import Fraction
import json
import os
from pathlib import Path
import sqlite3
import stat

import francis_ventures as ventures


@dataclass(frozen=True)
class Finding:
    key: str
    score: int
    focus: str
    evidence: str
    alternative: str
    test: str
    reversal: str


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Ambiguous evidence")
    return obj


def _read(path):
    # business._read would create the storage directory on a first run.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_nlink != 1:
            raise OSError("Expected private evidence")
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError("Oversized evidence")
    value = json.loads(raw, object_pairs_hook=_unique)
    if type(value) is not dict:
        raise ValueError("Expected evidence object")
    return value


def _date(value, today):
    day = date.fromisoformat(value)
    if day > today:
        raise ValueError("Future evidence")
    return day


def _access(site, cohort, today):
    from francis_business import _valid_status

    day = _date(site["observed"], today)
    status = site["status"]
    if not _valid_status(status):
        raise ValueError("Invalid access data")
    if (today - day).days > 1 or "closed" not in status.values():
        return Finding(
            "atom_refresh",
            26,
            "refresh the evidence for ATOM access",
            f"The {day} public notice cannot establish current access.",
            "The signup path may already work even if the notice is inconclusive.",
            "Check the current public wording against a new account in a test environment.",
            "A dated test that reaches the first build would shift my focus to repeat use.",
        )
    steps = {"signup": (1, "signup"), "checkout": (2, "subscription checkout"), "download": (3, "download")}
    step = next(k for k in steps if status[k] == "closed")
    index, label = steps[step]
    fact = f"ATOM’s public notice on {day} lists {label} as closed."
    if status["target"] != "unknown":
        fact += f" The launch target is {status['target']}."
    if cohort and cohort[1][index]:
        start, counts = cohort
        event = {1: "signed up", 2: "paid", 3: "activated"}[index]
        return Finding(
            "atom_conflict",
            91 if start >= day else 61,
            f"reconcile the ATOM {label} notice with reported use",
            f"{fact} In the group starting {start}, {counts[index]} {event}.",
            "An invitation, an earlier entry date or a different account path could explain both reports.",
            "Compare the access route and observation dates for this group with the public path.",
            "If the group used a separate route, evaluate its results separately from public access.",
        )
    return Finding(
        "atom_access",
        55,
        f"find out whether ATOM’s {label} gate is intentional",
        fact + " The cause and actual service health are unverified.",
        "A planned private pilot could make a closed public route appropriate.",
        f"Compare the intended release plan with a test of {label} on the intended route.",
        "If the public gate is deliberate, prioritize the pilot’s first completed build.",
    )


_PHASES = ("visits", "signups", "payments", "activations", "first builds")
_CHECKS = (
    ("verify ATOM signup", "Check how a new visitor finds the signup form and completes it."),
    (
        "check the ATOM subscription step",
        "Compare the displayed offer with the test checkout and resulting entitlement.",
    ),
    ("check whether paid users can activate ATOM", "Try a test license and clean download on a fresh device."),
    ("check what stops a first ATOM build", "Run a sample build after activation and check the handoff."),
)


def _funnel(row, today):
    start = _date(row["start"], today)
    counts = row["counts"]
    if (
        type(counts) is not list
        or len(counts) != 5
        or any(type(x) is not int or not 0 <= x <= 10**9 for x in counts)
        or any(b > a for a, b in zip(counts, counts[1:]))
    ):
        raise ValueError("Invalid customer group")
    if not counts[0] or (today - start).days > 30:
        result = Finding(
            "atom_cohort",
            30,
            "establish a current ATOM baseline",
            f"The group starting {start} records {counts[0]} visits and {counts[-1]} first builds.",
            "A long-running group or missing visit counts could hide recent progress.",
            "Measure one new group from first visit to completed build over a fixed interval.",
            "A recent group with visits would let me compare where progress slows.",
        )
    elif counts[0] == counts[-1]:
        result = Finding(
            "atom_repeat",
            43 if counts[0] < 10 else 68,
            "test whether ATOM customers return for another build",
            f"All {counts[0]} recorded visitors in the group starting {start} reached a first build.",
            "A handpicked group or extensive setup help could explain the initial results.",
            "Track repeat builds and support time over the next week for this group.",
            "If another group cannot finish a first build, revisit onboarding before retention.",
        )
    else:
        # A poor rate deep in a funnel can describe fewer people than a smaller
        # percentage loss earlier. Keep that competing explanation visible.
        pairs = list(zip(counts, counts[1:]))
        rate, i = min((Fraction(b, a), i) for i, (a, b) in enumerate(pairs) if a)
        peak = max(range(4), key=lambda j: counts[j] - counts[j + 1])
        a, b = pairs[i]
        focus, test = _CHECKS[i]
        if a < 10:
            counter = f"Only {a} reached this step. Timing or one unusual user could change the result."
        elif counts[peak] - counts[peak + 1] > a - b:
            counter = f"The larger absolute gap is {_PHASES[peak]} to {_PHASES[peak + 1]} at {counts[peak] - counts[peak + 1]} people."
        else:
            counter = "People may still be completing this step. The counts alone cannot identify a cause."
        result = Finding(
            "atom_cohort",
            (48 if a < 10 else 68) + int((1 - rate) * 16),
            focus,
            f"In the ATOM group starting {start}, the lowest step was {_PHASES[i]} to {_PHASES[i + 1]} ({b} of {a}).",
            counter,
            test,
            "If another comparable group has a different weakest step, reassess the cause.",
        )
    return (start, counts), result


def _offers(root, today):
    # A join on the unique cumulative report reads only numbers and dates.
    with ventures._open(root) as db:
        if db is None:
            return []
        ranked = []
        for ident, reviews, count, stamp in db.execute(
            """SELECT v.id,v.views,v.interested,o.observed_at FROM venture v
               LEFT JOIN observation o ON (o.venture_id,o.views,o.interested)=(v.id,v.views,v.interested)
               WHERE v.paused=0"""
        ):
            if not (0 < ident < 10**12 and 0 <= count <= reviews <= 1_000_000):
                raise ValueError("Invalid venture counts")
            day = None
            if reviews:
                day = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone().date()
                if day > today:
                    raise ValueError("Future venture report")
            # Use the existing ten-review, one-in-five triage rule.
            if day and (today - day).days > 30:
                score = 31
            elif reviews < 10:
                score = 34 + reviews
            elif count * 5 < reviews:
                score = 49
            else:
                score = 65 + 24 * count // reviews
            ranked.append((score, count, reviews, -ident, day))
    ranked.sort(reverse=True)
    results = []
    for i, (score, count, reviews, neg, day) in enumerate(ranked[:3]):
        tag = f"draft #{-neg}"
        evidence = (
            f"For {tag}, {count} of {reviews} reviewers expressed interest as of {day}."
            if day
            else f"No reviewer counts have been reported for {tag}."
        )
        if len(ranked) > 1:
            _, other_count, other_reviews, other_neg, _ = ranked[1 if i == 0 else 0]
            evidence += f" Draft #{-other_neg} has {other_count} of {other_reviews} interested."
        if day and (today - day).days > 30:
            fields = (
                f"recheck demand for {tag}",
                "The old audience may have had a need that has since passed.",
                "Compare a fresh group of ten reviewers with the original results.",
                "If at least two of ten are interested, estimate the cost of a pilot.",
            )
        elif reviews < 10:
            fields = (
                f"test the buyer’s need behind {tag}",
                "A small sample can reflect who saw the offer more than its usefulness.",
                "Show a sample to ten distinct reviewers and count explicit requests to try it.",
                "If fewer than two of ten are interested, reconsider the buyer or problem.",
            )
        elif count * 5 < reviews:
            fields = (
                f"challenge the audience assumption for {tag}",
                "The offer may have been unclear even to the right audience.",
                "Compare two descriptions of the same offer with separate, similar groups.",
                "If both attract fewer than two requests per ten reviewers, reconsider the underlying need.",
            )
        else:
            fields = (
                f"test whether {tag} merits a pilot",
                "Expressed interest may disappear once cost and effort are clear.",
                "Estimate delivery time and cost for one sample and test willingness to use it again at that cost.",
                "If nobody would repeat at a sustainable price, pause expansion.",
            )
        results.append(Finding(f"venture_{-neg}", score, fields[0], evidence, *fields[1:]))
    return results


def collect(root: Path, *, today: date) -> list[Finding]:
    """Prioritize fresh gaps and alternative explanations from operator-local evidence."""
    findings = []
    try:
        ventures._private(root, True)
    except FileNotFoundError:
        pass
    else:
        try:
            group = _read(root / "cohort.json")
            cohort = None
            if group is not None:
                cohort, finding = _funnel(group, today)
                findings.append(finding)
            site = _read(root / "public.json")
            if site is not None:
                findings.append(_access(site, cohort, today))
            findings.extend(_offers(root, today))
        except (TypeError, KeyError, OverflowError, sqlite3.Error, RecursionError) as exc:
            raise ValueError("Incomplete evidence") from exc
    if not findings:
        findings.append(
            Finding(
                "baseline",
                15,
                "establish which outcome needs attention first",
                "No current customer group, public notice or active draft is available here.",
                "You may already have results elsewhere or a more urgent priority.",
                "Compare one ATOM signup attempt with one candidate buyer’s need before picking a direction.",
                "Recent usage or a measurable obstacle would give me a stronger lead.",
            )
        )
    return sorted(findings, key=lambda f: (-f.score, f.key))
