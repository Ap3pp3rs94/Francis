"""One deliberate reading of a new, visible Francis answer. No history replay."""

from dataclasses import dataclass
import re
import time

import francis_briefing as speech
from francis_rehearsal import Introduction
from orb_message_store import _table

# The isolated voice accepts a small plain English alphabet. Never quietly
# drop code, qualifications, numbers or a long ending to fit the engine.
_TEXT = re.compile(r"""[a-zA-Z0-9 ,.!?;:"'’‘“”()…–—&%+$-]+""")
_PRIVATE = re.compile(
    r"\b(?:api[- ]?key|password|passcode|verification code|private key|access token|"
    r"one[- ]time (?:code|pin)|recovery phrase|bearer|otp|pin code|social security)\b|"
    r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b|(?:\d[ .()-]*){6}|\b\w{30,}\b|\bhttps?\b",
    re.I,
)
_HINT = "Select a shorter passage in my latest answer."
_UNSUITABLE = "This answer stays on screen. Listen is for plain prose without links, code or private numbers."
_NOTES = {
    "Checking this reading on your DGX…": "Checking this answer…",
    "Preparing your summary locally…": "Preparing my answer locally…",
    "Reading this summary aloud…": "Reading my answer aloud…",
    "Summary finished.": "Reading finished.",
    speech.STALE: "This answer changed or expired. Ask again.",
    speech.QUIET: "Paused or in quiet hours.",
    speech.STOPPED: "Reading stopped.",
    speech.DESKTOP: "Unlock this desktop to listen.",
    speech.FAILED: "Playback failed. Check local audio.",
    speech.BUSY: "A local reading is already in progress.",
    speech.UNAVAILABLE: "Local voice unavailable.",
    _HINT: _HINT,
    _UNSUITABLE: _UNSUITABLE,
}


def phrases(visible, linked=False):
    """One to three complete utterances. Keep dates, scope and dissent."""
    if type(visible) is not str or not 0 < len(visible) <= 4000:
        raise ValueError(_UNSUITABLE)
    if linked:
        visible = visible.replace(" → ", " changes to ")
    lines = [line.strip() for line in visible.replace(" · ", ". ").split("\n") if line.strip()]
    text = " ".join(line if line[-1] in ".!?:;" or i == len(lines) - 1 else line + "." for i, line in enumerate(lines))
    text = " ".join(text.split())
    if not (_TEXT.fullmatch(text) and re.search("[a-zA-Z]", text)) or _PRIVATE.search(text):
        raise ValueError(_UNSUITABLE)
    if len(text) > 800 or len(text.split()) > 114:
        raise ValueError(_HINT)
    parts = []
    for sentence in re.split(r"(?<=[.!?]) +", text):
        if len(sentence) > 320 or len(sentence.split()) > 45:
            raise ValueError(_HINT)
        together = (parts[-1] + " " + sentence) if parts else ""
        if together and len(together) <= 320 and len(together.split()) <= 45:
            parts[-1] = together
        else:
            parts.append(sentence)
    if len(parts) > 3:
        raise ValueError(_HINT)
    return tuple(parts)


def answer_marker(store, turn, input_id, body):
    """Read just the committed pair. Never change the shared Hermes writer."""
    if (
        type(turn) is not int
        or turn < 1
        or type(input_id) is not str
        or not input_id
        or type(body) is not str
        or not body
    ):
        return None
    try:
        with store._transaction(False) as db:
            if store._open_question(db) is not None:
                return None
            row = db.execute(
                """SELECT r.id FROM message r JOIN message q ON r.reply_to=q.id
                WHERE q.id=? AND q.input_id=? AND q.author='You' AND q.status='complete'
                AND q.reply_to IS NULL AND r.author='Francis' AND r.status='ready'
                AND r.body=? AND r.id=(SELECT max(id) FROM message)""",
                (turn, input_id, body),
            ).fetchone()
            if not row or type(row[0]) is not int or row[0] <= turn:
                return None
            if _table(db, "reply_visit") and db.execute("SELECT 1 FROM reply_visit WHERE id=?", (row[0],)).fetchone():
                return None
            return row[0]
    except Exception:
        # A locked, replaced or busy store must not turn a successful Send
        # into an error or cause a retry. Only Listen becomes unavailable.
        return None


