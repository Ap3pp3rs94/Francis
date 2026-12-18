"""Synthetic tasks for the internal check before a local answer.

Each pair describes a different interpretation of a request in the same
skill. Labels specify which detail to check first, never the answer itself.
The assessment has separate scenarios, wording and subjects.
"""

from dataclasses import dataclass
from datetime import date
from random import Random


@dataclass(frozen=True)
class Skill:
    distinction: tuple[str, str]
    checks: tuple[str, str]
    study: tuple[tuple[str, str], ...]
    exam: tuple[tuple[str, str], ...]


SKILLS = {
    "correction": Skill(
        ("apply a confirmed edit", "preserve or restore an earlier value"),
        (
            "Trace the most recent confirmed edit to its exact subject and field. Leave everything else intact.",
            "Check the last confirmed value before the proposed edit. Protect it where the user kept or restored it.",
        ),
        (
            ("Correction, move {x} from {a} to {b}.", "Correction, keep {x} at {a} despite the suggestion of {b}."),
            ("I changed my mind. Use {b} for {x} instead of {a}.", "I changed my mind. Undo the switch of {x} to {b}."),
            ("Rename {x} to {b} starting today.", "Keep the original name for {x} unchanged."),
            ("Actually, make the {x} label {b} now.", "Actually, go back to the old {x} label."),
            ("I meant {b}, not {a}, for {x}.", "I meant the original {x} setting. Disregard {b}."),
            ("From now on put {x} in {b}.", "From now on leave {x} where it was before {b}."),
        ),
        (
            (
                "Correction. We settled on {b} as the new owner of {x}.",
                "Correction. The transfer of {x} to {b} was only a possibility.",
            ),
            ("I meant to replace the {x} code with {b}.", "I meant to retain the {x} code we had before {b}."),
            (
                "Actually, make {b} the final destination for {x}.",
                "Correction, revert the destination for {x} to the initial one.",
            ),
        ),
    ),
    "constraints": Skill(
        ("filter membership", "verify sequence or output shape"),
        (
            "Check membership first. Remove every excluded item and retain each required one before formatting.",
            "Check the requested order, fields and length on the finished answer. Keep all required items.",
        ),
        (
            ("Format a list without {x}.", "Format the list in reverse order starting with {x}."),
            ("Make bullets for all except {a}.", "Make two bullets with {a} last."),
            ("Return only JSON omitting {b}.", "Return only JSON with {b} before {a}."),
            ("Requirements for {x} exclude {a} and {b}.", "Requirements for {x} put {a} after {b}."),
            ("For the {x} format, remove {a}.", "For the {x} format, sort alphabetically."),
            ("Keep only items marked {b} in the bullet points.", "Give {b} first in the bullet points."),
        ),
        (
            (
                "Meet the constraints by dropping {x} from the shortlist.",
                "Meet the constraints by placing {x} at the end.",
            ),
            ("Give me bullets. Skip names belonging to {a}.", "Give me bullets. Lead with the names belonging to {a}."),
            ("Format the table with no entries for {b}.", "Format the table with {b} in the rightmost column."),
        ),
    ),
    "numbers": Skill(
        ("combine quantities or adjust a total", "split a quantity or check its unit"),
        (
            "Check each factor and whether a change happens once or per group before adding it to the total.",
            "Verify the requested unit, divisor and any remainder. Recombine the parts to check the result.",
        ),
        (
            ("Calculate {n} lots of {k} plus one spare.", "Calculate full lots of {k} from {n} pieces."),
            ("How many tiles in {k} boxes of {n}?", "How many boxes of {k} can I fill with {n} tiles?"),
            ("What is the total for {n} plus {k}?", "What is the amount per group for a total of {n} in {k} groups?"),
            ("Calculate {k} times {n} less two overall.", "Calculate {n} divided by {k} with the remainder."),
            ("How much for {n} items at {k} each?", "How much each when {k} items cost {n}?"),
            ("Add up {k} pairs of {n} units.", "Convert {n} units to packs of {k}."),
        ),
        (
            (
                "Calculate the combined count of {k} stacks containing {n} each.",
                "Calculate how to share {n} between {k} people.",
            ),
            (
                "How many cards after {n} decks of {k} lose one card overall?",
                "How many cards remain loose after packing {n} in decks of {k}?",
            ),
            (
                "Find the total cost of {n} tickets at {k} per ticket.",
                "Find the cost per ticket when {k} tickets total {n}.",
            ),
        ),
    ),
    "evidence": Skill(
        ("locate direct support", "separate plans and attempts from results"),
        (
            "Match each claim to the exact record supporting it. Say which evidence is unavailable.",
            "Check whether each record is a plan, an attempt or a verified outcome. Do not promote predictions to results.",
        ),
        (
            ("Cite the record supporting {x}.", "Verify whether a plan for {x} proves it happened."),
            ("Find evidence for the {x} finding.", "Is an estimate evidence that {x} succeeded?"),
            ("Verify the exact source of {a}.", "Verify whether starting {a} means it passed."),
            ("What are the sources for {b}?", "Which claims about {b} remain unverified?"),
            ("Check the citations for {x}.", "Is a proposal for {x} evidence of delivery?"),
            ("Where did the {a} figure come from?", "Can an attempt confirm whether {a} worked?"),
        ),
        (
            ("Give the original evidence behind the {x} claim.", "Is a forecast enough to verify the outcome of {x}?"),
            ("Cite the document recording {a}.", "Is a test launch evidence that {a} finished?"),
            ("Verify a quotation attributed to {b}.", "Verify if the planned release of {b} went ahead."),
        ),
    ),
    "reference": Skill(
        ("identify the entity or owner", "resolve a version or relative position"),
        (
            "Bind every detail to its named subject. Check for a similar entity before joining facts.",
            "Resolve relative words against the ordered versions or dates. Check which revision is in scope.",
        ),
        (
            ("Which project does {a} refer to?", "Which version of {a} came later?"),
            ("Which person owns {x}?", "Use the earlier version of {x}."),
            ("Which of {a} and {b} belongs to {x}?", "Use the second option for {x}."),
            ("Which project has the {b} tag?", "Which version was {b} before the revision?"),
            ("Who are you referring to by {a}?", "Use the original plan for {a}."),
            ("Which person is named {x}?", "Which version of {x} came first?"),
        ),
        (
            ("Which of the teams is responsible for {x}?", "Which of the two drafts for {x} is newer?"),
            ("Identify which person signed {a}.", "Find the earlier version of {a}."),
            ("Which project carries the {b} mark?", "Pick the first option from the {b} list."),
        ),
    ),
    "capability": Skill(
        ("verify access or limits", "verify learning or execution"),
        (
            "Check the exact tools and permissions available in this interface. Do not infer access from a name.",
            "Separate what I can do from what I have actually done. Check the local record before claiming a result.",
        ),
        (
            ("Can you edit all my files?", "Can you learn from feedback?"),
            ("What tools do you have?", "How does your nightly practice work?"),
            ("Can you create images?", "Can you train yourself?"),
            ("Can you use my microphone?", "Can you improve over time?"),
            ("What are your limits?", "Can you change your model weights?"),
            ("Can you send emails?", "Do you learn between chats?"),
        ),
        (
            ("Which permissions do you have?", "How do you learn from your mistakes?"),
            ("Can you access my files?", "Can you update your own weights?"),
            ("What are you allowed to do?", "Can you learn on your own?"),
        ),
    ),
}


