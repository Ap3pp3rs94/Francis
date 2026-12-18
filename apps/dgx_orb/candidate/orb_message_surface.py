"""Run the Orb message companion on its verified desktop session."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import signal
import socket
import stat
import sqlite3
from francis_reply_stream import receive
import threading

from orb_desktop_env import bind_explicit_desktop
from orb_desktop_binding import verify_desktop
from orb_bubble_motion import read_live_status, shown_center
from francis_companion import BUBBLE
from orb_message_store import Full, OrbMessages


# Bind host tools to the login account even when tests isolate preferences via HOME.
ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

_HERE = Path(__file__).resolve().parent
_LIVE = ACCOUNT_HOME / ".hermes/profiles/francis/artifacts/orb-artcraft/runtime"
_CHAT_PYTHON = ACCOUNT_HOME / ".hermes/tools/python-3.14.9+20261021-linux-arm64/bin/python3"


def live_center(path):
    status = read_live_status(path)
    if status is None:
        return None
    if status.get("galaxy_open") is True:
        # Keep the message entry point out of the center of the expanded map.
        # The map reserves the last 177 px of this row for Review.
        width = status["screen"][0]
        return max(30, width - 490), (90 if width >= 1440 else 162)
    return shown_center(status)


def send_francis(message, directory, progress=None, *, recent=()):
    from francis_bolt_chat import context

    args = ["/usr/bin/python3", "-I", "-B", str(_HERE / "francis_bolt_chat.py"), "--local-reply"]
    data = {"text": BUBBLE + message["text"], "input_id": message["input_id"]}
    if message.get("orb_context"):
        data["orb_context"] = message["orb_context"]
    data["history"] = context(recent)
    payload = json.dumps(data, ensure_ascii=False) + "\n"
    return receive(args, payload, progress)


def _prepare_reply():
    # No draft, database, or application context enters this process.
    import subprocess

    try:
        subprocess.run(
            ["/usr/bin/python3", "-IB", str(_HERE / "francis_warm.py"), "--open"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=11,
            cwd="/",
            env={"HOME": str(Path.home()), "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
        )
    except (OSError, subprocess.SubprocessError):
        pass  # Ordinary Send can always make its own selection.


def bind_chat_gesture(bubble, GLib, on_open=None):
    """Listen on the private per-user runtime directory; never accept message text."""
    directory = Path(GLib.get_user_runtime_dir())
    meta = directory.stat()
    if meta.st_uid != os.getuid() or meta.st_mode & 0o077:
        raise PermissionError("Orb chat requires a private desktop runtime directory")
    path = directory / "francis-orb-chat.sock"
    if path.exists() or path.is_symlink():
        meta = path.lstat()
        if not stat.S_ISSOCK(meta.st_mode) or meta.st_uid != os.getuid():
            raise PermissionError("Unexpected Orb chat socket")
        path.unlink()
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK)
    try:
        listener.bind(str(path))
        path.chmod(0o600)
        inode = path.stat().st_ino

        def received(_fd, condition):
            if not condition & GLib.IO_IN:
                return True
            try:
                data = listener.recv(5)
            except BlockingIOError:
                return True
            if len(data) == 4 and (when := int.from_bytes(data, "big")):
                bubble.open_chat(when)
                if on_open is not None:
                    on_open()
            return True

        watch = GLib.io_add_watch(listener.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN, received)
    except BaseException:
        listener.close()
        raise

    def close():
        GLib.source_remove(watch)
        listener.close()
        try:
            if path.lstat().st_ino == inode:
                path.unlink()
        except FileNotFoundError:
            pass

    return close


def run_surface(store, center, send=send_francis, *, binding=None, status_path=None, right_click_only=False):
    from orb_message_bubble import OrbMessageBubble
    from gi.repository import GLib, Gtk

    okay, _ = Gtk.init_check([])
    if not okay:
        raise RuntimeError("The selected desktop is unavailable to GTK")
    lock = os.open(store.file.parent / "surface.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock)
        return
    store.mark_interrupted()

    controller = None
    current = None
    question_status = None

    def status_for(token, message):
        if token is current and question_status is None and not bubble._closed:
            bubble._set_status(message, message == "Visit unconfirmed · Check Presence")
        return False

    def failed_body(key, ident):
        # Read the exact current message on demand. A deleted exchange, a
        # later turn or an active question invalidates the edit affordance.
        if current is not None or question_status is not None or bubble._closed:
            return
        if controller and (
            controller.closed
            or controller.stopping
            or controller.sending
            or controller.card_review
            or controller.card_dirty
            or controller.card_cancel
        ):
            return
        try:
            rows = store.rows(after=key - 1)
            if len(rows) != 1 or store.pending_question() is not None:
                return
            row = rows[0]
            if (
                row["id"] == key
                and row["author"] == "You"
                and row.get("input_id") == ident
                and row.get("status") == "unconfirmed"
                and row.get("reply_to") is None
            ):
                return row["body"]
        except (RuntimeError, OSError, KeyError, sqlite3.Error):
            return

    def finished(token, ok, extra, receipt=None, busy=None):
        nonlocal current, question_status
        offer = token is current and busy and not ok and question_status is None
        if controller:
            controller.finish_send(ok, extra)
        if token is current:
            current = None
            if (
                ok
                and receipt
                and controller
                and controller.listen
                and not controller.closed
                and not bubble._closed
                and question_status is None
            ):
                from francis_listen import Answer

                turn, ident, marker, raw = receipt
                controller.listen.offer(Answer(marker, raw, store, turn=(turn, ident)))
        elif question_status is not None:
            # An answer can finish sooner than the next store poll.
            try:
                if store.answer(question_status) is not None:
                    question_status = None
            except (RuntimeError, OSError, sqlite3.Error):
                pass
        if not bubble._closed:
            bubble.transport_state(current is not None, question_status)
            if offer:
                key, ident = busy
                if failed_body(key, ident) is None:
                    bubble._set_status("Conversation changed. Check the latest message.", True)
                else:
                    bubble._set_status("Local model busy. No automatic retry.", True)
                    if hasattr(bubble, "offer_edit"):
                        bubble.offer_edit(key, lambda: failed_body(key, ident))
            if controller and controller.listen:
                controller.listen.sync()
        return False

    def local_check(text, token, linked):
        # Do not create a human message, model turn, history entry or story.
        # A card can never become the answer to a question that arrived later.
        nonlocal current
        from francis_local_reply import review, PAUSED, FAILED, QUESTION
        from francis_plan_review import Plan, STALE as PLAN_STALE, review as plan_review

        ticket, model = linked
        plan = type(ticket) is Plan

        def attached():
            return controller.last_card is ticket and ticket.matches(controller.home) and controller.home.model is model

        if not plan and controller.home and not controller.home.closed and controller.home.scope != ticket.scope:
            bubble._finish(False, "Return to the original workspace in Home before checking this draft.")
            return
        if plan and not attached():
            bubble._finish(False, PLAN_STALE)
            return
        if text != ticket.text or current is not None:
            bubble._finish(False, FAILED)
            return
        if question_status is not None or store.pending_question() is not None:
            bubble._finish(False, QUESTION)
            return
        if not controller.active():
            bubble._finish(False, PAUSED)
            return
        controller.speaker.stop()
        controller.attention.hold(controller.read())
        cancel = controller.card_cancel = threading.Event()
        current = token
        bubble.transport_state(True)
        bubble._set_status("Checking this card locally…", False)

        def settle(ok, answer):
            nonlocal current
            if token is not current:
                return False
            current = controller.card_cancel = None
            if controller.closed or bubble._closed:
                return False
            try:
                if cancel.is_set() or not controller.active():
                    ok, answer = False, PAUSED
                elif question_status is not None or store.pending_question() is not None:
                    ok, answer = False, QUESTION
                elif plan and not attached():
                    ok, answer = False, PLAN_STALE
                elif (
                    controller.card_review is not linked
                    or bubble._pending != text
                    or bubble.entry.get_text() != text
                    or (ok and not ticket.validate(model))
                ):
                    ok, answer = False, FAILED
            except Exception:
                ok, answer = False, FAILED
            if ok:
                controller.card_review = None
                bubble.card_mode(False)
                marker = object()
                bubble._finish(True, "Local review · not saved to chat", row_id=marker)
                bubble._show_message(answer, "Francis", reveal=False, row_id=marker)
                controller.card_link(ticket, reviewed_model=None if plan else model)
                controller.plan_marker = marker if plan else None
                bubble._show_review_start(marker)
            else:
                bubble._finish(False, answer)
            bubble.transport_state(False, question_status)
            if ok and controller.listen:
                from francis_listen import Answer

                controller.listen.offer(Answer(marker, answer, store, source=linked))
            return False

        def check():
            try:
                result = (plan_review if plan else review)(ticket, model, cancel)
            except Exception:
                result = (False, FAILED)
            GLib.idle_add(settle, *result)

        try:
            threading.Thread(target=check, name="francis-local-check", daemon=True).start()
        except RuntimeError:
            settle(False, FAILED)

    def deliver(text):
        if controller and controller.stopping:
            bubble.reply_finished(False, "Francis is closing.")
            return
        nonlocal current
        if controller:
            controller.stop_introduction()
            if controller.listen:
                controller.listen.clear()
        # Capture the exact question displayed when Send was pressed. An
        # expired answer cannot become an unrelated new model submission.
        question = question_status
        token = object()
        if current is not None and question is None:
            bubble.reply_finished(False, "Francis is still working. Your draft is here.")
            return
        if controller and controller.card_dirty:
            bubble._finish(False, "Edited local draft. Switch to chat first.")
            return
        linked = controller.card_review if controller else None
        if linked is not None:
            local_check(text, token, linked)
            return
        # In-band answers and explicit card reviews always keep their own routes.
        # Only a new operator submission can navigate. Never reparse the log.
        if controller and question is None and bubble._answering is None:
            from francis_catch import requested, open_from_reply

            if requested(text):
                try:
                    problem = open_from_reply(controller, text)
                except Exception:
                    problem = "I couldn’t open that view. Refresh Home. Your draft stays here."
                if problem:
                    bubble._finish(False, problem)
                return
        extra = controller.outgoing(text) if controller else {}
        serial = controller.intro_serial if controller else None

        def speak_once(ident):
            if (
                controller
                and current is token
                and question_status is None
                and not bubble._closed
                and controller.intro_serial == serial
            ):
                try:
                    # History deletion or a new question beats a delayed UI callback.
                    pair = store.rows(after=ident - 1)
                    if (
                        not pair
                        or pair[0]["id"] != ident
                        or pair[0]["status"] != "complete"
                        or pair[0]["author"] != "You"
                        or pair[0]["body"] != text.strip()
                        or not any(
                            r["reply_to"] == ident and r["author"] == "Francis" and r["status"] == "ready" for r in pair
                        )
                        or store.pending_question() is not None
                    ):
                        raise RuntimeError
                    controller.introduce(serial)
                except (OSError, RuntimeError, sqlite3.Error):
                    bubble._set_status("Voice request expired.", True)
            return False

        if question is None:
            current = token
        bubble.transport_state(current is not None, None)

        def progress(message):
            GLib.idle_add(status_for, token, message)

        receipt = busy = None

        def transport():
            nonlocal receipt, busy

            try:
                item = store.post_human(text, expected_question=question)
            except Full:
                bubble.reply_finished(False, "History full. Nothing sent. Review local history to free space.")
                return
            except Exception:
                bubble.reply_finished(False, "Could not queue your message. Your draft is still here.")
                return
            if "question" in item:
                bubble.reply_finished(True, "Reply sent to the Orb’s active request.", row_id=item["id"])
                return
            if controller and question is None and not extra.get("question"):
                from francis_bolt_chat import voice_intent

                command = voice_intent(item["text"])
                if command:
                    # No history replay, no model inference and no tool dispatch.
                    reply = (
                        "You requested a short spoken introduction. Hide Reply to stop it. "
                        "Your own messages stay off the speakers."
                        if command == "intro"
                        else "I cancelled any introduction in this window."
                    )
                    try:
                        store.settle(item["id"], reply=reply)
                    except (OSError, RuntimeError, ValueError, sqlite3.Error):
                        bubble.reply_finished(True, "Voice unavailable. Check the conversation.", row_id=item["id"])
                        return False
                    bubble.reply_finished(
                        True, "Voice requested." if command == "intro" else "Voice stopped.", row_id=item["id"]
                    )
                    if command == "intro":
                        GLib.idle_add(speak_once, item["id"])
                    return True
            bubble.reply_finished(True, "Waiting for Francis…", row_id=item["id"])
            # Only accepted, standalone human turns may request a local tour.
            # A missing map must never swallow or replace the normal reply.
            if controller and not extra.get("question") and not controller.stopping:
                try:
                    controller.request_story(text)
                except Exception:
                    pass
            try:
                if extra:
                    item["orb_context"] = extra
                if send is send_francis:
                    result = send(item, store.file.parent, progress, recent=store.rows())
                else:
                    result = send(item, store.file.parent)
                reply = result.get("text")
                if result.get("status") == "complete" and isinstance(reply, str) and reply.strip():
                    from francis_visit_receipt import checked_note

                    label = checked_note(result)
                    body = reply.strip()[:4000]
                    store.settle(item["id"], reply=body, visit=label)
                    if (
                        controller
                        and controller.listen
                        and label is None
                        and result.get("orb_tools_completed") == []
                        and "orb_visit_status" not in result
                        and len(reply.strip()) <= 4000
                        and not extra.get("question")
                    ):
                        from francis_listen import answer_marker

                        marker = answer_marker(store, item["id"], item["input_id"], body)
                        if marker is not None:
                            receipt = (item["id"], item["input_id"], marker, body)
                    note = "Francis used Orb tools." if result.get("orb_tools_completed") else "Francis replied."
                    GLib.idle_add(status_for, token, label or note)
                    return True
                store.settle(item["id"])
                if (
                    result.get("status") == "rate_limited"
                    and result.get("orb_tools_completed") == []
                    and set(result) <= {"type", "session_id", "admission_id", "status", "orb_tools_completed"}
                    and not extra.get("question")
                    and question is None
                ):
                    busy = (item["id"], item["input_id"])
                    return False
                note = {
                    "local_unavailable": "The local model is unavailable or the reply could not be verified. Type /model to check your options.",
                    "gateway_unavailable": "Francis isn’t reachable. Your message is still in the bubble.",
                    "action_required": "Francis needs attention in the Orb chat. Your message is still here.",
                    "rate_limited": "Local model busy. Check the conversation before trying again.",
                    "orb_tools_unavailable": "Francis’s desktop tools are unavailable. No action was taken.",
                    "orb_tools_scope_unverified": "Francis couldn’t verify its desktop tools. No action was taken.",
                    "failed": "Francis couldn’t complete the reply. Your message is still here.",
                }.get(result.get("status"), "Could not confirm a reply. Check the Orb chat before sending again.")
                bubble.set_status(note, error=True)
            except Exception:
                try:
                    store.settle(item["id"])
                except Exception:
                    pass
                bubble.set_status("Could not confirm a reply. Check the Orb chat before sending again.", error=True)

        def worker():
            ok = False
            try:
                ok = transport() is True
            finally:
                GLib.idle_add(finished, token, ok, extra, receipt, busy)

        try:
            threading.Thread(target=worker, name="orb-reply", daemon=True).start()
        except RuntimeError:
            finished(token, False, extra)
            bubble.reply_finished(False, "Reply unavailable. Your draft is here.")

    bubble = OrbMessageBubble(deliver, center, right_click_only=right_click_only)
    if status_path is not None:
        bubble.watch_motion(status_path)
    bubble.set_status("Ready")
    last = 0

    def displayed(row):
        if row.get("visit") == "Visit unconfirmed · Check Presence":
            return row["visit"] + "\n\n" + row["body"]
        return row["body"]

    for row in store.rows():
        last = row["id"]
        bubble.show_message(displayed(row), row["author"], reveal=False, row_id=row["id"])

    def refresh():
        nonlocal last, question_status
        if controller and controller.card_cancel is not None and not controller.active():
            controller.card_cancel.set()
        try:
            for row in store.rows(after=last):
                last = row["id"]
                if row["author"] == "Francis":
                    bubble.show_message(displayed(row), row_id=row["id"])
            pending = store.pending_question()
            if pending != question_status:
                if controller and controller.listen and pending is not None:
                    controller.listen.clear()
                if controller and pending is not None and controller.last_card is not None:
                    controller.clear_link()
                if controller and (controller.card_dirty or controller.card_review is not None) and pending is not None:
                    if controller.card_cancel is not None:
                        controller.card_cancel.set()
                    bubble.set_status("A question is waiting. Clear the local review draft before answering.")
                elif pending is not None:
                    bubble.set_status(
                        "Question waiting. Click Send to use this draft as your answer."
                        if bubble.entry.get_text().strip()
                        else "Francis is waiting for your reply."
                    )
                elif store.answer(question_status) is None:
                    bubble.set_status("The request expired. Your draft stays here.")
                question_status = pending
                bubble.transport_state(current is not None, pending)
        except (RuntimeError, OSError, sqlite3.Error):
            pass
        return True

    if binding is not None:
        from francis_center import Center, register
        from francis_launcher import stop

        controller = Center(bubble, store, status_path, binding, app=register(), stop=stop, local_review=True)
        from francis_catch import destination

        bubble._local_navigation = destination

    def prepare_open():
        if (
            send is send_francis
            and not bubble._closed
            and current is None
            and question_status is None
            and (
                not controller
                or (not controller.stopping and controller.card_review is None and not controller.card_dirty)
            )
        ):
            threading.Thread(target=_prepare_reply, daemon=True).start()

    close_gesture = bind_chat_gesture(bubble, GLib, prepare_open) if right_click_only else None
    timer = GLib.timeout_add(250, refresh)
    signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(Gtk.main_quit))
    signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(Gtk.main_quit))
    try:
        Gtk.main()
    finally:
        GLib.source_remove(timer)
        if close_gesture:
            close_gesture()
        if controller:
            controller.close()
        bubble.close()
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description="Show the Francis Orb message companion")
    parser.add_argument("--display", required=True)
    parser.add_argument("--bus", required=True)
    parser.add_argument("--xauthority", required=True)
    args = parser.parse_args()
    binding = bind_explicit_desktop(display=args.display, bus=args.bus, xauthority=args.xauthority)
    os.environ.update(verify_desktop(binding), GDK_BACKEND="x11")
    os.environ.pop("WAYLAND_DISPLAY", None)
    status_path = _LIVE / "overlay-galaxy-status.json"
    run_surface(
        OrbMessages(_HERE / "runtime"),
        lambda: live_center(status_path),
        binding=binding,
        status_path=status_path,
        right_click_only=True,
    )


if __name__ == "__main__":
    main()