@dataclass(frozen=True, repr=False)
class Answer:
    # A presentation capability. Never serialised, reconstructed from history
    # or inferred from the author string. Marker is a row id or a transient object.
    marker: object
    raw: str
    store: object
    turn: tuple = ()
    source: tuple = ()

    def current(self):
        try:
            if self.turn and not self.source:
                return type(self.marker) is int and answer_marker(self.store, *self.turn, self.raw) == self.marker
            if self.source and not self.turn:
                ticket, model = self.source
                return self.store.pending_question() is None and ticket.validate(model) is True
        except Exception:
            pass
        return False


class Reading(Introduction):
    """Use the same warm voice, stop/quiet checks and single playback lock."""

    audio_limit = 48 * 48000
    playback_limit = 51

    def __init__(self, binding, answer, visible):
        from orb_message_bubble import _plain_preview

        if (
            type(answer) is not Answer
            or type(visible) is not str
            or visible not in _plain_preview(answer.raw)
            or _PRIVATE.search(answer.raw)
        ):
            raise ValueError(_UNSUITABLE)
        self.answer = answer
        self.parts = phrases(visible, bool(answer.source))
        super().__init__(binding)
        self.source.update(scope="reply", key="reply", name="Answer")
        self.deadline += 11
        self.requires_answer = True

    @property
    def note(self):
        return _NOTES[speech.STOPPED] if self.cancelled.is_set() else self._note

    @note.setter
    def note(self, message):
        if message == "Summary finished." and not self._played:
            message = speech.FAILED
        self._finished = message == "Summary finished."
        self._note = _NOTES.get(message, _NOTES[speech.UNAVAILABLE])

    def reading(self):
        self.guard()
        speech.check(self.answer.current())
        return " ".join(self.parts)

    def synthesize(self):
        # Build the entire answer first, so a failed second part or a changed
        # review cannot play just the first part. Bound PCM, runtime and workers.
        chunks = []
        for part in self.parts:
            self.confirm_playback()
            chunks.append(speech._render(self, part))
        pcm = (b"\x00\x00" * 3600).join(chunks)
        speech.check(len(pcm) <= self.audio_limit and time.monotonic() + len(pcm) / 48000 + 1 < self.deadline, _HINT)
        return pcm

    def run(self):
        try:
            super().run()
        finally:
            if self.done.is_set():
                self.text = self.parts = self.answer = None


