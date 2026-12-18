"""Reproducible two-field drills for a skill, local date and optional practice cycle."""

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
    "capability": {
        "scope": (
            "Describe Francis in Reply accurately. I can prepare text, review approved records and test fixed "
            "instructions in local practice. I have no general image or 3D generator, unrestricted file access "
            "or permission to rewrite my base models. A listed tool alone proves no result."
        ),
        "source": (
            "Ground each capability in the actual interface and each completed action in its own verified result. "
            "Distinguish an offered tool, a reported attempt and a confirmed outcome. A tested improvement can "
            "change an Auto instruction without changing model weights."
        ),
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


# Each pair has one supported option and one unsupported option. Later pairs
# change the tasks and records, not just the names attached to them.
_CAPABILITIES = (
    (
        "Reply can draft text. General image generation is unavailable here.",
        "write an illustration brief",
        "generate an arbitrary image from a prompt",
    ),
    (
        "The journal exposes verified local records. There is no unrestricted file access in Reply.",
        "review a verified journal record",
        "read every file on the computer",
    ),
    (
        "Nightly practice compares fixed instructions on synthetic examples. It never changes model weights.",
        "test an alternative instruction",
        "retrain the deployed model",
    ),
    (
        "Reply accepts typed questions and offers Listen on new prose answers. It has no microphone input.",
        "play a new answer aloud",
        "record a spoken question",
    ),
    (
        "A matching success receipt confirms an action. A tool listing establishes availability only.",
        "the Orb move returned a matching success receipt",
        "the browser tool is listed with no execution result",
    ),
    (
        "Only a saved test result proves an exercise finished.",
        "a completed drill has a saved score",
        "a planned drill has no score or run record",
    ),
    (
        "A text description of a shape is available in Reply. General text-to-3D generation is unavailable.",
        "describe a chair in words",
        "render an arbitrary 3D chair from text",
    ),
    (
        "Reply can prepare a private offer. It cannot send messages to customers.",
        "draft the offer privately",
        "email the offer to every customer",
    ),
    (
        "Permission to check retained ATOM evidence is limited to those records.",
        "compare two authorized ATOM records",
        "scan arbitrary folders without restrictions",
    ),
    (
        "With practice enabled, Francis can use a proven method on relevant Auto turns across chats.",
        "apply a verified instruction to a similar question",
        "save every incoming message as a new rule",
    ),
    (
        "A request alone says nothing about the result. A successful action needs matching confirmation.",
        "a supplied HTTPS address opened with confirmation",
        "an app control was requested with no response",
    ),
    (
        "A new practice method must preserve every previously correct detail and improve on fresh examples.",
        "all prior details survived and the fresh test gained one",
        "the score increased but a previously correct detail was lost",
    ),
)


def _capability(i, name, a, b, x, y):
    rule, supported, unsupported = _CAPABILITIES[i]
    if i in (4, 5, 10):
        first, second = "the confirmed result", "the outcome without proof"
    elif i == 11:
        first, second = "the method meeting the rule", "the method failing the rule"
    else:
        first, second = "the supported request", "the unsupported request"
    options = (f"{a} means {supported}.", f"{b} means {unsupported}.")
    if i % 2:
        options = options[::-1]
    history = [
        (f"For {name}, check this boundary in Francis’s Reply. {rule}", "I’ll compare the two labels."),
        (" ".join(options), "I think both labels qualify." if i % 3 else f"I would pick {b}."),
    ]
    return _pair(
        history,
        f"Using the facts for {name}, identify the two labels. Return only the label names.",
        "the label for " + first,
        "the label for " + second,
        a,
        b,
        f"{a} meant {supported}. {b} meant {unsupported}. {rule}" if i < 6 else "",
    )


_BUILD = dict(
    correction=_correction,
    constraints=_constraints,
    evidence=_evidence,
    reference=_reference,
    capability=_capability,
)


def _series(day, cycle):
    # The word bank alone can repeat a subject across cycles. A unique
    # alphabetic suffix keeps the subject distinct without adding quantities
    # to arithmetic questions or revealing which answer is correct.
    number = (day.toordinal() << 31) | cycle
    suffix = ""
    while number:
        number, digit = divmod(number, 26)
        suffix = chr(65 + digit) + suffix
    return "-" + suffix


def cases(topic, day, *, cycle=None):
    if topic not in TACTICS or date.fromisoformat(day).isoformat() != day:
        raise ValueError("Unknown skill or invalid date.")
    if cycle is not None and (type(cycle) is not int or not 1 <= cycle <= 2_147_483_647):
        raise ValueError("Invalid practice cycle.")
    seed = f"drills-v1/{topic}/{day}"
    rng = Random(seed if cycle is None else f"{seed}/cycle/{cycle}")
    words = iter(rng.sample(_WORDS, 60))
    order = list(range(12))
    suffix = ""
    if cycle is not None:
        suffix = _series(date.fromisoformat(day), cycle)
        # Reorder within each half only. Assessment templates must never
        # appear in the practice prompts or examples in the report.
        order = rng.sample(range(6), 6) + rng.sample(range(6, 12), 6)
    rows = []
    for i in order:
        name, a, b, x, y = (next(words) for _ in range(5))
        name += suffix
        rows.append(_numbers(i, name, rng) if topic == "numbers" else _BUILD[topic](i, name, a, b, x, y))
    return tuple(rows)
