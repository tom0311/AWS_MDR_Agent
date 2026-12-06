"""SNS subscription and test notification (from ``dev_server.sns_subscribe/sns_test``; Requirement 2.1).

Only the MDR topic ``mdr-security-alerts`` (exact name) is used. A missing topic is
404 NOT_FOUND, as in the legacy server.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from ..errors import NotFoundError
from .checks import SNS_TOPIC, find_topic_arn
from .common import op_deployment_id, target_region

TEST_MESSAGE = {
    "source": "mdr-deploy-wizard",
    "type": "TEST_NOTIFICATION",
    "severity": "HIGH",
    "title": "[测试] MDR 安全告警通知验证",
    "description": "这是一条测试消息，用于验证告警通知链路是否正常工作。如果您收到此消息，说明 SNS 邮件通知已配置成功。",
}


def _topic(sns) -> str:
    arn = find_topic_arn(sns, SNS_TOPIC)
    if not arn:
        raise NotFoundError(f"SNS Topic '{SNS_TOPIC}' 不存在，请先部署 Phase 3。")
    return arn


def subscribe_email(op, rt) -> dict:
    email = op.body["email"]
    sns = rt.aws.client("sns", region=target_region(rt, op_deployment_id(op)), target_account=True)
    topic_arn = _topic(sns)
    resp = sns.subscribe(TopicArn=topic_arn, Protocol="email", Endpoint=email, ReturnSubscriptionArn=True)
    return {
        "success": True,
        "message": f"订阅确认邮件已发送到 {email}，请查收并点击确认链接",
        "subscriptionArn": resp.get("SubscriptionArn", "pending confirmation"),
        "topicArn": topic_arn,
    }


def send_test_notification(op, rt) -> dict:
    sns = rt.aws.client("sns", region=target_region(rt, op_deployment_id(op)), target_account=True)
    topic_arn = _topic(sns)
    subs = sns.list_subscriptions_by_topic(TopicArn=topic_arn).get("Subscriptions", [])
    confirmed = [s for s in subs if s.get("SubscriptionArn", "").startswith("arn:")]
    email_subs = [s for s in confirmed if s.get("Protocol") == "email"]
    message = {**TEST_MESSAGE, "timestamp": datetime.now(timezone.utc).isoformat()}
    resp = sns.publish(TopicArn=topic_arn, Subject="[MDR 测试] 安全告警通知验证",
                       Message=json.dumps(message, ensure_ascii=False, indent=2))
    return {
        "success": True,
        "message": "测试消息已发布到 SNS Topic",
        "messageId": resp.get("MessageId", ""),
        "confirmedSubscriptions": len(confirmed),
        "emailSubscriptions": len(email_subs),
        "note": "只有已确认的订阅者才会收到消息" if email_subs else "当前无已确认的邮件订阅，消息不会送达邮箱",
    }
