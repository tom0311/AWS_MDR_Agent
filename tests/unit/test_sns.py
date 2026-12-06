"""SNS service (task 7.4; Requirements 2.1, 6.3). moto sns."""

from __future__ import annotations

import boto3

from mdr_core.services import sns

from .svc_helpers import call, make_runtime

H = {"subscribe_email": sns.subscribe_email, "send_test_notification": sns.send_test_notification}


def test_subscribe_and_test(moto_aws, tmp_path) -> None:
    arn = boto3.client("sns").create_topic(Name="mdr-security-alerts")["TopicArn"]
    rt = make_runtime(tmp_path)
    resp = call(rt, H, "POST", "/sns/subscribe", {"email": "secops@example.com", "topicName": "mdr-security-alerts"})
    assert resp.status == 200 and resp.body["topicArn"] == arn and resp.body["success"] is True
    assert "secops@example.com" in resp.body["message"]
    subs = boto3.client("sns").list_subscriptions_by_topic(TopicArn=arn)["Subscriptions"]
    assert [s["Endpoint"] for s in subs] == ["secops@example.com"]

    test = call(rt, H, "POST", "/sns/test", {})
    assert test.status == 200 and test.body["messageId"]
    assert set(test.body) == {"success", "message", "messageId", "confirmedSubscriptions", "emailSubscriptions", "note"}


def test_missing_topic_is_404(moto_aws, tmp_path) -> None:
    boto3.client("sns").create_topic(Name="mdr-security-alerts-v2")
    rt = make_runtime(tmp_path)
    for path, body in (("/sns/subscribe", {"email": "a@example.com"}), ("/sns/test", {})):
        resp = call(rt, H, "POST", path, body)
        assert resp.status == 404 and resp.body["code"] == "NOT_FOUND"


def test_invalid_email_rejected_before_aws(tmp_path) -> None:
    from mdr_core.aws.client_factory import ForbiddenClientFactory

    rt = make_runtime(tmp_path, aws=ForbiddenClientFactory())
    assert call(rt, H, "POST", "/sns/subscribe", {"email": "not-an-email"}).status == 400
    assert call(rt, H, "POST", "/sns/subscribe", {"email": "a@example.com", "topicName": "other"}).status == 400
    assert rt.aws.calls == []
