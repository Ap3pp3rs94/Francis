"""Local Reply model selection. Commands apply only to the current human input.

No profile edits, shared model unloads or inference in the command path. Store
only two short identifiers, never chat text, tool arguments or tool results.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import tempfile

import francis_bolt as bolt
from francis_private_model import MODEL_IDS, MIN_MIB, PrivateModel, PrivateUnavailable as PrivateUnavailable


# Bind host tools to the login account even when tests isolate preferences via HOME.
ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

STATE_DIR = Path.home() / ".local/share/francis/reply-model"
LABEL = {"auto": "Auto", "bolt": "Nemotron Bolt 74B", "qwen": "Qwen 3.8 27B", "flash": "Qwen 3.8 Flash Next 125B"}
HELP = (
    "Use /model auto to let me choose, /model bolt for Nemotron, "
    "/model qwen for Qwen 27B or /model flash for Flash Next 125B. "
    "Type /model to check your setting."
)
_NAMES = {
    "auto": ("auto", "automatic", "automatic mode"),
    "bolt": ("bolt", "nemotron", "nemotron bolt", "nemotron 74b", "nemotron bolt 74b", "74b"),
    "qwen": ("qwen", "qwen 27b", "qwen3.8 27b", "qwen 3.8 27b", "27b"),
    "flash": (
        "flash",
        "flash next",
        "qwen flash",
        "qwen flash next",
        "qwen3.8 flash next",
        "qwen 3.8 flash next",
        "flash next 125b",
        "qwen 125b",
        "125b",
    ),
}
ALIASES = {term: key for key, terms in _NAMES.items() for term in terms + (LABEL[key].casefold(),)}
_STATUS = re.compile(
    r"(?:/models?(?: status| help)?|(?:show|list)(?: my| your)? (?:local )?models|"
    r"what (?:model|llm) are you (?:using|running)(?: right now)?|"
    r"which model are you (?:using|on)|what models (?:can you use|do you have))\??"
)
_SWITCH = re.compile(
    r"(?:/model |(?:please )?(?:use |switch (?:back )?to |set (?:the |your )?model to ))(.+?)"
    r"(?: please)?[.!]?"
)
# Deliberately separate from tool permissions. A model choice can never add a tool.
_HARD = re.compile(
    r"\b(?:deep (?:research|dive|analysis)|think (?:deeply|hard)|reason (?:carefully|through)|"
    r"multi[- ]step|root cause|architecture review|complex (?:task|plan)|"
    r"compare .{1,100} and (?:recommend|rank|choose|justify)|step[- ]by[- ]step plan)\b",
    re.I,
)
_ANALYSIS = re.compile(
    r"\b(?:analy[sz]e|compare|debug|diagnose|refactor|investigate|reasoning|"
    r"trade[- ]?offs?|design|plan|evaluate|troubleshoot|explain why|review (?:this|my) code|"
    r"brainstorm|reimagine|imagine|embody|embodiment|how (?:can|should|could) (?:we|you)|"
    r"what (?:should|would) (?:your|the orb)|more (?:natural|fluid|expressive))\b",
    re.I,
)


def parse(text):
    """Never treat quotes, compound instructions, references or past turns as commands."""
    if not isinstance(text, str) or not text.isprintable() or len(text) > 150:
        return None
    q = re.sub(r"^(?:hey )?francis[,!]? +", "", " ".join(text.casefold().split()))
    if _STATUS.fullmatch(q):
        return "status"
    match = _SWITCH.fullmatch(q)
    if match:
        name = match[1].replace("-", " ").replace("qwen3.8", "qwen 3.8")
        if name in ALIASES:
            return ALIASES[name]
    if q.startswith(("/model ", "/models ")):
        return "help"
    return None


def _directory(create=False):
    if create:
        STATE_DIR.mkdir(mode=0o700, exist_ok=True)
    info = STATE_DIR.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or STATE_DIR.resolve() != STATE_DIR
    ):
        raise OSError("Untrusted Reply preferences")


def read(name):
    try:
        _directory()
        fd = os.open(STATE_DIR / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "auto" if name == "mode" else None
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077:
            raise OSError("Invalid Reply preferences")
        key = f.read(16).decode("ascii", "replace").strip()
    if key not in (LABEL if name == "mode" else MODEL_IDS):
        raise OSError("Unknown local model")
    return key


def save(name, key):
    if name not in ("mode", "last") or key not in (LABEL if name == "mode" else MODEL_IDS):
        raise ValueError("Invalid preference")
    _directory(create=True)
    dest = STATE_DIR / name
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=STATE_DIR, delete=False) as f:
            tmp = Path(f.name)
            f.write((key + "\n").encode("ascii"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
        if read(name) != key:
            raise OSError("Preference not confirmed")
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def command(text):
    key = parse(text)
    if key is None:
        return None
    if key == "help":
        return "That model choice isn’t recognized. " + HELP
    try:
        if key == "status":
            mode, last = read("mode"), read("last")
            previous = "Last model reply used " + LABEL[last] + ". " if last else ""
            return "Reply is set to " + LABEL[mode] + ". " + previous + HELP
        save("mode", key)
    except OSError:
        return "I couldn’t verify the local Reply preference. Check /model before continuing."
    if key == "auto":
        return (
            "Auto is on. I’ll use Nemotron for quick replies, Qwen 27B for analysis and "
            "Flash Next for complex tasks when memory permits. Use /model to see the last choice."
        )
    return "Reply is set to " + LABEL[key] + ". I’ll pick up where we left off. Use /model auto to let me choose again."


def remember(key):
    try:
        if read("last") != key:
            save("last", key)
    except OSError:
        # A completed turn must never be retried because the status display failed.
        pass


@dataclass(frozen=True)
class Choice:
    key: str
    automatic: bool

    @property
    def label(self):
        return LABEL[self.key]

    @property
    def model_id(self):
        return MODEL_IDS[self.key]

    def engine(self, stack, deadline):
        # Reuse a resident Bolt without autoload. Cold loads must release memory
        # at the end of this turn so a later Flash request can still fit.
        if self.key == "bolt" and _resident_bolt():
            return bolt
        return stack.enter_context(PrivateModel(self.key, deadline))


def _resident_bolt():
    # Same confined Python and endpoint as the existing Bolt adapter. GET only.
    # The caller cannot supply a model, endpoint or any chat data to the probe.
    python = str(ACCOUNT_HOME / ".hermes/tools/python-3.14.9+20261021-linux-arm64/bin/python3")
    probe = """
