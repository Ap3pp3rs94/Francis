"""Pure decision grouping for Shadow Mode and Memory. No storage or dispatch.

Use only with validated Shadow history. Within one workspace and source item,
combine repeated choices while retaining every distinct piece of evidence.
The grouping key contains owner text and must remain local and transient.
"""

from dataclasses import dataclass
from hashlib import sha256
import re
from unicodedata import normalize


# Preserve p2 and p3, including the 64-hex binding and unmodified revision.
# 32-bit domain mark, 96-bit source tag, 128-bit proposal integrity check.
# Older controllers can still read every choice and leave its bytes intact.
_MARK = "f17a5c01"


def bind(case, binding):
    source = case.get("source_key")
    if not source:
        return binding
    if not re.fullmatch("[0-9a-f]{24}", source):
        raise ValueError("Refresh the original source before saving.")
    return _MARK + source + sha256(("binding-1:" + source + ":" + binding).encode()).hexdigest()[:32]


def _source(row):
    binding = row.get("binding", "")
    if type(binding) is str and binding.startswith(_MARK) and re.fullmatch("[0-9a-f]{64}", binding):
        return binding[8:32]
    return None


def current(view, row):
    """Match an immutable decision to this case, never to a displayed title."""
    case = view["items"].get(row["case_id"])
    if not case or row["scope"] != view["scope"]:
        return False
    tag = _source(row)
    if "source_key" not in case:
        # Local plans have a random immutable identifier. Edits change the
        # revision but do not replace that identity.
        return tag is None
    if not case["source_key"]:
        return False
    if tag:
        return tag == case["source_key"]
    # An existing p3 occurrence is itself bound to the board and birth.
    request = row.get("request")
    if request and (request == case.get("request") or request in case.get("request_aliases", ())):
        return True
    if row.get("basis"):
        from francis_workspace import decision_basis

        _, basis = decision_basis(view, row["case_id"], row["recommendation"], row["reason"])
        return basis == row["basis"]
    return False


@dataclass(frozen=True, slots=True, repr=False)
class Group:
    entries: tuple
    matches: tuple
    links: tuple
    advice: tuple


def key(row):
    """Use exact source identity and the full choice, including any prefix."""
    scope, source = row["scope"], row["case_id"]
    if not row["choice"] or row["superseded"]:
        return scope, source, "proposal", row["id"]
    text = normalize("NFC", normalize("NFD", row["choice"]).casefold())
    lifetime = _source(row)
    if not lifetime and scope in ("default", "artcraft-repairs") and not re.fullmatch("local-[0-9a-f]{20}", source):
        # Older board entries have no stable lifetime. A bulk forget must
        # never combine two of them on the strength of a reused ID alone.
        lifetime = ("legacy", row["id"])
    return scope, source, "decision", " ".join(text.split()), lifetime


def group_rows(rows):
    """Preserve Shadow's newest-first order, including ties and clock changes."""
    by_choice = {}
    for row in rows:
        by_choice.setdefault(key(row), []).append(row)
    groups = []
    for identity, bucket in by_choice.items():
        entries = tuple(bucket)
        advice = ()
        if identity[2] == "decision":
            advice = tuple(dict.fromkeys(r["principle"] for r in entries if r["principle"]))
        groups.append(Group(entries, entries, (), advice))
    return tuple(groups)
