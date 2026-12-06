"""Hand-written GuardDuty / Security Hub stubs with in-memory account state."""

from __future__ import annotations

from botocore.exceptions import ClientError


def _err(code: str, op: str, msg: str = "x") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": msg}}, op)


class StubGuardDuty:
    def __init__(self, detector: str | None = None, fail: str | None = None) -> None:
        self.detector = detector
        self.frequency = "SIX_HOURS" if detector else None
        self.fail = fail
        self.calls: list[str] = []

    def list_detectors(self):
        self.calls.append("list_detectors")
        if self.fail == "list_detectors":
            raise _err("AccessDeniedException", "ListDetectors")
        return {"DetectorIds": [self.detector] if self.detector else []}

    def create_detector(self, Enable, FindingPublishingFrequency):
        self.calls.append("create_detector")
        self.detector, self.frequency = "det-new", FindingPublishingFrequency
        return {"DetectorId": self.detector}

    def update_detector(self, DetectorId, FindingPublishingFrequency):
        self.calls.append("update_detector")
        assert DetectorId == self.detector
        self.frequency = FindingPublishingFrequency
        return {}

    def state(self):
        return (self.detector, self.frequency)


class StubSecurityHub:
    def __init__(self, enabled: bool = False, standards: set[str] | None = None, fail: str | None = None,
                 describe_error: str = "InvalidAccessException", enable_error: str | None = None) -> None:
        self.enabled = enabled
        self.standards = set(standards or ())
        self.fail = fail
        self.describe_error = describe_error
        self.enable_error = enable_error
        self.calls: list[str] = []
        self.enabled_batches: list[list[str]] = []

    def describe_hub(self):
        self.calls.append("describe_hub")
        if not self.enabled:
            raise _err(self.describe_error, "DescribeHub", "Account is not subscribed to AWS Security Hub")
        return {"HubArn": "arn:aws:securityhub:us-east-1:123456789012:hub/default"}

    def enable_security_hub(self, EnableDefaultStandards):
        self.calls.append("enable_security_hub")
        assert EnableDefaultStandards is False
        if self.enable_error:
            raise _err(self.enable_error, "EnableSecurityHub", "Account is already subscribed to Security Hub")
        self.enabled = True
        return {}

    def get_enabled_standards(self):
        self.calls.append("get_enabled_standards")
        if self.fail == "get_enabled_standards":
            raise _err("ThrottlingException", "GetEnabledStandards")
        return {"StandardsSubscriptions": [{"StandardsArn": a} for a in sorted(self.standards)]}

    def batch_enable_standards(self, StandardsSubscriptionRequests):
        self.calls.append("batch_enable_standards")
        arns = [r["StandardsArn"] for r in StandardsSubscriptionRequests]
        self.enabled_batches.append(arns)
        self.standards |= set(arns)
        return {}

    def state(self):
        return (self.enabled, frozenset(self.standards))