import sys
sys.path.insert(0, sys.argv[1])
import francis_bolt as bolt
bolt.confine()
import orb_francis_chat as adapter
adapter.bootstrap()
sys.exit(0 if bolt.status().get(bolt.MODEL) in bolt.READY else 2)
"""
    try:
        result = subprocess.run(
            [python, "-IB", "-c", probe, str(Path(__file__).resolve().parent)],
            cwd="/",
            timeout=5,
            env={"HOME": str(ACCOUNT_HOME), "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class SelectionError(RuntimeError):
    pass


_FOLLOW = re.compile(
    r"^(?:(?:ok(?:ay)?|yes|right|francis)[, ]+)?(?:and\b|what about\b|how about\b|then\b|"
    r"why\b|which one\b|continue\b|go on\b|keep going\b|tell me more\b|more detail\b|"
    r"what next\b|what(?:'s| is) next\b|expand on\b|elaborate\b|explain that\b|"
    r"the (?:other|first|second|last) one\b|do that\b|yes[.!? ]*$)",
    re.I,
)


def _level(body, tools):
    if len(body) >= 2200 or _HARD.search(body):
        return "flash"
    if (
        len(body) >= 500
        or re.search(r"\S\s+then\b", body, re.I)
        or (_ANALYSIS.search(body) and not (tools and len(body) < 160))
    ):
        return "qwen"
    return "bolt"


def _intent(body, tools, history):
    requested = _level(body, tools)
    # A short continuation inherits the task's depth. A new subject or action
    # is routed on its own. Never inherit a tool or a superseded override.
    if requested == "bolt" and not tools and len(body) <= 200 and _FOLLOW.match(body.strip().replace("’", "'")):
        for prior, _ in reversed(history[-4:]):
            if parse(prior) or _FOLLOW.match(prior.strip().replace("’", "'")) and _level(prior, ()) == "bolt":
                continue
            return _level(prior, ())
    return requested


def predict(choice, body, tools):
    # Stay on the active model and anticipate one compatible alternative.
    # No remote requests, speculative generations, or actions. Flash runs alone.
    if not choice.automatic or choice.key == "flash":
        return None
    if choice.key == "qwen":
        return "bolt"
    if not tools and (
        len(body) >= 48
        or re.search(r"\b(?:can we|idea|plan|help|problem|work|project|stuck|why|options?|how|next)\b", body, re.I)
    ):
        return "qwen"
    return None


def choose(body, tools, history=(), *, pool=False, purpose=False):
    """Freeze one choice through the entire tool loop, before any execution."""
    try:
        mode = read("mode")
    except OSError:
        raise SelectionError("I couldn’t read the model setting. Use /model auto to reset it.") from None
    if mode == "auto":
        key = _intent(body, tools, history)
        if purpose and key == "bolt":
            key = "qwen"
        # A supervisor can reclaim its own idle weights before checking memory.
        if pool or key == "bolt":
            return Choice(key, True)
        memory = bolt.available()
        if key == "flash" and memory >= MIN_MIB["flash"]:
            return Choice("flash", True)
        return Choice("qwen" if memory >= MIN_MIB["qwen"] else "bolt", True)
    if pool:
        return Choice(mode, False)
    if mode != "bolt" and bolt.available() < MIN_MIB[mode]:
        raise SelectionError(
            LABEL[mode] + " needs more free memory on the Spark. "
            "Your choice is still saved. Try /model auto or /model bolt."
        )
    return Choice(mode, False)


def issue(choice, exc):
    mode = "Auto chose " if choice.automatic else "Reply is set to "
    return mode + choice.label + ". " + str(exc) + " I didn’t run a desktop tool. Use /model for other choices."
