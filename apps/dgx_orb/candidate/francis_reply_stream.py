"""Pipe a single local gateway adapter turn into Reply. Progress uses a closed vocabulary."""

import json
import os
import selectors
import subprocess
import time

from francis_activity import ACTIVE


STEPS = {
    (code, key): ("Reading your message" if code == "reading" else label) + (" · " + engine if engine else "")
    for code, (label, _) in ACTIVE.items()
    for key, engine in (("", ""), ("auto", ""), ("bolt", "Bolt"), ("qwen", "Qwen"), ("flash", "Flash"))
}


def _step(row, accepted):
    if accepted.get("session_id") != "francis-local" or set(row) != {"type", "phase", "step", "engine"}:
        return None
    if isinstance(row["step"], str) and isinstance(row["engine"], str):
        return STEPS.get((row["step"], row["engine"]))
    return None


PHASE = {
    "accepted": "Francis received your message…",
    "discovery": "Checking available tools…",
    "inventory": "Checking apps on this DGX…",
    "windows": "Looking for open windows…",
    "select": "Checking the selected window…",
    "approach": "Checking the route to the app…",
    "arrival": "Verifying arrival…",
    "inspect": "Inspecting controls…",
    "move": "Checking the move…",
    "browser": "Checking the browser…",
    "question": "Checking for your reply…",
    "launcher": "Checking the launcher…",
    "keyboard": "Checking keyboard input…",
    "drag": "Checking the drag…",
    "call": "Checking a desktop request…",
    "response": "Waiting for Francis…",
    "refused": "Tool reported a problem…",
}


def _unique(pairs):
    row = dict(pairs)
    if len(pairs) != len(row):
        raise ValueError("Repeated adapter field")
    return row


def _local_busy(row, accepted, payload):
    incoming = json.loads(payload, object_pairs_hook=_unique)
    return (
        isinstance(incoming, dict)
        and type(incoming.get("input_id")) is str
        and bool(incoming["input_id"])
        and accepted is not None
        and set(accepted) == {"type", "session_id", "admission_id"}
        and accepted.get("session_id") == row.get("session_id") == "francis-local"
        and accepted.get("admission_id") == row.get("admission_id") == incoming["input_id"]
        and set(row) == {"type", "status", "session_id", "admission_id", "orb_tools_completed"}
        and row["orb_tools_completed"] == []
    )


def receive(command, payload, progress=None, *, timeout=158):
    """No retries, including when a timeout follows an accepted submission."""
    request = payload.encode("utf-8")
    if not 0 < len(request) <= 65536 or not request.endswith(b"\n"):
        raise ValueError("Invalid request size")
    end = time.monotonic() + timeout

    def remaining():
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError("Reply timed out")
        return left

    result = accepted = prior = None
    pending = bytearray()
    count = size = 0
    dispatch_possible = False
    with (
        subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0
        ) as child,
        selectors.DefaultSelector() as io,
    ):
        try:
            for pipe in (child.stdin, child.stdout):
                os.set_blocking(pipe.fileno(), False)
            io.register(child.stdout, selectors.EVENT_READ)
            io.register(child.stdin, selectors.EVENT_WRITE)
            while io.get_map():
                for key, _ in io.select(remaining()):
                    if key.fileobj is child.stdin:
                        try:
                            request = request[os.write(key.fd, request) :]
                        except BlockingIOError:
                            continue
                        if not request:
                            io.unregister(child.stdin)
                            child.stdin.close()
                        continue
                    try:
                        chunk = os.read(key.fd, 16384)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        io.unregister(child.stdout)
                        continue
                    size += len(chunk)
                    if size > 400000:
                        raise ValueError("Reply is too large")
                    pending.extend(chunk)
                    while (cut := pending.find(b"\n")) >= 0:
                        line = bytes(pending[:cut])
                        del pending[: cut + 1]
                        count += 1
                        if count > 100 or result is not None:
                            raise ValueError("Unexpected adapter output")
                        row = json.loads(line, object_pairs_hook=_unique)
                        if not isinstance(row, dict):
                            raise ValueError("Invalid adapter message")
                        event = row.get("type")
                        if event == "result":
                            if row.get("status") == "rate_limited" and (
                                dispatch_possible or not _local_busy(row, accepted, payload)
                            ):
                                raise ValueError("Unverified busy status")
                            if row.get("status") == "complete" and (
                                not accepted or any(row.get(k) != accepted[k] for k in ("session_id", "admission_id"))
                            ):
                                raise ValueError("Mismatched answer")
                            result = row
                            continue
                        if event == "accepted":
                            if accepted or not all(
                                isinstance(row.get(k), str) and row[k] for k in ("session_id", "admission_id")
                            ):
                                raise ValueError("Invalid admission")
                            accepted = row
                            phase = "accepted"
                        elif event == "progress" and accepted:
                            phase = row.get("phase")
                            if phase != "response":
                                dispatch_possible = True
                            if not isinstance(phase, str) or phase == "accepted" or phase not in PHASE:
                                continue
                        else:
                            raise ValueError("Unexpected adapter message")
                        if progress:
                            # Header only. A completed approach call returns a
                            # preview. It cannot establish motion or success.
                            if phase == "response" and prior == "approach":
                                progress("Waiting for arrival…")
                            elif phase == "response":
                                progress(_step(row, accepted) or PHASE[phase])
                            else:
                                progress(PHASE[phase])
                        prior = phase
            if child.wait(timeout=remaining()) or pending or not result:
                raise RuntimeError("Incomplete adapter response")
            return result
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
