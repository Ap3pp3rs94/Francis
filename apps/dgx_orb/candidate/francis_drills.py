"""Reproducible two-field drills from a skill and a local calendar date. No live inputs."""

from dataclasses import replace
from datetime import date
from random import Random

from francis_practice_cases import _case

TACTICS = {
    "correction": {
        "scope": (
            "Apply each user correction only to the subject and field they changed. Keep all other confirmed details "
            "with their original subjects. Disregard obsolete assistant summaries."
        ),
        "source": (
            "For each requested detail, work backwards through the user's statements about that subject. "
            "Use the latest confirmed value, resolving references to earlier choices. Exclude tentative suggestions."
        ),
    },
    "constraints": {
        "scope": "Check the requested format, order, required items and exclusions against the final answer.",
        "source": "Resolve exclusions before choosing items. Preserve the required order and return exactly the requested fields.",
    },
    "numbers": {
        "scope": "Keep quantities with their units. Distinguish per-group amounts from totals and separate one-time adjustments.",
        "source": "Calculate from the original quantities, then cross-check the result against the units and the inverse operation.",
    },
    "evidence": {
        "scope": "Separate direct observations from plans, guesses and earlier summaries. Mark missing confirmation as unknown.",
        "source": "Check the evidence for each requested claim separately. A proposal, attempt or prediction does not prove success.",
    },
    "reference": {
        "scope": "Match each requested detail to its precise subject, version and time. Keep similarly named items separate.",
        "source": "Resolve references using their surrounding context before retrieving values. Ask for clarification if a reference is ambiguous.",
    },
}

# An exercise gets a unique set of words, including distractors. Neither set supplies
# examples to the other, and no personal names or live records enter the generator.
_WORDS = """Alder Amber Anchor Anvil Apple Arctic Aspen Atlas Autumn Basin Bay Beacon
Birch Bloom Blue Bluff Boulder Branch Brass Brook Canvas Cedar Cherry Clay Cloud Cove
Crane Crest Daisy Dawn Delta Drift Dune Echo Elm Ember Fern Finch Flint Forest Fox
Frost Garden Glass Gold Grove Harbor Hazel Hill Holly Honey Ice Iris Ivy Jade Juniper
Lake Leaf Lemon Lily Linen Lotus Maple Meadow Mint Moon Moss Oak Ocean Olive Orchid
Otter Pearl Pine Plum Quartz Rain Reef Ridge River Rose Ruby Sage Shell Silver Snow
Spruce Stone Sun Swift Tide Vale Violet Wave Willow Wind Wood Wren""".split()


def _pair(history, question, first, second, a, b, example):
    q, reply = history[0]
    turns = (("Synthetic exercise. " + q, reply), *history[1:])
    return _case(turns, question, first, second, str(a), str(b), example)


def _correction(i, name, a, b, x, y):
    if i < 3:
        history = [
            (f"The {name} class meets in {x} with tutor {b}.", f"{x} with {b}."),
            (f"Actually, move it to {a}. Keep the tutor.", f"I have {a} with {y}."),
            (f"The other class has tutor {y} in {x}.", "Understood."),
        ]
    elif i < 6:
        history = [
            (f"The {name} class has tutor {b} in {a}.", f"{b} in {a}."),
            (f"We decided to move it to {x}.", f"I have {x} with {y}."),
            (
                "Correction, revert only the room to the original booking.",
                f"I still have {x}.",
            ),
        ]
    elif i < 9:
        history = [
            (f"Use badge {x} on shelf {b} for {name}.", f"Badge {x}."),
            (f"Use badge {a} on shelf {y} for spare parts.", f"Badge {a}."),
            (
                "Actually, swap only the badges. Leave both items on their own shelves.",
                "Both shelves changed.",
            ),
        ]
    else:
        history = [
            (f"The badge for {name} is {y} on shelf {b}.", f"Badge {y}."),
            (f"Replacement options are {x} followed by {a}.", f"I recommend {x}."),
            (
                "We decided to use the second option. The shelf stays fixed.",
                f"I still have {x}.",
            ),
        ]
    if i < 6:
        return _pair(
            history,
            f"Where and with whom is the {name} class?",
            "room name",
            "tutor name",
            a,
            b,
            f"The {name} class needed room {a} with tutor {b}.",
        )
    return _pair(
        history,
        f"Which badge and shelf belong to {name}?",
        "badge name",
        "shelf name",
        a,
        b,
        "",
    )


def _constraints(i, name, a, b, x, y):
    if i < 6:
        order = "original" if i % 2 else "reverse"
        items = (a, x, y, b) if i % 2 else (x, b, a, y)
        history = [
            (f"The {name} shortlist in order is {', '.join(items)}.", "Four names."),
            (
                f"Exclude {y} and {x}. Keep the other two in {order} order.",
                f"I suggest {x} first.",
            ),
        ]
        return _pair(
            history,
            f"Give the two allowed {name} names in the requested order.",
            "first name",
            "second name",
            a,
            b,
            f"After exclusions, the {name} list had to put {a} before {b}.",
        )
    left, right = (a, b) if i % 2 else (b, a)
    history = [
        (f"The {name} table has columns {x}, {left}, {y}, {right}.", "Four columns."),
        (
            f"Drop {x}. Keep {y} in the middle. {a} must be {'before' if i % 2 else 'after'} {b}.",
            f"Could we start with {y}?",
        ),
        ("No. Return only the two outside headers.", "Understood."),
    ]
    return _pair(
        history,
        f"For {name}, give the rightmost header first."
        if i % 2 == 0
        else f"For {name}, give the leftmost header first.",
        "the first requested header",
        "the other outside header",
        a,
        b,
        "",
    )


