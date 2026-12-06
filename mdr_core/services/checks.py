"""P1–P3 status checks (from ``dev_server.cloud_check_p1/p2/p3``; Requirements 2.1, 6.3).

Read-only. Response shapes are unchanged. One difference from the legacy code: a
failed sub-check reports ``检查失败（<ErrorCode>）`` instead of the raw exception text.
"""

from __future__ import annotations

from .common import op_deployment_id, error_code, safe_detail, target_region

ADMIN_POLICY = "arn:aws:iam::aws:policy/AdministratorAccess"
SNS_TOPIC = "mdr-security-alerts"
RULES = {
    "highSeverityRule": "mdr-high-severity-findings",
    "mediumSeverityRule": "mdr-medium-severity-findings",
    "guarddutyRule": "mdr-guardduty-high-findings",
}


def _client(rt, service, region):
    return rt.aws.client(service, region=region, target_account=True)


# ─── P1 ─────────────────────────────────────────────────────────────────────

def _root_mfa(iam) -> tuple[bool, str]:
    try:
        enabled = iam.get_account_summary()["SummaryMap"].get("AccountMFAEnabled", 0) == 1
        return enabled, "已启用" if enabled else "未启用"
    except Exception as exc:  # noqa: BLE001
        return False, safe_detail("检查失败", exc)


def _admin_users(iam) -> tuple[list[str], str]:
    admins: list[str] = []
    try:
        for page in iam.get_paginator("list_users").paginate():
            for user in page["Users"]:
                name = user["UserName"]
                attached = iam.list_attached_user_policies(UserName=name)["AttachedPolicies"]
                if any(p["PolicyArn"] == ADMIN_POLICY for p in attached):
                    admins.append(name)
                    continue
                for group in iam.list_groups_for_user(UserName=name)["Groups"]:
                    gp = iam.list_attached_group_policies(GroupName=group["GroupName"])["AttachedPolicies"]
                    if any(p["PolicyArn"] == ADMIN_POLICY for p in gp):
                        admins.append(name)
                        break
        detail = f"找到 {len(admins)} 个管理员用户" if admins else "未找到具有 AdministratorAccess 的 IAM 用户"
        return admins, detail
    except Exception as exc:  # noqa: BLE001
        return admins, safe_detail("检查失败", exc)


def _account_id(rt, region) -> str:
    return _client(rt, "sts", region).get_caller_identity()["Account"]


