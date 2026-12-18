#!/usr/bin/env python3
"""Private local gateway client for the Orb bubble.

Run with the Hermes bundled Python. ``--probe`` never creates a chat or sends
a prompt. A normal invocation reads one JSON request from stdin and writes
JSON lines to stdout. It never starts/restarts the gateway or resolves secrets.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import stat
import sys
import uuid


# Bind host tools to the login account even when tests isolate preferences via HOME.
ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)

HERMES_ROOT = str(ACCOUNT_HOME / ".hermes/hermes-agent")
PROFILE_HOME = str(ACCOUNT_HOME / ".hermes/profiles/francis")
MAX_TEXT = 16384
MAX_REPLY = 65536
TIMEOUT = 120
RECEIPT_POLL = 3.0
ID = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
ORB_TOOLSET = "orb_desktop"
ORB_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
DEFERRED_TOOLS = frozenset(("tool_search", "tool_describe", "tool_call"))
ORB_TOOLS = frozenset(
    "mcp__orb_desktop__" + name
    for name in (
        "orb_move",
        "orb_list_desktop_apps",
        "orb_select_desktop_app",
        "orb_observe_app",
        "orb_app_controls",
        "orb_open_browser",
        "orb_locate_browser",
        "orb_observe_browser",
        "orb_browser_targets",
        "orb_navigate",
        "orb_browser_type",
        "orb_browser_drag",
        "orb_open_scratchpad",
        "orb_post_message",
        "orb_ask_owner",
        "orb_app_desktop_key",
        "orb_app_desktop_drag",
        "orb_app_desktop_type",
        "orb_start_takeover",
        "orb_end_takeover",
        "orb_app_type",
        "orb_app_button",
        "orb_app_caret",
        "orb_app_slider",
    )
)
OPTIONAL_ORB_TOOLS = frozenset(
    "mcp__orb_desktop__" + name
    for name in (
        "orb_approach_app",
        "orb_visit_app",
        "orb_arrival",
        "orb_explore_dgx",
        "orb_click_chrome_icon",
    )
)


class Refusal(Exception):
    pass


def emit(value):
    print(json.dumps(value, ensure_ascii=True, separators=(",", ":")), flush=True)


def read_request(stream):
    raw = stream.buffer.readline(65537)
    if len(raw) > 65536 or not raw.endswith(b"\n"):
        raise Refusal("invalid_request")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise Refusal("invalid_request") from None
    if not isinstance(data, dict) or set(data) not in ({"text", "input_id"}, {"text", "input_id", "orb_context"}):
        raise Refusal("invalid_request")
    text, input_id = data["text"], data["input_id"]
    if (
        not isinstance(text, str)
        or not text.strip()
        or len(text.encode("utf8")) > MAX_TEXT
        or not isinstance(input_id, str)
        or not ID.fullmatch(input_id)
    ):
        raise Refusal("invalid_request")
    if "orb_context" in data:
        extra = data["orb_context"]
        if (
            not isinstance(extra, dict)
            or not set(extra) <= {"question", "goal", "recent_category", "reviewed_role"}
            or any(not isinstance(s, str) or not s.isprintable() or len(s) > 160 for s in extra.values())
        ):
            raise Refusal("invalid_request")
        return text, input_id, extra
    return text, input_id


def open_state_dir(path):
    path = Path(path)
    if not path.is_absolute():
        raise Refusal("invalid_state_dir")
    try:
        path.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        st = os.fstat(fd)
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            os.close(fd)
            raise Refusal("invalid_state_dir")
        lock = os.open("chat.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=fd)
        lockstat = os.fstat(lock)
        if not stat.S_ISREG(lockstat.st_mode) or lockstat.st_uid != os.getuid() or lockstat.st_mode & 0o077:
            os.close(lock)
            os.close(fd)
            raise Refusal("invalid_state_dir")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(lock)
            os.close(fd)
            raise Refusal("session_busy") from None
        return fd, lock
    except Refusal:
        raise
    except OSError:
        raise Refusal("invalid_state_dir") from None


def read_state(fd):
    try:
        file = os.open("chat-session.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
    except FileNotFoundError:
        return None
    except OSError:
        raise Refusal("invalid_session_state") from None
    try:
        st = os.fstat(file)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > 4096:
            raise Refusal("invalid_session_state")
        data = json.loads(os.read(file, 4097))
        if (
            not isinstance(data, dict)
            or set(data) != {"session_id", "create_id"}
            or not isinstance(data["session_id"], str)
            or (data["session_id"] and not ID.fullmatch(data["session_id"]))
            or not isinstance(data["create_id"], str)
            or not ID.fullmatch(data["create_id"])
        ):
            raise Refusal("invalid_session_state")
        return data
    except (ValueError, UnicodeDecodeError):
        raise Refusal("invalid_session_state") from None
    finally:
        os.close(file)


def save_state(fd, data):
    tmp = ".chat-session-" + uuid.uuid4().hex
    try:
        f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=fd)
        try:
            payload = json.dumps(data, separators=(",", ":")).encode("ascii")
            with os.fdopen(f, "wb") as out:
                out.write(payload)
                out.flush()
                os.fsync(out.fileno())
        except BaseException:
            raise
        os.replace(tmp, "chat-session.json", src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    except OSError:
        try:
            os.unlink(tmp, dir_fd=fd)
        except OSError:
            pass
        raise Refusal("session_state_unavailable") from None


def verify_chat_only(snapshot):
    info = snapshot.get("info") if isinstance(snapshot, dict) else None
    if not isinstance(info, dict) or info.get("enabled_toolsets") != [] or info.get("tool_count") != 0:
        raise Refusal("chat_policy_unverified")
    tools = info.get("tools")
    if not isinstance(tools, dict) or any(tools.values()):
        raise Refusal("chat_policy_unverified")


async def verify_tool_policy(client, snapshot, session_id, orb_tools):
    if not orb_tools:
        verify_chat_only(snapshot)
        return frozenset()
    info = snapshot.get("info") if isinstance(snapshot, dict) else None
    if not isinstance(info, dict) or info.get("enabled_toolsets") not in ([ORB_TOOLSET], ["mcp-" + ORB_TOOLSET]):
        raise Refusal("orb_tools_scope_unverified")
    inventory = info.get("tools")
    if not isinstance(inventory, dict) or not all(isinstance(group, list) for group in inventory.values()):
        raise Refusal("orb_tools_scope_unverified")
    names = [name for group in inventory.values() for name in group]
    allowed = ORB_TOOLS | OPTIONAL_ORB_TOOLS
    if (
        not all(isinstance(name, str) and name in allowed | DEFERRED_TOOLS for name in names)
        or len(set(names)) != len(names)
        or len(names) != info.get("tool_count")
    ):
        raise Refusal("orb_tools_scope_unverified")
    # Hermes may expose only the deferred discovery wrappers in the model inventory.
    # Validate their backing catalog as well as the tools offered directly to the model.
    try:
        catalog = await client.rpc("tools.show", session_id=session_id, _timeout=8)
        backing = [tool["name"] for section in catalog["sections"] for tool in section["tools"]]
    except (KeyError, TypeError):
        raise Refusal("orb_tools_scope_unverified") from None
    if (
        not all(isinstance(name, str) and name in allowed for name in backing)
        or len(set(backing)) != len(backing)
        or len(backing) != catalog.get("total")
    ):
        raise Refusal("orb_tools_scope_unverified")
    if not ORB_TOOLS <= set(backing) or (not DEFERRED_TOOLS <= set(names) and set(backing) != set(names)):
        raise Refusal("orb_tools_unavailable")
    return frozenset(backing) | frozenset(names)


def settled_reply(receipt, session_id, admission, streamed=None):
    if not isinstance(receipt, dict) or receipt.get("status") != "terminal":
        return None
    # Newer gateways echo the durable admission identity. Never relabel
    # an explicitly different turn as this one, including after reconnect.
    ref = receipt.get("ref", {})
    if (
        not isinstance(ref, dict)
        or ref.get("session_id", session_id) != session_id
        or ref.get("profile_id", PROFILE_HOME) != PROFILE_HOME
        or receipt.get("session_id", session_id) != session_id
        or receipt.get("admission_id", admission) != admission
    ):
        raise Refusal("receipt_mismatch")
    result = {"type": "result", "session_id": session_id, "admission_id": admission}
    outcome = receipt.get("outcome")
    stored = receipt.get("result")
    stored = stored if isinstance(stored, dict) else {}
    if outcome == "completed":
        reply = stored.get("final_response") or streamed
        if isinstance(reply, str) and reply.strip() and len(reply.encode("utf8")) <= MAX_REPLY:
            return {**result, "status": "complete", "text": reply}
        return {**result, "status": "reply_unavailable"}
    if outcome in ("interrupted", "cancelled"):
        return {**result, "status": "interrupted"}
    if outcome in ("failed", "rejected"):
        limited = stored.get("failure_reason") in ("rate_limit", "upstream_rate_limit")
        return {**result, "status": "rate_limited" if limited else "failed"}
    return {**result, "status": "outcome_unconfirmed"}


# The surface needs only a named phase. Never relay arguments, window titles,
# provider text, model reasoning, results or identifiers as a status message.
_PHASES = {
    "orb_explore_dgx": "inventory",
    "orb_list_desktop_apps": "windows",
    "orb_select_desktop_app": "select",
    "orb_approach_app": "approach",
    "orb_visit_app": "approach",
    "orb_arrival": "arrival",
    "orb_observe_app": "inspect",
    "orb_app_controls": "inspect",
    "orb_move": "move",
    "orb_ask_owner": "question",
    "orb_app_desktop_key": "keyboard",
    "orb_app_desktop_drag": "drag",
    "orb_app_desktop_type": "keyboard",
    "orb_browser_type": "keyboard",
    "orb_browser_drag": "drag",
    "orb_navigate": "browser",
    "orb_observe_browser": "browser",
    "orb_click_chrome_icon": "launcher",
    "orb_open_browser": "browser",
}


def _orb_call(name, payload, tools):
    """Read one admitted tool name, with no arguments or result text in the UI."""
    if not isinstance(name, str) or name not in tools:
        return None
    if name == "tool_call":
        args = payload.get("args")
        if not isinstance(args, dict):
            return None
        calls = args.get("calls", [args])
        if isinstance(calls, str) and len(calls) <= 8192:
            try:
                calls = json.loads(calls)
            except (ValueError, RecursionError):
                return None
        if isinstance(calls, dict):
            calls = [calls]
        if not (isinstance(calls, list) and len(calls) == 1 and isinstance(calls[0], dict)):
            return None
        name = calls[0].get("name")
    if not isinstance(name, str) or name not in tools or name not in ORB_TOOLS | OPTIONAL_ORB_TOOLS:
        return None
    return name


def phase_for(name, payload, tools):
    if name in ("tool_search", "tool_describe"):
        return "discovery"
    name = _orb_call(name, payload, tools)
    if not name:
        return "call"
    return _PHASES.get(name.removeprefix("mcp__orb_desktop__"), "call")


async def wait_for_reply(client, session_id, admission, *, timeout=TIMEOUT, tools=frozenset(), progress=None):
    def stamp(frame, *, full=False):
        nonlocal epoch
        if not visits:
            return
        fields = ("authority_epoch", "execution_generation", "replay_epoch")
        value = tuple(frame.get(k) for k in fields)
        if epoch is None:
            if full:
                epoch = value
            return
        for key, was, now in zip(fields, epoch, value):
            if full or key in frame:
                if type(was) is not type(now) or was != now:
                    visits.invalidate()

    async def check(streamed=None):
        receipt = await client.rpc(
            "prompt.receipt", session_id=session_id, admission_id=admission, include_result=True, _timeout=6
        )
        if isinstance(receipt, dict) and receipt.get("status") == "terminal":
            stamp(receipt)
        return settled_reply(receipt, session_id, admission, streamed)

    deadline = asyncio.get_running_loop().time() + timeout
    next_check = asyncio.get_running_loop().time() + RECEIPT_POLL
    reply = None
    observed_tools = set()
    visits = _sibling("francis_visit_receipt").Tracker() if "mcp__orb_desktop__orb_visit_app" in tools else None
    epoch = None
    pending_call = None
    last_phase = None
    reports = 0
    try:
        while (remaining := deadline - asyncio.get_running_loop().time()) > 0:
            delay = min(remaining, max(0.001, next_check - asyncio.get_running_loop().time()))
            try:
                event = await asyncio.wait_for(client.events.get(), timeout=delay)
            except TimeoutError:
                event = None
            if isinstance(event, Exception):
                break
            if event is not None:
                params = event.get("params") or {}
                payload = params.get("payload") or {}
                if params.get("session_id") == session_id and isinstance(payload, dict):
                    kind = params.get("type")
                    if visits and kind == "session.replay_gap":
                        visits.invalidate()
                    event_admission = params.get("admission_id") or payload.get("admission_id")
                    if kind in ("approval.request", "clarify.request") and (
                        event_admission == admission or not tools and event_admission is None
                    ):
                        return {
                            "type": "result",
                            "status": "action_required",
                            "session_id": session_id,
                            "admission_id": admission,
                        }
                    if (
                        params.get("admission_id") is not None
                        and payload.get("admission_id") is not None
                        and params["admission_id"] != payload["admission_id"]
                    ):
                        if visits and admission in (params["admission_id"], payload["admission_id"]):
                            visits.invalidate()
                        continue
                    if event_admission == admission:
                        if kind in ("tool.start", "tool.complete"):
                            name = payload.get("name")
                            if not isinstance(name, str) or name not in tools:
                                raise Refusal("unexpected_tool_activity")
                            if visits:
                                stamp(params, full=True)
                                visits.feed(kind, payload)
                            if kind == "tool.start":
                                pending_call = _orb_call(name, payload, tools) if name == "tool_call" else None
                                step = phase_for(name, payload, tools)
                            elif payload.get("is_error") is True:
                                pending_call = None
                                step = "refused"
                            else:
                                # Even a successful transport call is not proof of arrival or of an effect.
                                completed = _orb_call(name, payload, tools)
                                if (
                                    payload.get("is_error") is False
                                    and completed
                                    and (name != "tool_call" or completed == pending_call)
                                ):
                                    observed_tools.add(completed)
                                pending_call = None
                                step = "response"
                            if progress and step != last_phase and reports < 96:
                                progress(step)
                                last_phase = step
                                reports += 1
                        if kind == "message.complete":
                            stamp(params)
                            reply = payload.get("text") or payload.get("content")
                            next_check = 0
            if asyncio.get_running_loop().time() >= next_check:
                terminal = await check(reply)
                if terminal is not None:
                    if observed_tools:
                        terminal["orb_tools_completed"] = sorted(observed_tools)
                    if visits and terminal.get("status") == "complete":
                        status = visits.finish()
                        if status:
                            terminal["orb_visit_status"] = status
                    return terminal
                next_check = asyncio.get_running_loop().time() + RECEIPT_POLL
    except Refusal:
        raise
    except Exception:
        pass
    unconfirmed = {
        "type": "result",
        "status": "outcome_unconfirmed",
        "session_id": session_id,
        "admission_id": admission,
    }
    if visits:
        visits.invalidate()
        note = visits.finish()
        if note:
            unconfirmed["orb_visit_status"] = note
    return unconfirmed


def bootstrap():
    os.environ["HERMES_HOME"] = PROFILE_HOME
    sys.path.insert(0, HERMES_ROOT)
    import hermes_bootstrap  # noqa: F401 -- uses Hermes' pinned dependency environment


def _sibling(name):
    # -I deliberately omits the script directory. Load only these local adapters,
    # without changing where Hermes resolves its own modules.
    import importlib.util

    source = Path(__file__).resolve().with_name(name + ".py")
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare_turn(text, info, tools, context=None):
    companion = _sibling("francis_companion")
    body = companion.bubble_body(text)
    if body is None:
        return {"text": text}  # Existing non-bubble operator requests stay unchanged.
    if not body.strip():
        raise Refusal("invalid_request")
    motion = _sibling("orb_bubble_motion")
    status_path = Path(PROFILE_HOME) / "artifacts/orb-artcraft/runtime/overlay-galaxy-status.json"
    status = motion.read_live_status(status_path)
    geometry = None
    if status and status.get("galaxy_open") is False and companion.needs_motion(body):
        config = Path(__file__).resolve().parent.parent / "targets-routine.json"
        geometry = motion.movement_geometry(status_path, config)
        # Do not combine positions sampled on opposite sides of a move.
        if geometry and geometry.get("current_marker") != status.get("orb_center"):
            geometry = None
    return companion.compose(body, info, tools, status, geometry, context=context)


async def run(probe, stage, state_fd, request, *, nvidia_model=None, orb_tools=False):
    from hermes_cli.gateway_runtime import discover_gateway_endpoint
    from hermes_cli.gateway_client import connect_gateway

    discovered = await asyncio.to_thread(discover_gateway_endpoint, PROFILE_HOME)
    if discovered.state != "ready" or discovered.endpoint is None:
        raise Refusal("gateway_unavailable")
    endpoint = discovered.endpoint
    if os.path.realpath(endpoint.profile_id) != os.path.realpath(PROFILE_HOME):
        raise Refusal("profile_mismatch")
    async with connect_gateway(endpoint=endpoint) as client:
        desc = await client.rpc("runtime.describe")
        if not isinstance(desc, dict) or os.path.realpath(str(desc.get("profile_id", ""))) != os.path.realpath(
            PROFILE_HOME
        ):
            raise Refusal("profile_mismatch")
        contract = desc.get("session_create") or {}
        if "toolsets" not in contract.get("parameters", []) or "cli" not in contract.get("sources", []):
            raise Refusal("chat_policy_unavailable")
        mode = "orb-tools" if orb_tools else "chat-only"
        if probe:
            emit({"type": "result", "status": "ready", "profile": "francis", "mode": mode})
            return
        state = read_state(state_fd)
        if not state:
            state = {"session_id": "", "create_id": uuid.uuid4().hex}
            save_state(state_fd, state)
        if state["session_id"]:
            snapshot = await client.rpc("session.resume", session_id=state["session_id"])
        else:
            # A stable create request ID yields the same staged session if retried.
            target_model = nvidia_model or (ORB_MODEL if orb_tools else None)
            snapshot = await client.rpc(
                "session.create",
                request_id=state["create_id"],
                source="cli",
                title=("Orb desktop " if orb_tools else "Orb chat ") + state["create_id"],
                toolsets=[ORB_TOOLSET] if orb_tools else [],
                **({"model": target_model, "provider": "nvidia"} if target_model else {}),
            )
        session_id = snapshot.get("stored_session_id") or snapshot.get("session_id")
        if not isinstance(session_id, str) or not ID.fullmatch(session_id):
            raise Refusal("invalid_session")
        if state["session_id"] and session_id != state["session_id"]:
            raise Refusal("session_mismatch")
        tools = await verify_tool_policy(client, snapshot, session_id, orb_tools)
        if not state["session_id"]:
            save_state(state_fd, {"session_id": session_id, "create_id": state["create_id"]})
        elif nvidia_model:
            outcome = await client.rpc(
                "session.mutate",
                session_id=session_id,
                operation="model",
                request_id=uuid.uuid4().hex,
                expected_revision=snapshot["revision"],
                expected_generation=snapshot["execution_generation"],
                payload={"model": nvidia_model, "provider": "nvidia"},
            )
            if outcome.get("status") == "confirmation_required":
                raise Refusal("model_confirmation_required")
            after = await client.rpc("session.resume", session_id=session_id)
            tools = await verify_tool_policy(client, after, session_id, orb_tools)
            info = after["info"]
            if info.get("model") != nvidia_model:
                raise Refusal("model_switch_unverified")
        if stage:
            emit(
                {
                    "type": "result",
                    "status": "staged",
                    "session_id": session_id,
                    "mode": mode,
                    "tool_count": len(tools & (ORB_TOOLS | OPTIONAL_ORB_TOOLS)),
                    "optional_tools": sorted(tools & OPTIONAL_ORB_TOOLS),
                }
            )
            return
        text, input_id, *extras = request
        turn = prepare_turn(text, snapshot["info"], tools, *extras) if orb_tools else {"text": text}
        try:
            receipt = await client.rpc("prompt.submit", session_id=session_id, input_id=input_id, **turn)
        except Exception:
            # The request may have reached the gateway; never resend automatically.
            emit({"type": "result", "status": "submission_unknown", "session_id": session_id})
            return
        admission = receipt.get("admission_id") if isinstance(receipt, dict) else None
        if not isinstance(admission, str) or not ID.fullmatch(admission):
            emit({"type": "result", "status": "submission_unconfirmed", "session_id": session_id})
            return
        emit({"type": "accepted", "session_id": session_id, "admission_id": admission})

        def progress(step):
            emit({"type": "progress", "phase": step})

        result = await wait_for_reply(
            client, session_id, admission, tools=tools, progress=progress if orb_tools else None
        )
    if result["status"] == "outcome_unconfirmed":
        # Read back the same admission once over a fresh connection. Submitting
        # again could duplicate a reply that was still reaching its receipt.
        try:
            async with asyncio.timeout(10), connect_gateway(endpoint=endpoint) as client:
                snapshot = await client.rpc("session.resume", session_id=session_id, _timeout=5)
                if snapshot.get("stored_session_id") != session_id:
                    raise Refusal("session_mismatch")
                await verify_tool_policy(client, snapshot, session_id, orb_tools)
                receipt = await client.rpc(
                    "prompt.receipt", session_id=session_id, admission_id=admission, include_result=True, _timeout=5
                )
                recovered = settled_reply(receipt, session_id, admission)
                if recovered:
                    if "orb_visit_status" in result:
                        recovered["orb_visit_status"] = result["orb_visit_status"]
                    result = recovered
        except Exception:
            pass
    emit(result)


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--probe", action="store_true")
    modes.add_argument("--stage", action="store_true")
    parser.add_argument("--state-dir")
    parser.add_argument("--nvidia-model", help="Select a hosted NVIDIA model for this chat only, while staging")
    parser.add_argument("--orb-tools", action="store_true", help="Allow only the verified Orb Desktop tools")
    args = parser.parse_args()
    fd = lock = None
    try:
        if args.nvidia_model and (
            not args.stage or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.nvidia_model)
        ):
            raise Refusal("invalid_model_selection")
        request = None if (args.probe or args.stage) else read_request(sys.stdin)
        if not args.probe:
            if not args.state_dir:
                raise Refusal("invalid_state_dir")
            fd, lock = open_state_dir(args.state_dir)
        bootstrap()
        asyncio.run(
            asyncio.wait_for(
                run(args.probe, args.stage, fd, request, nvidia_model=args.nvidia_model, orb_tools=args.orb_tools),
                timeout=20 if (args.probe or args.stage) else TIMEOUT + 30,
            )
        )
    except TimeoutError:
        emit(
            {
                "type": "result",
                "status": "timeout",
                "message": "The reply is still pending. Do not resend automatically.",
            }
        )
    except Refusal as exc:
        emit({"type": "result", "status": str(exc)})
    except Exception:
        # Gateway errors can carry URLs, credentials or prompt text; never echo them.
        emit({"type": "result", "status": "gateway_error"})
    finally:
        if lock is not None:
            os.close(lock)
        if fd is not None:
            os.close(fd)


if __name__ == "__main__":
    main()
