"""Request context: the Correlation_Context fields carried through one request."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class RequestContext:
    requestId: str = field(default_factory=lambda: str(uuid.uuid4()))
    sessionId: str = ""
    actorId: str = ""
    deploymentId: str = ""
    approvalId: str = ""
    executionArn: str = ""
    region: str = ""

    def with_(self, **changes: str) -> "RequestContext":
        return replace(self, **changes)
