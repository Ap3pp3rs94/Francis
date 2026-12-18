"""One explicit local Reply turn on the existing owner-bound MCP bridge.

No prompts, gateway, credentials, or remote provider. The caller owns intent
and the allowed actions for this turn. Never expose raw tool output to logs.
"""

import copy
import hashlib
import json
import math
import os
import re
import select
import subprocess
import threading
import time

import francis_launcher as launcher
from francis_resident import _stop
from francis_visit_client import _verify, _trusted, _shutdown
from orb_bubble_motion import read_live_status
from orb_francis_chat import ORB_TOOLS, OPTIONAL_ORB_TOOLS

_PREFIX = "mcp__orb_desktop__"
_VERSION = "2025-03-26"
_DENIED = {"orb_start_takeover", "orb_end_takeover", "orb_post_message", "orb_ask_owner"}
_FLIGHTS = {"orb_visit_app", "orb_approach_app"}
_ERROR = "Desktop tool unavailable, stopped or unverified. No automatic retry."


class Refused(RuntimeError):
    pass


def _require(ok):
    if not ok:
        raise Refused(_ERROR)


def _unique(pairs):
    row = dict(pairs)
    _require(len(pairs) == len(row))
    return row


def _reject(_):
    raise Refused(_ERROR)


def _encode(data):
    return json.dumps(data, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("ascii")


def _arguments(rule, value):
    # The installed server checks its own arguments and permissions again.
    kind = rule["type"]
    if kind == "object":
        props = rule["properties"]
        _require(type(value) is dict and set(rule.get("required", ())) <= value.keys() <= props.keys())
        for k, v in value.items():
            _arguments(props[k], v)
    elif kind == "array":
        _require(type(value) is list and rule.get("minItems", 0) <= len(value) <= rule.get("maxItems", 256))
        for v in value:
            _arguments(rule["items"], v)
    elif kind == "string":
        _require(
            type(value) is str
            and rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", 4096)
            and all(c.isprintable() for c in value)
            and ("enum" not in rule or value in rule["enum"])
        )
        if "pattern" in rule:
            _require(rule["pattern"] == "^#[0-9A-Fa-f]{6}$" and re.fullmatch(rule["pattern"], value))
    else:
        _require(
            (
                (kind == "integer" and type(value) is int)
                or (kind == "number" and type(value) in (float, int) and math.isfinite(value))
            )
            and rule.get("minimum", -math.inf) <= value <= rule.get("maximum", math.inf)
        )


def _identity():
    status = read_live_status(launcher.ORB.parent / "runtime/overlay-galaxy-status.json")
    _require(status and status.get("galaxy_open") is False and _stop() is False)
    pid = status.get("pid")
    _require(type(pid) is int and pid > 0)
    return pid


def _spawn(env):
    base = launcher.BRIDGE
    source = base / "candidate"
    path = base / "run-orb-mcp-history-v3"
    for entry in (
        path,
        base / "run-orb-mcp-visits-v2",
        base / "run-orb-mcp-flow-v1",
        base / "run-orb-mcp-chrome-dock",
        source / "orb_agent_mcp.py",
    ):
        _require(entry.resolve(strict=True) == entry)
        _trusted(entry)
    return subprocess.Popen(
        [str(path)],
        cwd=source,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        close_fds=True,
        start_new_session=True,
    )


class Bridge:
    def __init__(self, cancel=None):
        self.cancel = cancel if cancel is not None else threading.Event()
        self.closed = threading.Event()
        self._lock = threading.Lock()
        self._proc = self._owner = self._pending = None
        self._seen = set()
        self._seq = 0
        self.specs = {}

    def _cancelled(self):
        return self.closed.is_set() or self.cancel.is_set() or time.monotonic() >= self._end

    def _check(self):
        _require(not self._cancelled() and _identity() == self._pid)

    def _monitor(self):
        # While local inference processes the previous result, a pending visit
        # must still stop on cancellation, a closed desktop or an expired turn.
        while not self.closed.wait(0.1):
            try:
                self._check()
            except Exception:
                self.close()
                return

    def close(self):
        with self._lock:
            self.closed.set()
            proc, self._proc = self._proc, None
            if proc is not None:
                # EOF cancels a pending flight. A concurrent context exit must
                # also wait until this same worker has actually been reaped.
                try:
                    proc.stdin.close()
                    proc.wait(timeout=0.75)
                    proc.stdout.close()
                except subprocess.TimeoutExpired:
                    _shutdown(proc)

    def __exit__(self, *_):
        self.close()

    def __enter__(self):
        _require(self._owner is None and not self.closed.is_set())
        self._owner = threading.current_thread()
        self._end = time.monotonic() + 150.0
        try:
            _require(not self._cancelled())
            self._pid = _identity()
            self._verified = _verify(self._pid, None, self._cancelled)
            with self._lock:
                self._check()
                self._proc = _spawn(self._verified[2])
                for f in (self._proc.stdin, self._proc.stdout):
                    os.set_blocking(f.fileno(), False)
            threading.Thread(target=self._monitor, name="bolt-desktop-stop", daemon=True).start()
            hello = self._request("initialize", dict(protocolVersion=_VERSION), time.monotonic() + 8.0)
            _require(
                hello["protocolVersion"] == _VERSION
                and hello["serverInfo"]["name"] == "orb-staged-exploration"
                and hello["capabilities"]["tools"]["listChanged"] is False
            )
            listing = self._request("tools/list", {}, time.monotonic() + 5.0)
            _require(listing.keys() == {"tools"} and type(listing["tools"]) is list)
            specs = {}
            for spec in listing["tools"]:
                name = spec["name"]
                schema = spec["inputSchema"]
                _require(
                    type(name) is str
                    and name not in specs
                    and type(spec["description"]) is str
                    and schema["type"] == "object"
                    and schema["additionalProperties"] is False
                    and type(schema["properties"]) is dict
                    and type(schema["required"]) is list
                    and set(schema["required"]) <= schema["properties"].keys()
                )
                specs[name] = spec
            names = {_PREFIX + k for k in specs}
            _require(ORB_TOOLS <= names <= ORB_TOOLS | OPTIONAL_ORB_TOOLS)
            self._catalog = specs
            self.specs = copy.deepcopy(specs)
            return self
        except Exception:
            self.close()
            raise Refused(_ERROR) from None

    def _request(self, method, params, end):
        self._seq += 1
        req = _encode(dict(jsonrpc="2.0", id=self._seq, method=method, params=params)) + b"\n"
        _require(len(req) <= 65536)
        raw = bytearray()
        while True:
            self._check()
            _require(time.monotonic() < end)
            with self._lock:
                _require(not self.closed.is_set())
                reader, writer = self._proc.stdout, self._proc.stdin
                ready, writable, _ = select.select([reader], [writer] if req else [], [], 0.05)
                if ready:
                    _require(not req)
                    part = os.read(reader.fileno(), 65536)
                    _require(part and len(raw) + len(part) <= 1_000_001)
                    raw.extend(part)
                    if b"\n" in part:
                        _require(part.endswith(b"\n") and part.count(b"\n") == 1)
                        break
                elif writable:
                    n = os.write(writer.fileno(), req)
                    _require(n > 0)
                    req = req[n:]
        result = json.loads(raw, object_pairs_hook=_unique, parse_constant=_reject)
        _require(
            time.monotonic() < end
            and type(result) is dict
            and result["jsonrpc"] == "2.0"
            and type(result["id"]) is int
            and result["id"] == self._seq
            and "error" not in result
            and type(result["result"]) is dict
        )
        self._check()
        return result["result"]

    def call(self, name, arguments, timeout=75.0):
        _require(self._owner is threading.current_thread() and not self.closed.is_set())
        try:
            _require(
                type(timeout) in (float, int)
                and 0 < timeout <= 150
                and type(name) is str
                and name not in _DENIED
                and name in self._catalog
                and len(self._seen) < 24
            )
            end = min(self._end, time.monotonic() + timeout)
            args = copy.deepcopy(arguments)
            _arguments(self._catalog[name]["inputSchema"], args)
            fingerprint = hashlib.sha256(_encode([name, {k: v for k, v in args.items() if k != "objective"}])).digest()
            _require(fingerprint not in self._seen)
            self._seen.add(fingerprint)
            if self._pending is not None:
                _require(name == "orb_arrival" and args == {"target": self._pending})
            else:
                _require(name != "orb_arrival")
            self._check()
            _verify(self._pid, self._verified, lambda: self._cancelled() or time.monotonic() >= end)
            result = self._request("tools/call", dict(name=name, arguments=args), end)
            _require(result.get("isError") is False)
            value = result["structuredContent"]
            _require(type(value) in (dict, list))
            if name in _FLIGHTS or name == "orb_arrival":
                arrived = name == "orb_arrival"
                _require(
                    value["status"] == ("observed" if arrived else "approaching")
                    and value["execution_authorized"] is False
                    and value["target_effect_performed"] is False
                    and value["arrival_confirmed"] is arrived
                    and type(value["target"]) is str
                    and (
                        re.fullmatch("visit-[0-9a-f]{24}", value["target"])
                        if name == "orb_visit_app"
                        else value["target"] == args["target"]
                    )
                )
                self._pending = None if arrived else value["target"]
            return value
        except Exception:
            self.close()
            raise Refused(_ERROR) from None
