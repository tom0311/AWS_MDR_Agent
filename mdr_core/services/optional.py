"""Optional account hardening (from ``dev_server._cloud_deploy_optional_item``; Requirement 2.1).

Items: ``s3_public_block``, ``ebs_encryption``, ``password_policy``, ``access_analyzer``.
Each call is idempotent. Failures raise and become an Error_Envelope (the legacy server
returned the raw exception text as ``message``).
"""

from __future__ import annotations

import logging

from ..errors import ValidationError
from .common import op_deployment_id, target_region
from .deploy import _deploy_error

logger = logging.getLogger("mdr_core.optional")

PUBLIC_ACCESS_BLOCK = {"BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True,
                       "RestrictPublicBuckets": True}
CIS_PASSWORD_POLICY = {
    "MinimumPasswordLength": 14, "RequireUppercaseCharacters": True, "RequireLowercaseCharacters": True,
    "RequireNumbers": True, "RequireSymbols": True, "MaxPasswordAge": 90, "PasswordReusePrevention": 24,
    "AllowUsersToChangePassword": True, "HardExpiry": False,
}
ANALYZER_NAME = "mdr-access-analyzer"


def _s3_public_block(aws, region):
    account_id = aws.client("sts", region=region, target_account=True).get_caller_identity()["Account"]
    aws.client("s3control", region=region, target_account=True).put_public_access_block(
        AccountId=account_id, PublicAccessBlockConfiguration=dict(PUBLIC_ACCESS_BLOCK))
    return "S3 账户级公开访问阻止已启用"


def _ebs_encryption(aws, region):
    aws.client("ec2", region=region, target_account=True).enable_ebs_encryption_by_default()
    return "EBS 默认加密已启用"


def _password_policy(aws, region):
    aws.client("iam", region=region, target_account=True).update_account_password_policy(**CIS_PASSWORD_POLICY)
    return "IAM 密码策略已更新为 CIS 合规标准"


def _access_analyzer(aws, region):
    aa = aws.client("accessanalyzer", region=region, target_account=True)
    analyzers = aa.list_analyzers(type="ACCOUNT").get("analyzers", [])
    if analyzers:
        return f"Access Analyzer 已存在（{analyzers[0]['name']}）"
    aa.create_analyzer(analyzerName=ANALYZER_NAME, type="ACCOUNT", tags={"Project": "MDR-Deploy-Wizard"})
    return "IAM Access Analyzer 已创建"


ITEMS = {
    "s3_public_block": _s3_public_block,
    "ebs_encryption": _ebs_encryption,
    "password_policy": _password_policy,
    "access_analyzer": _access_analyzer,
}


def deploy_optional_item(op, rt) -> dict:
    item = op.body["item"]
    fn = ITEMS.get(item)
    if fn is None:
        raise ValidationError("未知的可选加固项。", details={"field": "body.item"})
    region = target_region(rt, op_deployment_id(op))
    try:
        message = fn(rt.aws, region)
    except Exception as exc:  # noqa: BLE001
        logger.warning("optional item %s failed: %s", item, exc)
        err = _deploy_error(exc, "p1", None)
        err.details.pop("phase", None)  # optional items are not tied to one phase
        err.details["component"] = item
        err.message = f"可选加固项 {item} 启用失败，请查看服务端日志。"
        raise err from exc
    return {"status": "done", "message": message}
