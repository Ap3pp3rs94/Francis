"""Conservative shared diagnostic redaction for connector contracts."""
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

def redact_value(value: Any) -> str:
    return "" if value is None or value == "" else "[REDACTED]"

def redact_uri(value: Any) -> str:
    try:
        scheme = urlsplit(str(value)).scheme
        if scheme and scheme.isascii() and len(scheme) <= 20:
            return f"{scheme}://[REDACTED]"
    except (ValueError, TypeError):
        pass
    return redact_value(value)

def redact_mapping(value: Mapping[str, Any] | None) -> dict[str, Any]:
    # All caller-provided metadata may contain private data, including keys.
    # Keep cardinality only, never emit raw metadata or sensitive URI segments.
    return {"field_count": len(value)} if isinstance(value, Mapping) and value else {}
