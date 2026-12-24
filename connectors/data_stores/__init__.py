"""Shared, driver-neutral types required by the existing data-store modules.

These are metadata/query contracts, not connection authorization or drivers.
"""
from dataclasses import dataclass, field
from collections.abc import Mapping
from typing import Any
from .._redaction import redact_mapping, redact_uri, redact_value

@dataclass(frozen=True, slots=True)
class DataStoreErrorContext:
    operation: str = ""
    provider_id: str = ""
    details: Mapping[str, Any] = field(default_factory=dict, repr=False)

class DataStoreValidationError(ValueError):
    def __init__(self, message: str, *, details=None, context=None):
        super().__init__(message)
        self.details = redact_mapping(details)
        self.context = context

@dataclass(frozen=True, slots=True)
class DataStoreIdentity:
    database: str = field(default="", repr=False)
    region: str = field(default="", repr=False)
    principal: str = field(default="", repr=False)
    credentials: Mapping[str, Any] = field(default_factory=dict, repr=False)
    meta: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def redacted_dict(self):
        return {"database": redact_value(self.database), "region": redact_value(self.region),
                "principal": redact_value(self.principal), "meta": redact_mapping(self.meta)}

@dataclass(frozen=True, slots=True)
class DataStoreResourceRef:
    provider_id: str
    service: str
    kind: str
    id: str = field(repr=False)
    identity: DataStoreIdentity | None = field(default=None, repr=False)
    uri: str | None = field(default=None, repr=False)
    meta: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def canonical(self):
        return f"{self.provider_id}:{self.service}:{self.kind}:{self.id}"

    def redacted_dict(self):
        return {"provider_id": self.provider_id, "service": self.service, "kind": self.kind,
                "id": redact_value(self.id), "identity": self.identity.redacted_dict() if self.identity else None,
                "uri": redact_uri(self.uri), "meta": redact_mapping(self.meta)}
