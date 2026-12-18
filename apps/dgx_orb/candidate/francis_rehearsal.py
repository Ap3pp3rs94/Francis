"""One-shot, fixed introductions and previews using Home's local speech delivery."""

import time
from types import MappingProxyType

import francis_briefing as speech


# This is a script preview. No live call imports, guest data or free text.
LINES = MappingProxyType(
    {
        "hello": "Hi. I'm Francis, your host's AI assistant. They said you might have a few questions, so I thought I'd give you a ring. Is now a good time?",
        "processing": "I turn your voice into text on this computer. May I send your questions and our last few replies to NVIDIA to help me answer?",
        "invite": "Lovely. What's on your mind? You can say stop at any time.",
        "restricted": "I can talk things through with you. I can't do anything on this computer during this call.",
        "close": "Thanks for chatting. I'll leave you to it. Bye.",
    }
)

_UNAVAILABLE = "I couldn’t verify the local voice for this preview."
_NOTES = {
    "Checking this reading on your DGX…": "Checking the local voice preview…",
    "Preparing your summary locally…": "Preparing your voice preview locally…",
    "Reading this summary aloud…": "Playing the voice preview…",
    "Summary finished.": "Voice preview finished.",
    speech.STALE: "This preview expired. Choose a line again.",
    speech.QUIET: "Francis is paused or in quiet hours. The preview stays silent.",
    speech.STOPPED: "Voice preview stopped.",
    speech.DESKTOP: "The voice preview needs an active, unlocked DGX desktop.",
    speech.FAILED: "I couldn’t play the preview. Check your local audio output.",
    speech.BUSY: "Another reading or preview is already in progress.",
    speech.UNAVAILABLE: _UNAVAILABLE,
}


class Preview(speech.Delivery):
    """One selected line per click, sharing all of Delivery's playback checks."""

    def __init__(self, key, binding):
        if type(key) is not str or key not in LINES:
            raise ValueError("Choose a voice preview line.")
        source = dict(scope="preview", key=key, name="Voice preview", read_at=time.time())
        super().__init__(None, source, None, binding)
        self._started = False

    @property
    def note(self):
        return self._note

    @note.setter
    def note(self, message):
        self._note = _NOTES.get(message, _UNAVAILABLE)

    def reading(self):
        self.guard()
        return LINES[self.source["key"]]

    def run(self):
        with self.lock:
            if self._started:
                return
            self._started = True
        super().run()


INTRODUCTION = (
    "Hello, I'm Francis, your AI companion. Lovely to meet you. "
    "Type a question in Reply, and let's explore it together."
)

_INTRO_NOTES = {
    "Checking this reading on your DGX…": "Checking the local voice…",
    "Preparing your summary locally…": "Preparing my introduction locally…",
    "Reading this summary aloud…": "Speaking my introduction…",
    "Summary finished.": "Introduction finished.",
    speech.STALE: "This voice request expired. Ask again when ready.",
    speech.QUIET: "Francis is paused or in quiet hours. The introduction stays silent.",
    speech.STOPPED: "Introduction stopped.",
    speech.DESKTOP: "I need an active, unlocked desktop to speak.",
    speech.FAILED: "I couldn’t play the introduction. Check the local audio output.",
    speech.BUSY: "Another local reading is already in progress.",
    speech.UNAVAILABLE: "I couldn’t verify the local voice for this introduction.",
}


class Introduction(speech.Delivery):
    """A single explicit Reply request. No user, transcript or model text."""

    def __init__(self, binding):
        self._started = self._played = False
        source = dict(scope="intro", key="intro", name="Introduction", read_at=time.time())
        super().__init__(None, source, None, binding)

    @property
    def succeeded(self):
        """The player completed. This cannot establish physical audibility."""
        return self.done.is_set() and self._played and self._finished and not self.cancelled.is_set()

    @property
    def note(self):
        if self.cancelled.is_set():
            return _INTRO_NOTES[speech.STOPPED]
        return self._note

    @note.setter
    def note(self, message):
        if message == "Summary finished." and not self._played:
            message = speech.FAILED
        self._finished = message == "Summary finished."
        self._note = _INTRO_NOTES.get(message, _INTRO_NOTES[speech.UNAVAILABLE])

    def reading(self):
        self.guard()
        return INTRODUCTION

    def pipe(self, args, payload, *, playing):
        result = super().pipe(args, payload, playing=playing)
        if playing:
            # A final short write can finish between the periodic checks.
            # Confirm the same request is still eligible after player exit.
            self.confirm_playback()
            self._played = True
        return result

    def run(self):
        with self.lock:
            if self._started:
                return
            self._started = True
        super().run()
