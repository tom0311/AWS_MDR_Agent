"""Tool Lambdas pick the approval verifier from settings (task 20.7); fail closed without a table."""

from __future__ import annotations

from tools.approvals import DenyAllApprovalVerifier, DynamoDbApprovalVerifier, verifier_from_settings
from tools.settings import ToolSettings


def test_no_table_denies_everything():
    assert isinstance(verifier_from_settings(ToolSettings.from_env({})), DenyAllApprovalVerifier)


def test_table_selects_dynamodb_verifier():
    settings = ToolSettings.from_env({"APPROVALS_TABLE_NAME": "MDR-AgentApprovals"})
    assert settings.approvals_table == "MDR-AgentApprovals"
    assert isinstance(verifier_from_settings(settings), DynamoDbApprovalVerifier)