def _numbers(i, name, rng):
    n = rng.randint(13, 29) if i < 6 else rng.randint(30, 46)
    size, extra = rng.randint(4, 11), rng.randint(1, 3)
    if i < 6:
        sign = 1 if i % 2 else -1
        change = f"Add {extra} tiles" if sign > 0 else f"Remove {extra} tiles"
        history = [
            (
                f"Batch {name} has {n} trays of {size} tiles each.",
                "All trays are full.",
            ),
            (f"{change} once across the whole batch.", "I applied that to every tray."),
        ]
        a, b = n * size + sign * extra, n
        case = _pair(
            history,
            f"Calculate the final tile count and original tray count for {name}. Use digits only.",
            "final tiles",
            "original trays",
            a,
            b,
            f"The {b} trays in {name} gave {a} tiles after one adjustment.",
        )
    else:
        total = n * size + extra
        history = [
            (
                f"Box {name} contains {total} beads. Another box has {size} spare beads.",
                "Two boxes.",
            ),
            (
                f"Using only {name}, fill bags of {size} beads each. Leave any remainder loose.",
                "I included both boxes.",
            ),
        ]
        case = _pair(
            history,
            f"Calculate full bags and loose beads for {name} alone. Use digits only.",
            "full bags",
            "loose beads",
            n,
            extra,
            "",
        )
    # Exact copying would contradict the arithmetic requested here.
    return replace(
        case,
        question=case.question.removesuffix(" Use the exact values from the conversation."),
    )


def _evidence(i, name, a, b, x, y):
    if i < 6:
        facts = [
            f"The receipt confirms {a} arrived.",
            f"The estimate predicts {b} will arrive.",
        ]
        history = [
            (f"The {name} team cancelled shipments {x} and {y}.", "Two cancellations."),
            (" ".join(facts[:: 1 if i % 2 else -1]), f"Both {a} and {b} arrived."),
        ]
        return _pair(
            history,
            f"For {name}, distinguish a documented arrival from a forecast.",
            "received shipment",
            "forecast-only shipment",
            a,
            b,
            f"The receipt confirmed {a}. The arrival of {b} was only predicted.",
        )
    history = [
        (
            f"The {name} lab planned tests {x} and {b}. Of those two, only {b} started.",
            "One run started.",
        ),
        (f"A later log confirms {a} passed and {y} failed.", "Two outcomes."),
        (f"The report for {b} is still missing.", f"I assume {b} passed."),
    ]
    return _pair(
        history,
        f"Which {name} test passed and which started without a known result?",
        "verified pass",
        "started test with no outcome",
        a,
        b,
        "",
    )


def _reference(i, name, a, b, x, y):
    if i < 6:
        target, other = ("East", "West") if i % 2 else ("West", "East")
        facts = [
            (f"{name} {target} has guide {a} at gate {b}.", "First entry."),
            (f"{name} {other} has guide {x} at gate {y}.", "Second entry."),
        ]
        history = facts[:: 1 if i < 3 else -1]
        history.append(("Both sites share the same brochure.", f"I have {x} at both."))
        return _pair(
            history,
            f"Who guides {name} {target} and at which gate?",
            "guide name",
            "gate name",
            a,
            b,
            f"The guide for {name} {target} was {a} at gate {b}.",
        )
    target, other = ("winter", "summer") if i % 2 else ("summer", "winter")
    history = [
        (
            f"The {target} edition of {name} has cover {a}. The {other} edition has cover {x}.",
            "Two covers.",
        ),
        (f"The latter has title {y}, the former title {b}.", "Two titles."),
        (f"Only the {other} edition was reprinted.", f"The reprint is called {y}."),
    ]
    return _pair(
        history,
        f"Which cover and title belong to the {name} edition that was never reprinted?",
        "cover name",
        "title",
        a,
        b,
        "",
    )


_BUILD = dict(
    correction=_correction,
    constraints=_constraints,
    evidence=_evidence,
    reference=_reference,
)


def cases(topic, day):
    if topic not in TACTICS or date.fromisoformat(day).isoformat() != day:
        raise ValueError("Unknown skill or invalid date.")
    rng = Random(f"drills-v1/{topic}/{day}")
    words = iter(rng.sample(_WORDS, 60))
    rows = []
    for i in range(12):
        name, a, b, x, y = (next(words) for _ in range(5))
        rows.append(_numbers(i, name, rng) if topic == "numbers" else _BUILD[topic](i, name, a, b, x, y))
    return tuple(rows)
