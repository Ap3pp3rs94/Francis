"""A single Reply admission's read-only app visit, reduced to a safe UI label.

The caller matches session and admission before feeding tool lifecycle events.
Never infer a visit from assistant text, a tool name alone or a preview.
"""

import json
import re


_VISIT = "mcp__orb_desktop__orb_visit_app"
_ARRIVAL = "mcp__orb_desktop__orb_arrival"
_PAIR = frozenset((_VISIT, _ARRIVAL))
_DISCOVERY = frozenset(("tool_search", "tool_describe"))
_TICKET = re.compile("visit-[0-9a-f]{24}")
_UNCHECKED = "Visit unconfirmed · Check Presence"
_ROLES = frozenset(("push button", "tool bar", "menu bar", "page tab", "list", "tree", "scroll bar", "slider", "table"))
_COMMON = {"status", "target", "arrival_confirmed", "execution_authorized", "target_effect_performed"}
_STEPS = (("tool.start", _VISIT), ("tool.complete", _VISIT), ("tool.start", _ARRIVAL), ("tool.complete", _ARRIVAL))


def _label(total, partial):
    unit = "control" if total == 1 else "controls"
    return f"Visit checked · {total} {unit}" + (" · partial view" if partial else "")


def safe_label(text):
    """Validate again at the UI boundary. Never interpolate incoming prose."""
    if type(text) is not str or len(text) > 64:
        return None
    if text == _UNCHECKED:
        return _UNCHECKED
    match = re.fullmatch(r"Visit checked · ([0-9]{1,3}) controls?( · partial view)?", text)
    if match:
        total = int(match[1])
        canonical = _label(total, bool(match[2]))
        if total <= 512 and text == canonical:
            return canonical
    return None


def checked_note(result):
    """Corroborate a named visit badge with the same turn's completion list.

    A legacy approach also uses orb_arrival. Only a named visit or explicit
    visit status calls for a badge. Never promote a list of tools alone.
    """
    if type(result) is not dict:
        return None
    tools = result.get("orb_tools_completed")
    raw = result.get("orb_visit_status")
    if raw is None and not (type(tools) is list and _VISIT in tools):
        return None
    label = safe_label(raw)
    if (
        not label
        or label == _UNCHECKED
        or result.get("status") != "complete"
        or type(tools) is not list
        or not 2 <= len(tools) <= 4
        or not all(type(name) is str for name in tools)
    ):
        return _UNCHECKED
    names = set(tools)
    if len(names) != len(tools) or names - _DISCOVERY != _PAIR:
        return _UNCHECKED
    return label


def _require(ok):
    if not ok:
        raise ValueError("Unverified visit")


def _unique(pairs):
    data = dict(pairs)
    _require(len(data) == len(pairs))
    return data


def _decode(text):
    _require(type(text) is str and 0 < len(text) <= 8192)
    return json.loads(text, object_pairs_hook=_unique)


def _summary(data):
    # NamedFlight takes at most 512 elements per read. A preview and the
    # later observation may differ. Only the latter supplies the UI count.
    _require(type(data) is dict and data.keys() == {"roles", "partial"})
    roles = data["roles"]
    _require(type(data["partial"]) is bool and type(roles) is dict and roles.keys() <= _ROLES)
    _require(all(type(n) is int and 0 < n <= 512 for n in roles.values()))
    total = sum(roles.values())
    _require(total <= 512)
    return total, data["partial"]


def _result(payload, arrival):
    # Hermes collapses our matching MCP text + structuredContent into one
    # JSON string under "result". Reject snippets, stubs and other envelopes.
    _require(payload.get("is_error") is False)
    envelope = _decode(payload.get("result"))
    _require(type(envelope) is dict and envelope.keys() == {"result"})
    data = _decode(envelope["result"])
    extra = {"observation", "read_only", "sampled_in_motion"} if arrival else {"preview"}
    _require(type(data) is dict and data.keys() == _COMMON | extra)
    _require(
        data["execution_authorized"] is False
        and data["target_effect_performed"] is False
        and data["arrival_confirmed"] is arrival
    )
    _require(type(data["target"]) is str and _TICKET.fullmatch(data["target"]))
    if arrival:
        _require(data["status"] == "observed" and data["read_only"] is True and type(data["sampled_in_motion"]) is bool)
        return data["target"], _label(*_summary(data["observation"]))
    _require(data["status"] == "approaching")
    _summary(data["preview"])
    return data["target"], None