def check_p1(op, rt) -> dict:
    region = target_region(rt, op_deployment_id(op))
    iam = _client(rt, "iam", region)
    root_mfa, root_detail = _root_mfa(iam)
    admins, iam_detail = _admin_users(iam)

    ct_exists, ct_detail = False, ""
    try:
        trails = _client(rt, "cloudtrail", region).list_trails()["Trails"]
        ct_exists = len(trails) > 0
        ct_detail = f"已配置 {len(trails)} 个 Trail" if ct_exists else "未配置"
    except Exception as exc:  # noqa: BLE001
        ct_detail = safe_detail("检查失败", exc)

    cfg_exists, cfg_detail = False, ""
    try:
        cfg = _client(rt, "config", region)
        if cfg.describe_configuration_recorders()["ConfigurationRecorders"]:
            statuses = cfg.describe_configuration_recorder_status().get("ConfigurationRecordersStatus", [])
            recording = any(s.get("recording", False) for s in statuses)
            cfg_exists = True
            cfg_detail = "已配置，录制中" if recording else "已配置（录制暂停）"
        else:
            cfg_detail = "未配置"
    except Exception as exc:  # noqa: BLE001
        cfg_detail = safe_detail("检查失败", exc)

    fl_exists, fl_detail, coverage = False, "", {}
    try:
        ec2 = _client(rt, "ec2", region)
        vpcs = ec2.describe_vpcs()["Vpcs"]
        details, covered = [], 0
        for vpc in vpcs:
            vpc_id = vpc["VpcId"]
            name = next((t["Value"] for t in vpc.get("Tags", []) if t["Key"] == "Name"), "")
            has = bool(ec2.describe_flow_logs(Filter=[{"Name": "resource-id", "Values": [vpc_id]}])["FlowLogs"])
            covered += has
            details.append({"vpcId": vpc_id, "name": name or vpc_id, "covered": has})
        fl_exists = len(vpcs) > 0 and covered == len(vpcs)
        fl_detail = f"{covered}/{len(vpcs)} 个 VPC 已覆盖" if vpcs else "未发现 VPC"
        coverage = {"total": len(vpcs), "covered": covered, "vpcs": details}
    except Exception as exc:  # noqa: BLE001
        fl_detail = safe_detail("检查失败", exc)

    budgets_exists, budgets_detail = False, ""
    try:
        budgets = rt.aws.client("budgets", region="us-east-1", target_account=True).describe_budgets(
            AccountId=_account_id(rt, region)).get("Budgets", [])
        budgets_exists = len(budgets) > 0
        budgets_detail = f"已配置 {len(budgets)} 个" if budgets_exists else "未配置"
    except Exception as exc:  # noqa: BLE001
        budgets_detail = "未配置" if error_code(exc) == "NotFoundException" else safe_detail("检查失败", exc)

    s3_block, s3_detail = False, ""
    try:
        pab = _client(rt, "s3control", region).get_public_access_block(AccountId=_account_id(rt, region))
        cfg_block = pab.get("PublicAccessBlockConfiguration", {})
        s3_block = all(cfg_block.get(k, False) for k in
                       ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets"))
        s3_detail = "已全部启用" if s3_block else "部分未启用"
    except Exception as exc:  # noqa: BLE001
        s3_detail = "未配置" if error_code(exc) == "NoSuchPublicAccessBlockConfiguration" \
            else safe_detail("检查失败", exc)

    ebs, ebs_detail = False, ""
    try:
        ebs = bool(_client(rt, "ec2", region).get_ebs_encryption_by_default().get("EbsEncryptionByDefault", False))
        ebs_detail = "已启用" if ebs else "未启用"
    except Exception as exc:  # noqa: BLE001
        ebs_detail = safe_detail("检查失败", exc)

    pw_ok, pw_detail = False, ""
    try:
        pp = iam.get_account_password_policy()["PasswordPolicy"]
        min_len, max_age = pp.get("MinimumPasswordLength", 0), pp.get("MaxPasswordAge", 0)
        pw_ok = (min_len >= 14 and pp.get("RequireUppercaseCharacters", False)
                 and pp.get("RequireLowercaseCharacters", False) and pp.get("RequireNumbers", False)
                 and pp.get("RequireSymbols", False) and 0 < max_age <= 90)
        pw_detail = f"长度≥{min_len}, 轮换{max_age}天" if pw_ok else f"长度{min_len}, 轮换{max_age}天 (不达标)"
    except Exception as exc:  # noqa: BLE001
        pw_detail = "未配置（使用默认策略）" if error_code(exc) == "NoSuchEntity" else safe_detail("检查失败", exc)

    support_ok, support_detail = False, ""
    try:
        rt.aws.client("support", region="us-east-1", target_account=True).describe_trusted_advisor_checks(
            language="en")
        support_ok, support_detail = True, "Business 或 Enterprise"
    except Exception as exc:  # noqa: BLE001
        support_detail = "Basic 或 Developer（建议升级到 Business）" if "SubscriptionRequired" in error_code(exc) \
            else safe_detail("检查失败", exc)

    all_ready = root_mfa and bool(admins) and ct_exists and cfg_exists and fl_exists and budgets_exists
    return {
        "rootMfa": {"checked": True, "enabled": root_mfa, "detail": root_detail},
        "iamAdmin": {"checked": True, "found": bool(admins), "users": admins, "detail": iam_detail},
        "cloudtrail": {"exists": ct_exists, "detail": ct_detail},
        "config": {"exists": cfg_exists, "detail": cfg_detail},
        "vpc_flow_logs": {"exists": fl_exists, "detail": fl_detail, "coverage": coverage},
        "budgets": {"exists": budgets_exists, "detail": budgets_detail},
        "s3PublicBlock": {"enabled": s3_block, "detail": s3_detail},
        "ebsEncryption": {"enabled": ebs, "detail": ebs_detail},
        "passwordPolicy": {"ok": pw_ok, "detail": pw_detail},
        "supportPlan": {"ok": support_ok, "detail": support_detail},
        "allReady": all_ready,
    }


# ─── P2 ─────────────────────────────────────────────────────────────────────

def check_p2(op, rt) -> dict:
    region = target_region(rt, op_deployment_id(op))
    gd, sh = _client(rt, "guardduty", region), _client(rt, "securityhub", region)

    gd_enabled, gd_freq, gd_id, gd_detail = False, "", "", ""
    try:
        ids = gd.list_detectors().get("DetectorIds", [])
        if ids:
            gd_id = ids[0]
            det = gd.get_detector(DetectorId=gd_id)
            gd_enabled = det.get("Status") == "ENABLED"
            gd_freq = det.get("FindingPublishingFrequency", "")
            gd_detail = f"已启用, 频率={gd_freq}" if gd_enabled else "Detector 存在但未启用"
        else:
            gd_detail = "未启用"
    except Exception as exc:  # noqa: BLE001
        gd_detail = safe_detail("检测失败", exc)

    sh_enabled, sh_detail = False, ""
    try:
        sh.describe_hub()
        sh_enabled, sh_detail = True, "已启用"
    except Exception as exc:  # noqa: BLE001
        sh_detail = "未启用" if error_code(exc) in ("InvalidAccessException", "ResourceNotFoundException") \
            else safe_detail("检测失败", exc)

    standards = {"FSBP": False, "CIS": False, "PCI_DSS": False}
    if sh_enabled:
        try:
            for sub in sh.get_enabled_standards().get("StandardsSubscriptions", []):
                arn = sub.get("StandardsArn", "")
                if "aws-foundational-security-best-practices" in arn:
                    standards["FSBP"] = True
                elif "cis-aws-foundations-benchmark" in arn:
                    standards["CIS"] = True
                elif "pci-dss" in arn:
                    standards["PCI_DSS"] = True
        except Exception:  # noqa: BLE001 - legacy: ignore
            pass

    aa_enabled, aa_detail = False, ""
    try:
        analyzers = _client(rt, "accessanalyzer", region).list_analyzers(type="ACCOUNT").get("analyzers", [])
        if analyzers:
            aa_enabled, aa_detail = True, f"已启用（{analyzers[0]['name']}）"
        else:
            aa_detail = "未启用"
    except Exception as exc:  # noqa: BLE001
        aa_detail = safe_detail("检测失败", exc)

    return {
        "guardduty": {"enabled": gd_enabled, "frequency": gd_freq, "detectorId": gd_id, "detail": gd_detail},
        "securityhub": {"enabled": sh_enabled, "detail": sh_detail},
        "standards": standards,
        "accessAnalyzer": {"enabled": aa_enabled, "detail": aa_detail},
        "allReady": gd_enabled and gd_freq == "FIFTEEN_MINUTES" and sh_enabled and standards["FSBP"]
        and standards["CIS"],
    }


# ─── P3 ─────────────────────────────────────────────────────────────────────

def find_topic_arn(sns, name: str = SNS_TOPIC) -> str | None:
    """Exact topic-name match (the legacy code matched any ARN containing the name)."""
    for page in sns.get_paginator("list_topics").paginate():
        for topic in page.get("Topics", []):
            if topic["TopicArn"].rsplit(":", 1)[-1] == name:
                return topic["TopicArn"]
    return None


def check_p3(op, rt) -> dict:
    region = target_region(rt, op_deployment_id(op))
    sns, events = _client(rt, "sns", region), _client(rt, "events", region)

    topic_arn, topic_detail = "", ""
    try:
        topic_arn = find_topic_arn(sns) or ""
        topic_detail = f"已创建: {topic_arn}" if topic_arn else "未创建"
    except Exception as exc:  # noqa: BLE001
        topic_detail = safe_detail("检测失败", exc)

    count, confirmed, sub_detail = 0, 0, "Topic 未创建"
    if topic_arn:
        try:
            subs = sns.list_subscriptions_by_topic(TopicArn=topic_arn).get("Subscriptions", [])
            count = len(subs)
            confirmed = sum(1 for s in subs if s.get("SubscriptionArn", "").startswith("arn:"))
            pending = count - confirmed
            sub_detail = f"{confirmed} 已确认" + (f", {pending} 待确认" if pending else "")
        except Exception as exc:  # noqa: BLE001
            sub_detail = safe_detail("检测失败", exc)

    def rule(name: str) -> dict:
        try:
            state = events.describe_rule(Name=name).get("State", "")
            return {"exists": True, "state": state, "detail": state}
        except Exception as exc:  # noqa: BLE001
            if error_code(exc) == "ResourceNotFoundException":
                return {"exists": False, "state": "", "detail": "未创建"}
            return {"exists": False, "state": "", "detail": safe_detail("检测失败", exc)}

    rules = {key: rule(name) for key, name in RULES.items()}
    return {
        "snsTopic": {"exists": bool(topic_arn), "arn": topic_arn, "detail": topic_detail},
        "subscriptions": {"count": count, "confirmed": confirmed, "detail": sub_detail},
        **rules,
        "allReady": bool(topic_arn) and confirmed > 0 and rules["highSeverityRule"]["exists"]
        and rules["mediumSeverityRule"]["exists"],
    }
