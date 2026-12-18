"""Compose instructions from six pairs of practice marks and a previous method."""

import re

# Stable v1 step numbers. Each row checks the first field, second field,
# their association, repeated mistakes, scope and source, respectively.
# These are ordinary conversation checks, independent of the exercise format.
_STEPS = {
    "correction": (
        "apply the latest confirmed change to the named detail",
        "keep untouched details with their original subject",
        "compare the before and after values for each subject",
        "replay the user's changes in order, resolving any reversals",
        "limit each edit to what the user actually changed",
        "check the user's decision against any conflicting summary",
    ),
    "constraints": (
        "remove excluded items before choosing what comes first",
        "check that every required choice survived the filters",
        "compare the final sequence with the requested direction",
        "recheck every requirement against the finished answer",
        "keep the answer within the requested fields and format",
        "start with the user's list and apply each filter in turn",
    ),
    "numbers": (
        "check whether each adjustment applies once or per group",
        "keep original counts separate from calculated quantities",
        "match each result to the requested quantity and unit",
        "reverse the calculation to check the starting amount",
        "separate per-group amounts from changes to the total",
        "recalculate from the supplied quantities and their units",
    ),
    "evidence": (
        "match each reported outcome to a record of that event",
        "keep predictions and attempts separate from confirmed results",
        "check which event each piece of evidence actually supports",
        "recheck each success claim against its supporting facts",
        "mark outcomes as unknown when confirmation is missing",
        "prefer direct observations over a summary that conflicts",
    ),
    "reference": (
        "resolve the exact subject before looking up its details",
        "trace each additional detail back to that same subject",
        "check for details borrowed from a similar name or version",
        "resolve each pronoun from the surrounding sentences",
        "use the requested version, location and time to narrow the match",
        "check the original wording and ask if the reference is still unclear",
    ),
    "capability": (
        "match the request to a feature actually available in Reply",
        "flag unsupported requests and outcomes without confirmation",
        "separate an available tool from a verified result",
        "check each claimed success against its own matching result",
        "distinguish a tested instruction from a change to model weights",
        "check the exact limits of the available tools and permissions",
    ),
}


def valid(key):
    """Only versioned methods are valid here. Legacy tactics have their own lookup."""
    return type(key) is str and re.fullmatch(r"v1\.[0-5]{3}", key) is not None and len(set(key[3:])) == 3


def _steps(topic):
    if type(topic) is not str or topic not in _STEPS:
        raise ValueError("Unknown practice topic.")
    return _STEPS[topic]


def compose(topic, base, prior):
    """Rank checks from the six training pairs alone. This does not grant adoption."""
    _steps(topic)
    if type(base) is not str or not re.fullmatch("[01]{12}", base):
        raise ValueError("Expected six pairs of training marks.")
    if type(prior) is not str or (prior not in ("", "scope", "source") and not valid(prior)):
        raise ValueError("Unknown prior method.")

    old = [int(i) for i in prior[3:]] if valid(prior) else []
    pairs = [base[i : i + 2] for i in range(0, 12, 2)]
    # Two misses warrant checking the association. They cannot prove a swap.
    misses = [pairs.count(pattern) for pattern in ("01", "10", "00")]
    focus = [i for i in (2, 0, 1) if misses[i]]
    focus.sort(key=lambda i: (-misses[i], i in old))
    if max(misses) >= 2:
        focus.insert(1, 3)

    # Preserve useful previous checks after the observed priorities. With
    # clean scores try a complementary check without assuming a failure.
    fallback = [5, 4, 2, 0, 1] if prior == "scope" else [4, 5, 2, 0, 1]
    ranked = list(dict.fromkeys(focus + old + fallback))
    if ranked[:3] == old:
        ranked[2] = ranked[3]
    return "v1." + "".join(str(i) for i in ranked[:3])


def _checks(topic, key):
    steps = _steps(topic)
    if not valid(key):
        raise ValueError("Unknown method.")
    return [steps[int(i)] for i in key[3:]]


def instruction(topic, key):
    return " ".join(check[0].upper() + check[1:] + "." for check in _checks(topic, key))


def describe(topic, key):
    """Primary check in the first person, following 'I’ll '."""
    return _checks(topic, key)[0]
