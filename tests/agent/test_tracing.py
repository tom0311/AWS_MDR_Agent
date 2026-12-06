from agent.telemetry.tracing import record, span_attributes
from mdr_core.context import RequestContext


class Span:
    def __init__(self):
        self.attrs = {}

    def set_attribute(self, k, v):
        self.attrs[k] = v


def test_attributes_and_drop():
    ctx = RequestContext(requestId="r", sessionId="s", actorId="a", deploymentId="d",
                         approvalId="ap", executionArn="arn:aws:states:::x")
    attrs = span_attributes(ctx, {"Authorization": "Bearer x.y.z", "jwtRaw": "x", "id_token": "t",
                                  "tool": "check_prerequisites", "note": "AKIAIOSFODNN7EXAMPLE"})
    for k in ("requestId", "sessionId", "actorId", "deploymentId", "approvalId", "executionArn"):
        assert f"mdr.{k}" in attrs
    assert attrs["mdr.requestId"] == "r" and attrs["tool"] == "check_prerequisites"
    assert not any(k.lower() in ("authorization", "jwtraw", "id_token") for k in attrs)
    assert "AKIAIOSFODNN7EXAMPLE" not in str(attrs)
    span = Span()
    record(span, attrs)
    assert span.attrs == attrs
