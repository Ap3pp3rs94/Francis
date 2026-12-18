"""Opt-in, output-only local speech for new Francis questions.

The native synthesizer lives in a disposable helper. It never opens an audio
device. An explicit preview, question or requested guide can open the
private playback stream. Neither the helper nor the player receives text in
argv. No audio, queue, transcript or preferences are stored on disk.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import wave

VOICES = (
    ("en-us", "US English"),
    ("en-us+m3", "US English · low"),
    ("en-us+f3", "US English · bright"),
    ("en-gb", "British English"),
)
DEFAULT_VOICE = "en-us"
DEFAULT_PACE = 155
MIN_PACE, MAX_PACE = 110, 210
_SAMPLE = "This is Francis. Is this voice comfortable for you?"
_CUE = "I have a question for you. Please check the Francis bubble."
_PLAYER = "/usr/bin/pw-play"
_RATE = 22050
_SECONDS = 30
_MAX_BYTES = _RATE * 2 * _SECONDS
_MAX_REQUEST = 4096
_ARCH = getattr(sys.implementation, "_multiarch", "")


class VoiceError(RuntimeError):
    """A short explanation suitable for the bubble, without any prompt text."""


def _library():
    for folder in (Path("/lib") / _ARCH, Path("/usr/lib") / _ARCH, Path("/usr/lib")):
        for name in ("libespeak-ng.so.1", "libespeak.so.1"):
            library = folder / name
            if library.is_file():
                return str(library)
    return None


def availability():
    """Local dependencies only. This check never opens, tests or claims a sink."""
    if not _library():
        return False, "Local speech is unavailable. eSpeak is missing."
    if not os.access(_PLAYER, os.X_OK):
        return False, "Local speech is unavailable. PipeWire playback is missing."
    return True, "Local eSpeak · preview to check your output"


def _settings(voice, pace):
    if not isinstance(voice, str) or voice not in dict(VOICES):
        raise VoiceError("Choose a listed local voice.")
    if type(pace) is not int or not MIN_PACE <= pace <= MAX_PACE:
        raise VoiceError(f"Choose a pace from {MIN_PACE} to {MAX_PACE} words per minute.")


def _spoken(text):
    if not isinstance(text, str) or not text or len(text) > 1200 or not text.strip():
        raise VoiceError("A short question is required for speech.")
    words = text.split()
    # Avoid reading code, links or a chopped-off question aloud. No SSML,
    # embedded phoneme controls or arbitrary native commands.
    if (
        len(text) > 320
        or len(words) > 45
        or any(len(w) > 32 for w in words)
        or re.search(r"[^\w\s.,!?‘’“”'\"()–—-]|\d{5,}|\bwww\.", text, re.I)
    ):
        return _CUE
    return " ".join(words)


def _native_pcm(text, voice, pace):
    """Child process only. Synchronous eSpeak audio retrieval, no playback."""
    import ctypes as c

    library = _library()
    if not library or sys.byteorder != "little":
        raise VoiceError("Unsupported local synthesis.")
    lib = c.CDLL(library)
    callback_type = c.CFUNCTYPE(c.c_int, c.POINTER(c.c_short), c.c_int, c.c_void_p)
    lib.espeak_Initialize.argtypes = (c.c_int, c.c_int, c.c_char_p, c.c_int)
    lib.espeak_SetVoiceByName.argtypes = (c.c_char_p,)
    lib.espeak_SetParameter.argtypes = (c.c_int, c.c_int, c.c_int)
    lib.espeak_SetSynthCallback.argtypes = (callback_type,)
    lib.espeak_SetSynthCallback.restype = None
    lib.espeak_Synth.argtypes = (c.c_char_p, c.c_size_t, c.c_uint, c.c_int, c.c_uint, c.c_uint, c.c_void_p, c.c_void_p)
    # AUDIO_OUTPUT_SYNCHRONOUS = 2. The callback supplies signed 16-bit mono.
    if lib.espeak_Initialize(2, 30, None, 0x8000) != _RATE:
        raise VoiceError("Local speech data unavailable.")
    samples = bytearray()
    overflow = False

    @callback_type
    def receive(pointer, count, _events):
        nonlocal overflow
        if not pointer or not count:
            return 0
        if count < 0 or len(samples) + 2 * count > _MAX_BYTES:
            overflow = True
            return 1
        samples.extend(c.string_at(pointer, count * 2))
        return 0

    try:
        # The English (Great Britain) voice file is named "en" in eSpeak NG.
        name = "en" if voice == "en-gb" else voice
        if lib.espeak_SetVoiceByName(name.encode("ascii")) or lib.espeak_SetParameter(1, pace, 0):
            raise VoiceError("This local voice is unavailable.")
        lib.espeak_SetSynthCallback(receive)
        data = text.encode("utf-8")
        # POS_CHARACTER = 1, UTF-8 = 1. SSML and phoneme input stay disabled.
        error = lib.espeak_Synth(data, len(data) + 1, 0, 1, 0, 1, None, None)
        if error or overflow or not samples:
            raise VoiceError("Could not synthesize this question.")
        return samples
    finally:
        lib.espeak_Terminate()


def _render_request():
    raw = sys.stdin.buffer.read(_MAX_REQUEST + 1)
    if len(raw) > _MAX_REQUEST:
        return 1
    try:
        text, voice, pace = json.loads(raw)
        _settings(voice, pace)
        pcm = _native_pcm(_spoken(text), voice, pace)
        sys.stdout.buffer.write(pcm)
        return 0
    except (VoiceError, AttributeError, OSError, ValueError, TypeError):
        return 1


def _player_command():
    # pw-play takes raw PCM on stdin. No shell, target changes or mixer control.
    return [_PLAYER, "--remote=pipewire-0", "--format=s16", "--channels=1", f"--rate={_RATE}", "--latency=30ms", "-"]


def _invoke(args, payload, *, playing=False, register=None):
    # Deliberately omit inherited application secrets and audio redirections.
    env = {"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"}
    if playing:
        env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    problem = (
        "Could not play speech. Check the local audio output."
        if playing
        else "Local speech failed. Check eSpeak and the selected voice."
    )
    try:
        with subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if playing else subprocess.PIPE,
            env=env,
            close_fds=True,
        ) as proc:
            try:
                if register is not None and not register(proc):
                    raise VoiceError("Speech interrupted.")
                # communicate writes in pipe-sized chunks with a hard deadline.
                data, _ = proc.communicate(input=payload, timeout=_SECONDS + 4 if playing else 4)
                if proc.returncode:
                    raise VoiceError(problem)
                return data
            finally:
                if proc.poll() is None:
                    proc.kill()
    except (OSError, subprocess.SubprocessError) as exc:
        raise VoiceError(problem) from exc


def _synthesize(text, voice, pace, register=None):
    _settings(voice, pace)
    if not _library():
        raise VoiceError("Local speech is unavailable. eSpeak is missing.")
    packet = json.dumps([_spoken(text), voice, pace], ensure_ascii=False).encode("utf-8")
    pcm = _invoke(
        [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()), "--synth"], packet, register=register
    )
    if not pcm or len(pcm) > _MAX_BYTES or len(pcm) % 2:
        raise VoiceError("Local speech returned incomplete audio.")
    return pcm


def synthesize_wav(text, *, voice=DEFAULT_VOICE, pace=DEFAULT_PACE):
    """Playback-free test/diagnostic path. Return WAV bytes in memory only."""
    pcm = _synthesize(text, voice, pace)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setparams((1, 2, _RATE, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    return buffer.getvalue()


class Speaker:
    """Single active stream and one replaceable job. Starts muted every time."""

    def __init__(self, on_status=None):
        self._callback = on_status
        self._lock = threading.RLock()
        self._job = self._thread = self._proc = None
        self._generation = self._last_row = 0
        self._question_generation = None
        self._ids = {}
        self._closed = False
        self.enabled = False
        self.voice, self.pace = DEFAULT_VOICE, DEFAULT_PACE

    def _notify(self, state, message):
        if self._callback and not self._closed:
            self._callback(state, message)

    def configure(self, *, enabled, voice=DEFAULT_VOICE, pace=DEFAULT_PACE):
        with self._lock:
            if self._closed:
                return False
            try:
                _settings(voice, pace)
                if type(enabled) is not bool:
                    raise VoiceError("Select whether to speak new questions.")
            except VoiceError as exc:
                self.mute()
                self._notify("error", str(exc))
                return False
            changed = (self.enabled, self.voice, self.pace) != (enabled, voice, pace)
            self.enabled, self.voice, self.pace = enabled, voice, pace
            if changed and self._thread:
                self.stop()
            return True

    def _cancel(self):
        self._question_generation = None
        self._generation += 1
        self._job = None
        if self._proc is not None:
            # Popen owns exactly this helper or this one PipeWire client.
            self._proc.kill()
            self._proc = None

    def stop(self):
        with self._lock:
            self._cancel()
            self._notify("idle", "Speech stopped")

    def stop_question(self):
        """Withdraw only proactive audio. A preview or map caption can supersede it."""
        with self._lock:
            if self._question_generation != self._generation:
                return False
            self.stop()
            return True

    def mute(self):
        with self._lock:
            self.enabled = False
            self.stop()

    def close(self):
        with self._lock:
            self._closed = True
            self.enabled = False
            self._cancel()
            worker = self._thread
        if worker and worker is not threading.current_thread():
            worker.join(timeout=0.35)

    def preview(self):
        with self._lock:
            return self._queue(_SAMPLE)

    def question(self, event_id, text, *, fresh=False, proactive=False):
        """The caller must identify a new proactive row, never transcript replay."""
        with self._lock:
            if self._closed or fresh is not True or proactive is not True:
                return False
            if type(event_id) is int and event_id > self._last_row:
                self._last_row = event_id
            elif isinstance(event_id, str) and re.fullmatch(r"[\w.:-]{1,128}", event_id) and event_id not in self._ids:
                self._ids[event_id] = None
                if len(self._ids) > 256:
                    del self._ids[next(iter(self._ids))]
            else:
                return False
            # A question arriving while muted must never play on re-enable.
            if not self.enabled or not self._queue(text):
                return False
            # _queue and the worker use this lock. Publication and ownership
            # are atomic even if playback is already being prepared.
            self._question_generation = self._generation
            return True

    def narrate(self, text):
        """One fresh, controlled map caption. No model response or source text."""
        with self._lock:
            if self._closed or not self.enabled or _spoken(text) != text:
                return False
            return self._queue(text)

    def _queue(self, text):
        if self._closed:
            return False
        ok, message = availability()
        if not ok:
            self._notify("error", message)
            return False
        try:
            spoken = _spoken(text)
        except VoiceError as exc:
            self._notify("error", str(exc))
            return False
        self._cancel()
        self._job = (self._generation, spoken, self.voice, self.pace)
        if self._thread is None:
            self._thread = threading.Thread(target=self._worker, name="francis-speech", daemon=True)
            self._thread.start()
        return True

    def _worker(self):
        while True:
            with self._lock:
                if not self._job:
                    self._thread = None
                    return
                serial, text, voice, pace = self._job
                self._job = None

            def register(proc):
                with self._lock:
                    if serial != self._generation:
                        return False
                    self._proc = proc
                    return True

            try:
                pcm = _synthesize(text, voice, pace, register)
                with self._lock:
                    if serial != self._generation:
                        continue
                    self._notify("speaking", "Speaking locally")
                _invoke(_player_command(), pcm, playing=True, register=register)
                state, message = "idle", "Speech finished"
            except VoiceError as exc:
                state, message = "error", str(exc)
            with self._lock:
                if serial == self._generation:
                    self._proc = None
                    self._question_generation = None
                    self._notify(state, message)


if __name__ == "__main__":
    raise SystemExit(_render_request() if sys.argv[1:] == ["--synth"] else 2)
