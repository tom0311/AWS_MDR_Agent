"""Tool semantic validation (task 13.2; Requirements 8.3, 9.9)."""

from __future__ import annotations

import pytest

from mdr_core.errors import ConfigError, UnauthorizedError, ValidationError
from tools.catalog import CATALOG
from tools.settings import ToolSettings
from tools.validation import validate

S = ToolSettings(account_id="123456789012", allowed_regions=("us-east-1", "eu-west-1"))
DEP = "deploy-123456789012-us-east-1"
KEY = "3f2b6c1e-9a4d-4c2b-8f1e-0a1b2c3d4e5f"
CHG = {"deploymentId": DEP, "idempotencyKey": KEY, "approvalId": "appr-12345678"}


def test_valid_read_and_change() -> None:
    validate(CATALOG["check_prerequisites"], {"deploymentId": DEP}, S)
    validate(CATALOG["deploy_phase"], {**CHG, "phase": "p2", "params": {"fsbp": "true"}}, S)
    validate(CATALOG["initialize_target_account"], {**CHG, "accountId": "123456789012", "region": "us-east-1"}, S)
    validate(CATALOG["subscribe_notification_email"], {**CHG, "email": "o'brien+sec@example.com"}, S)


@pytest.mark.parametrize("args,exc", [
    ({"deploymentId": "deploy-999999999999-us-east-1"}, UnauthorizedError),
    ({"deploymentId": "deploy-123456789012-ap-southeast-1"}, UnauthorizedError),
    ({"deploymentId": "deploy-123456789012-cn-north-1"}, ValidationError),
    ({"deploymentId": DEP, "extra": 1}, ValidationError),
    ({}, ValidationError),
    ("not an object", ValidationError),
])
def test_read_rejections(args, exc) -> None:
    with pytest.raises(exc):
        validate(CATALOG["check_prerequisites"], args, S)


@pytest.mark.parametrize("tool,extra", [
    ("initialize_target_account", {"accountId": "999999999999", "region": "us-east-1"}),
    ("initialize_target_account", {"accountId": "123456789012", "region": "eu-west-1"}),
    ("deploy_phase", {"phase": "p5"}),
    ("deploy_phase", {"phase": "p1", "params": {"TemplateURL": "https://evil.example.com/t.yaml"}}),
    ("delete_failed_stack", {"stackName": "customer-prod", "confirmApprovalId": "appr-87654321"}),
    ("deploy_optional_control", {"item": "disable_guardduty"}),
])
def test_change_rejections(tool, extra) -> None:
    with pytest.raises(ValidationError):
        validate(CATALOG[tool], {**CHG, **extra}, S)


def test_missing_approval_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        validate(CATALOG["deploy_phase"], {"deploymentId": DEP, "phase": "p1"}, S)
    with pytest.raises(ValidationError):
        validate(CATALOG["cleanup_mdr_resources"], CHG, S)  # no confirmApprovalId


def test_no_account_or_regions_configured_refuses_everything() -> None:
    with pytest.raises(UnauthorizedError):
        validate(CATALOG["check_prerequisites"], {"deploymentId": DEP}, ToolSettings())
    with pytest.raises(UnauthorizedError):
        validate(CATALOG["check_prerequisites"], {"deploymentId": DEP}, ToolSettings(account_id="123456789012"))


def test_settings_reject_china_and_bad_mode() -> None:
    with pytest.raises(ConfigError):
        ToolSettings.from_env({"ALLOWED_REGIONS": "us-east-1,cn-north-1"})
    with pytest.raises(ConfigError):
        ToolSettings.from_env({"CREDENTIAL_MODE": "root"})
    s = ToolSettings.from_env({"MDR_TOOL_ACCOUNT_ID": "123456789012", "ALLOWED_REGIONS": "us-east-1, eu-west-1"})
    assert s.allowed_regions == ("us-east-1", "eu-west-1") and s.credential_mode == "default"