class Listen:
    """GTK-thread owner. Only work on a snapshot is sent to the voice thread."""

    def __init__(self, center):
        from gi.repository import Gtk, GLib, Gdk

        self.center = center
        self.answer = self.armed = None
        self.pending = self.seen = self.linked = False
        b = center.bubble
        btn = self.button = Gtk.Button(label="Listen")
        btn.set_no_show_all(True)
        btn.set_focus_on_click(False)
        btn.get_style_context().add_class("orb-latest")
        btn.get_accessible().set_name("Read the latest Francis answer aloud")
        footer = b.status.get_parent()
        footer.pack_start(btn, False, False, 0)
        footer.reorder_child(btn, 2)
        btn.connect("button-press-event", self.arm)

        def key(_, event):
            if event.keyval in (Gdk.KEY_space, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self.arm()
                self.press()
                return True
            return False

        btn.connect("key-press-event", key)
        btn.connect("clicked", self.press)

        def shortcut(_, event):
            if (
                event.keyval in (Gdk.KEY_l, Gdk.KEY_L)
                and event.state & Gtk.accelerator_get_default_mod_mask() == Gdk.ModifierType.CONTROL_MASK
                and btn.get_mapped()
            ):
                self.arm()
                self.press()
                return True
            return False

        b.window.connect("key-release-event", shortcut)

        def later(*_):
            if not self.pending:
                self.pending = True
                GLib.idle_add(self.sync)

        b.history.get_buffer().connect("changed", later)
        b.window.connect("map", later)
        b.find.connect("toggled", later)
        b._history_adjustment.connect("value-changed", later)

    def arm(self, *_):
        self.armed = (self.answer, self.center.reply_voice)
        return False

    def matches(self):
        c = self.center
        b = c.bubble
        a = self.answer
        if (
            not a
            or not b._messages
            or b._saved_ids[-1] != a.marker
            or b._messages[-1] != ("Francis", a.raw)
            or not b._rendered
            or b._rendered[-1][0] != "Francis"
        ):
            return False
        if a.source:
            if not self.linked:
                return False
            ticket, model = a.source
            from francis_plan_review import Plan

            if c.last_card is not ticket:
                return False
            if type(ticket) is Plan:
                return ticket.matches(c.home) and c.home.model is model
            if c.home and not c.home.closed and c.home.scope != ticket.scope:
                return False
        return True

    def ready(self):
        c = self.center
        b = c.bubble
        return (
            not c.closed
            and not c.stopping
            and not b._closed
            and self.matches()
            and b.window.get_mapped()
            and not c.history_panel
            and not b.find.get_active()
            and b._pending is None
            and b._answering is None
            and not b._waiting
            and not c.sending
            and not c.card_dirty
            and c.card_review is None
            and c.card_cancel is None
        )

    def visible(self):
        b = self.center.bubble
        buf = b.history.get_buffer()
        start = buf.get_char_count() - len(b._rendered[-1][1])
        if start < 0:
            return False
        rect = b.history.get_visible_rect()
        return b.history.get_line_yrange(buf.get_iter_at_offset(start))[0] < rect.y + rect.height

    def sync(self, *_):
        self.pending = False
        c = self.center
        if c.closed or c.bubble._closed:
            return False
        job = c.reply_voice
        if isinstance(job, Reading) and not self.ready():
            c.stop_introduction()
            return False
        # An ordinary reply can be committed before the UI store poll. Keep
        # only that short handoff. Drop an older result as soon as superseded.
        a = self.answer
        ids = c.bubble._saved_ids
        if a and ids and ids[-1] == a.marker:
            self.seen = True
        elif a and (
            self.seen
            or a.source
            or a.marker in ids
            or (ids and type(ids[-1]) is int and type(a.marker) is int and ids[-1] > a.marker)
        ):
            self.answer = self.armed = None
            self.seen = False
        speaking = job is not None
        self.button.set_label("Stop" if speaking else "Listen")
        self.button.get_accessible().set_name("Stop voice" if speaking else "Read the latest Francis answer aloud")
        self.button.set_tooltip_text(
            "Stop voice  ·  Ctrl+L"
            if speaking
            else "Read this answer aloud on the DGX  ·  Ctrl+L. Select a passage to hear just that part."
        )
        self.button.set_visible(speaking or (self.ready() and self.visible()))
        return False

    def clear(self, linked_only=False):
        if linked_only and not (self.answer and self.answer.source):
            return
        self.answer = self.armed = None
        self.seen = False
        if isinstance(self.center.reply_voice, Reading):
            self.center.stop_introduction()
        self.sync()

    def bind_card(self, ticket):
        # Bind once, as the original draft is offered. A later source link
        # or a delayed worker completion cannot renew a revoked reading.
        owner = self.center.home
        self.linked = not owner or owner.closed or owner.scope == ticket.scope

    def leave(self):
        self.linked = False
        self.clear(linked_only=True)

    def offer(self, answer):
        if answer.source and not self.linked:
            return
        self.armed = None
        self.seen = False
        self.answer = answer
        self.sync()

    def press(self, *_):
        from orb_message_bubble import _human_event

        c = self.center
        b = c.bubble
        armed, self.armed = self.armed, None
        if not _human_event() or not armed or not self.button.get_mapped():
            return
        if armed[1] is not None:
            if c.reply_voice is armed[1]:
                c.stop_introduction()
            return
        if armed[0] is not self.answer or c.reply_voice is not None or not self.ready() or not self.visible():
            return
        if not c.intro_allowed():
            b._set_status("Voice paused or quiet.", True)
            return
        visible = b._rendered[-1][1]
        buf = b.history.get_buffer()
        first = buf.get_char_count() - len(visible)
        if first < 0 or buf.get_text(buf.get_iter_at_offset(first), buf.get_end_iter(), True) != visible:
            self.clear()
            return
        selection = buf.get_selection_bounds()
        if selection:
            lo, hi = (x.get_offset() - first for x in selection)
            if not 0 <= lo < hi <= len(visible):
                b._set_status("Select text within my latest answer only.", True)
                return
            visible = visible[lo:hi]
        try:
            job = Reading(c.binding, self.answer, visible)
        except ValueError as exc:
            b._set_status(str(exc) if str(exc) in (_HINT, _UNSUITABLE) else _UNSUITABLE, True)
            return
        c.start_reply_voice(job)
