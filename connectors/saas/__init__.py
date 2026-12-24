"""Shared contracts required by the existing SaaS connectors.

No credentials are loaded, no network calls performed, and no access granted here.
"""
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable
import math
import re
from .._redaction import redact_mapping, redact_uri as redact_url, redact_value

@dataclass(frozen=True, slots=True)
class SaasErrorContext:
    provider_id: str = ""
    operation: str = ""
    request_id: str | None = field(default=None, repr=False)
    http_status: int | None = None
    endpoint: str | None = field(default=None, repr=False)
    details: Mapping[str, Any] = field(default_factory=dict, repr=False)

class SaasError(Exception):
    retryable = False

    def __init__(self, message: str, *, context=None, code="", details=None, cause=None, retry_after_s=None):
        super().__init__(message)
        self.context = context
        self.code = code
        self.details = redact_mapping(details)
        self.retry_after_s = retry_after_s
        # Don't chain exception messages that might contain credentials or URL details.
        self.__cause__ = None

class SaasAuthError(SaasError): pass
class SaasPermissionError(SaasError): pass
class SaasNotFoundError(SaasError): pass
class SaasConflictError(SaasError): pass
class SaasValidationError(SaasError): pass
class SaasUnsupportedError(SaasError): pass
class SaasRateLimitError(SaasError): retryable = True
class SaasUnavailableError(SaasError): retryable = True
class SaasNetworkError(SaasError): retryable = True

@dataclass(frozen=True, slots=True)
class SaasBackoffPolicy:
    max_attempts: int = 1
    base_s: float = 0.1
    max_s: float = 2.0

    def __post_init__(self):
        if type(self.max_attempts) is not int or not 0 <= self.max_attempts <= 5:
            raise ValueError("invalid retry limit")
        if not (math.isfinite(self.base_s) and math.isfinite(self.max_s) and 0 < self.base_s <= self.max_s <= 30):
            raise ValueError("invalid backoff bounds")

def compute_backoff_s(policy: SaasBackoffPolicy, *, attempt: int) -> float:
    return min(policy.max_s, policy.base_s * 2 ** min(10, max(0, attempt - 1)))

def normalize_provider_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value):
        raise SaasValidationError("invalid provider id")
    return value

@dataclass(frozen=True, slots=True)
class SaasIdentity:
    principal: str = field(default="", repr=False)
    credentials: Mapping[str, Any] = field(default_factory=dict, repr=False)
    meta: Mapping[str, Any] = field(default_factory=dict, repr=False)

@dataclass(frozen=True, slots=True)
class SaasConnectorInfo:
    provider_id: str
    name: str
    version: str | None = None
    description: str = ""
    capabilities: tuple[str, ...] = ()
    meta: Mapping[str, Any] = field(default_factory=dict, repr=False)

@dataclass(frozen=True, slots=True)
class SaasHealth:
    ok: bool
    degraded: bool = False
    message: str = ""
    details: Mapping[str, Any] = field(default_factory=dict, repr=False)

@runtime_checkable
class SaasConnector(Protocol):
    def info(self) -> SaasConnectorInfo: ...
    def health_check(self, *, identity: SaasIdentity | None = None, timeout_s: float | None = None) -> SaasHealth: ...