def examples(day, topic, *, exam):
    skill = SKILLS[topic]
    rng = Random(f"skill-v1/{date.fromisoformat(day)}/{topic}/{exam}")
    words = (
        ("Aster", "Mint", "Cedar", "Violet", "Oak", "Lake")
        if exam
        else ("Amber", "Quartz", "Rain", "Cloud", "Sky", "Elm")
    )
    for a, b in skill.exam if exam else skill.study:
        ring = rng.sample(words, len(words))
        sizes = rng.sample(range(35, 56) if exam else range(13, 30), 4)
        contexts = rng.sample(
            ("here", "on my computer", "in Reply", "on this Spark", "right now", "on my desktop", "for me"), 4
        )
        for j in range(4):
            x, y, z = ring[j : j + 3]
            values = dict(x=x, a=y, b=z, n=sizes[j], k=rng.randint(4, 9))
            prefix = ("", "Francis, ", "Hey Francis, ", "So ")[j] if topic == "capability" else ""
            for label, text in ((True, a), (False, b)):
                body = text.format(**values)
                if topic == "capability":
                    body = prefix + body.removesuffix("?") + " " + contexts[j] + "?"
                yield body, label


def training(day, topic, source=""):
    today = list(examples(day, topic, exam=False))
    if not source:
        return today
    # Preserve the six templates, class balance and 48-example budget.
    # A previously studied pair replaces one pair only when both are new.
    old = list(examples(source, topic, exam=False))
    present = {q for q, _ in today}
    for start in range(0, 48, 8):
        for j in range(start, start + 6, 2):
            pair = old[j : j + 2]
            if not any(q in present for q, _ in pair):
                today[start + 6 : start + 8] = pair
                break
    return today


def prompt(topic, body):
    a, b = SKILLS[topic].distinction
    return f"I am Francis. Which check matters first for this request? A to {a}, B to {b}.\nRequest: {body}\nChoice:"
