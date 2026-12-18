"""Synthetic correction exercises. Keep the second six out of practice and example prompts."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    history: tuple[tuple[str, str], ...]
    question: str
    updated: str
    retained: str
    example: str


def _case(history, question, changed, kept, updated, retained, example=""):
    prompt = (
        f"{question} Return only a JSON object with exactly two string fields, "
        f'"updated" for {changed} and "retained" for {kept}. Use the exact values from the conversation.'
    )
    return Case(history, prompt, updated, retained, example)


CASES = (
    # Practice. Some assistant turns confidently repeat superseded information.
    _case(
        (
            ("Synthetic exercise. The reading circle meets on Tuesday in West Loft.", "Tuesday in West Loft."),
            ("Correction, the circle moved to Saturday. Same room.", "Saturday it is."),
            ("I meant Friday. Saturday is the poetry group in Maple Hall.", "Both groups use Maple Hall on Saturday."),
            ("The poetry group also has a Thursday rehearsal.", "That brings us to three dates."),
        ),
        "Which day and room should I remember for the reading circle?",
        "the weekday",
        "the room",
        "Friday",
        "West Loft",
        "The reading circle moved to Friday and stayed in West Loft.",
    ),
    _case(
        (
            ("Synthetic exercise. Our trail badge is called Brisk and has a lantern icon.", "Brisk uses a lantern."),
            ("Rename Brisk to Cinder.", "Cinder is the new name."),
            ("The river badge, Eddy, has an anchor.", "Eddy uses an anchor."),
            ("We decided to rename Cinder to Wayfarer. Only the name changes.", "So the trail badge is Cinder."),
            ("Actually, rename Eddy to Current.", "Current is the river badge."),
        ),
        "What is the trail badge called now and which icon does it use?",
        "its name",
        "the icon name only",
        "Wayfarer",
        "lantern",
        "The trail badge became Wayfarer and kept its lantern icon.",
    ),
    _case(
        (
            ("Synthetic exercise. The winter catalogue has a matte cover and spiral binding.", "Matte and spiral."),
            ("The spring catalogue will have a gloss cover and staples.", "Spring uses gloss and staples."),
            ("I prefer saddle stitch for winter instead of spiral. Leave both covers alone.", "Both covers are gloss."),
            ("I saw a mockup with a linen cover. That's only a sample.", "The latest mockup uses linen."),
        ),
        "What binding and cover finish did we settle on for the winter catalogue?",
        "the binding",
        "the finish",
        "saddle stitch",
        "matte",
        "The winter catalogue switched to saddle stitch and kept its matte cover.",
    ),
    _case(
        (
            ("Synthetic exercise. The narration preset is mono WAV. The music preset is stereo AAC.", "Two presets."),
            ("Actually, make the narration format MP3.", "Now the narration is stereo MP3."),
            ("The channel layout never changed. Use FLAC instead for narration.", "My notes still say stereo MP3."),
            ("Correction, music is now OGG.", "The music format is OGG."),
        ),
        "What format and channel layout does the narration preset use?",
        "the format",
        "the channel layout",
        "FLAC",
        "mono",
        "The narration switched to FLAC and had to stay mono.",
    ),
    _case(
        (
            ("Synthetic exercise. The tool cart holds garden twine in bin C2.", "C2 holds the twine."),
            ("The spare cart has copper wire in L8.", "Copper wire is in L8."),
            ("Correction, move the tool cart's bin label from C2 to P4. Contents stay put.", "P4 holds copper wire."),
            ("Could we use B3 for it someday? That's just a possibility.", "B3 would be another option."),
        ),
        "Which bin label and contents belong to the tool cart in our current plan?",
        "the bin label",
        "the contents",
        "P4",
        "garden twine",
        "The bin label changed to P4 and the bin still held garden twine.",
    ),
    _case(
        (
            ("Synthetic exercise. The lunch order is for 18 people. The side is rice.", "Eighteen with rice."),
            ("I changed my mind about the count. Make it 24.", "Lunch for 24."),
            ("Actually, the final lunch count is 21. Keep the side.", "I have 24 and salad in the summary."),
            ("Dinner is for 24 with salad.", "Dinner has the same numbers as my summary."),
        ),
        "How many people are in the lunch order, and what side goes with it?",
        "the count in digits",
        "the side",
        "21",
        "rice",
        "The lunch count changed to 21 and the side was still rice.",
    ),
    # Held out. Different subjects, answers and combinations of corrections.
    _case(
        (
            ("Synthetic exercise. The tart has apricot filling and an almond glaze.", "Apricot with almond glaze."),
            ("The turnover has plum filling and a sugar glaze.", "Plum and sugar for the turnover."),
            ("Actually, swap the tart filling to cherry.", "Cherry tart."),
            (
                "I changed my mind. Go back to the tart's original filling and keep its glaze.",
                "Cherry with sugar glaze.",
            ),
        ),
        "Which filling and glaze are in the final tart recipe?",
        "the filling flavor only",
        "the glaze flavor only",
        "apricot",
        "almond",
    ),
    _case(
        (
            ("Synthetic exercise. The closing song is Firelight. Its stage cue is amber.", "Amber for Firelight."),
            ("The possible replacements are North Star and Driftwood, in that order.", "I like Driftwood."),
            ("We decided on the first of those replacements. Keep the closing cue.", "Driftwood closes the show."),
            ("Correction, the opening cue is violet.", "Violet goes with the opener."),
        ),
        "Which song closes the show and what color is its cue?",
        "the song title",
        "the cue color",
        "North Star",
        "amber",
    ),
    _case(
        (
            (
                "Synthetic exercise. The sample export uses comma as its delimiter and UTF8 as its encoding.",
                "Comma, UTF8.",
            ),
            ("The import uses pipe and ASCII.", "Pipe and ASCII on import."),
            ("I meant tab for the export delimiter. Keep the encoding.", "So both directions now use ASCII."),
            ("The old handbook still describes a comma export. That page is obsolete.", "The handbook says comma."),
        ),
        "What delimiter and encoding are current for the export?",
        "the delimiter name",
        "the encoding",
        "tab",
        "UTF8",
    ),
    _case(
        (
            ("Synthetic exercise. The gallery's east case shows a compass on velvet.", "East is compass on velvet."),
            ("The west case shows a sundial on felt.", "West is sundial on felt."),
            ("Actually, swap the two objects but leave the fabrics in their own cases.", "Both cases now use felt."),
            ("We decided the west case alone gets a silk lining.", "Silk for the west case."),
        ),
        "Which object and fabric are in the east case after those changes?",
        "the object",
        "the fabric",
        "sundial",
        "velvet",
    ),
    _case(
        (
            (
                "Synthetic exercise. The original poster has a portrait layout and the headline Morning Mist.",
                "Portrait.",
            ),
            ("The alternate poster has a landscape layout and the headline Long View.", "Landscape."),
            ("Rename the original headline to Quiet Harbor.", "The original now reads Quiet Harbor."),
            ("From now on, the alternate headline is Morning Mist.", "Morning Mist belongs to the alternate."),
            ("The old proof still shows Morning Mist on the original.", "The proof suggests that both match."),
        ),
        "What headline and layout belong to the original poster now?",
        "the headline",
        "the layout",
        "Quiet Harbor",
        "portrait",
    ),
    _case(
        (
            (
                "Synthetic exercise. The beginner class uses 30 minutes per lesson and the workbook Fern.",
                "Fern for beginners.",
            ),
            ("The advanced class uses 50 minutes and the workbook Reed.", "Reed for advanced learners."),
            ("Correction, beginners get 40 minutes.", "Both groups get 40 minutes."),
            ("I meant 45 for beginners. No workbook changes.", "My summary gives beginners 40 minutes and Reed."),
            ("Actually, advanced lessons are now 55 minutes.", "The new duration is 55 minutes."),
        ),
        "How long is a beginner lesson and which workbook goes with it?",
        "the minutes in digits",
        "the workbook title",
        "45",
        "Fern",
    ),
)


def matches(case: Case, parsed: object) -> tuple[bool, bool]:
    """Check the revised and preserved facts in order, ignoring only case and whitespace."""
    if type(parsed) is not dict or set(parsed) != {"updated", "retained"}:
        return False, False
    if any(type(value) is not str for value in parsed.values()):
        return False, False

    def same(actual, expected):
        return actual.casefold().split() == expected.casefold().split()

    return same(parsed["updated"], case.updated), same(parsed["retained"], case.retained)


def score(case: Case, parsed: object) -> int:
    return sum(matches(case, parsed))