def _entries(payload):
    """Hermes usually unwraps deferred calls before invoking its callbacks."""
    name, args = payload.get("name"), payload.get("args")
    if name != "tool_call":
        return [{"name": name, "arguments": args}]
    _require(type(args) is dict)
    calls = args.get("calls", args)
    if type(calls) is str:
        calls = _decode(calls)
    if type(calls) is dict:
        calls = [calls]
    _require(type(calls) is list)
    return calls


def _named(entry):
    if type(entry) is not dict:
        return False
    if entry.get("name") == _VISIT:
        return True
    args = entry.get("arguments")
    target = args.get("target") if type(args) is dict else None
    return entry.get("name") == _ARRIVAL and type(target) is str and _TICKET.fullmatch(target)


class Tracker:
    """Require one ordered visit/arrival pair with distinct, matched call IDs."""

    def __init__(self):
        self._seen = self._invalid = False
        self._step = 0
        self._pending = self._visit_id = self._ticket = self._label = None

    def invalidate(self):
        self._invalid = True
        self._pending = self._visit_id = self._ticket = self._label = None

    def feed(self, kind, payload):
        if kind not in ("tool.start", "tool.complete"):
            return
        try:
            _require(type(payload) is dict)
            calls = _entries(payload)
            if any(_named(entry) for entry in calls) or payload.get("tool_name") == _VISIT:
                self._seen = True
            if self._invalid:
                return
            _require(len(calls) == 1 and type(calls[0]) is dict)
            entry = calls[0]
            name = entry.get("name")
            _require(entry.keys() == {"name", "arguments"})
            if payload["name"] == "tool_call":
                _require(payload["args"].keys() in ({"calls"}, {"name", "arguments"}))
            # Only discovery may surround the pair. An extra operation,
            # even before the first visit or after arrival, makes this a
            # mixed turn. Keep ordinary turns silent unless a visit appears.
            if self._step in (0, 4) and name in _DISCOVERY:
                _require(payload.get("tool_name", payload["name"]) == payload["name"])
                return
            _require(self._step < 4 and (kind, name) == _STEPS[self._step])
            self._advance(kind, payload, entry["arguments"])
        except (KeyError, TypeError, ValueError, RecursionError):
            self.invalidate()

    def _advance(self, kind, payload, args):
        ident = payload.get("tool_call_id")
        _require(type(ident) is str and 0 < len(ident) <= 512 and ident.isprintable() and ident.strip())
        _require(
            payload.get("tool_id", ident) == ident and payload.get("tool_name", payload["name"]) == payload["name"]
        )
        arrival = self._step >= 2
        _require(type(args) is dict)
        if arrival:
            _require(ident != self._visit_id and args == {"target": self._ticket})
            value = self._ticket
        else:
            value = args.get("app")
            _require(
                args.keys() == {"app"}
                and type(value) is str
                and 0 < len(value) <= 60
                and value.isprintable()
                and value.strip()
            )
        signature = (ident, payload["name"], value)
        if kind == "tool.start":
            _require("result" not in payload and payload.get("is_error", False) is False)
            self._pending = signature
        else:
            _require(signature == self._pending)
            ticket, label = _result(payload, arrival)
            self._pending = None
            if arrival:
                _require(ticket == self._ticket)
                self._ticket = self._visit_id = None
                self._label = label
            else:
                self._visit_id, self._ticket = ident, ticket
        self._step += 1

    def finish(self):
        if self._step != 4:
            self.invalidate()
        if self._seen:
            return self._label or _UNCHECKED
        return None
