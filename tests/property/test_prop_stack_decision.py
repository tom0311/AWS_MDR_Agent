"""Property 6: 堆栈决策与 ASR 固定参数 (tasks 6.5 and 6.11).

Validates: Requirements 2.5
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.orchestration.stack_ops import decide_stack_action

CFN_STATUSES = [
    "CREATE_IN_PROGRESS", "CREATE_FAILED", "CREATE_COMPLETE", "ROLLBACK_IN_PROGRESS", "ROLLBACK_FAILED",
    "ROLLBACK_COMPLETE", "DELETE_IN_PROGRESS", "DELETE_FAILED", "DELETE_COMPLETE", "UPDATE_IN_PROGRESS",
    "UPDATE_COMPLETE_CLEANUP_IN_PROGRESS", "UPDATE_COMPLETE", "UPDATE_FAILED", "UPDATE_ROLLBACK_IN_PROGRESS",
    "UPDATE_ROLLBACK_FAILED", "UPDATE_ROLLBACK_COMPLETE_CLEANUP_IN_PROGRESS", "UPDATE_ROLLBACK_COMPLETE",
    "REVIEW_IN_PROGRESS", "IMPORT_IN_PROGRESS", "IMPORT_COMPLETE", "IMPORT_ROLLBACK_IN_PROGRESS",
    "IMPORT_ROLLBACK_FAILED", "IMPORT_ROLLBACK_COMPLETE",
]


@settings(max_examples=300)
@given(st.one_of(st.none(), st.sampled_from(CFN_STATUSES), st.text(max_size=40)))
def test_decision_table(status) -> None:
    action = decide_stack_action(status)
    if status in ("CREATE_COMPLETE", "UPDATE_COMPLETE"):
        assert action == "skip"
    elif status and status.endswith("_IN_PROGRESS"):
        assert action == "wait"
    elif status in ("ROLLBACK_COMPLETE", "DELETE_COMPLETE"):
        assert action == "recreate"
    else:
        assert action == "create"


# ─── task 6.11: ASR stack name and template URL are constant ───────────────
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

from mdr_core.orchestration.stack_ops import ASR_STACK_NAME, ASR_TEMPLATE_URL  # noqa: E402
from mdr_core.services import deploy  # noqa: E402
from tests.unit.svc_helpers import FakeFactory, call, make_runtime  # noqa: E402

from .repo_strategies import deployment_ids  # noqa: E402

p4_params = st.fixed_dictionaries({}, optional={
    "playbooks": st.sampled_from(["", "s3_block", "s3_block,sg_close", "ct_encrypt,iam_rotate"]),
    "auto_mode": st.sampled_from(["auto", "manual"]),
    "email": st.sampled_from(["", "a@example.com"]),
})


@settings(max_examples=100, deadline=None)
@given(deployment_ids, p4_params, st.sampled_from([None, "ROLLBACK_COMPLETE", "DELETE_COMPLETE", "CREATE_FAILED"]))
def test_asr_create_stack_constant(dep_id, params, status) -> None:
    cfn = MagicMock()
    cfn.describe_stacks.return_value = {"Stacks": [{"StackStatus": status}]} if status else {"Stacks": []}
    logs = MagicMock()
    logs.describe_log_groups.return_value = {"logGroups": []}
    with tempfile.TemporaryDirectory() as d:
        rt = make_runtime(Path(d), aws=FakeFactory(cloudformation=cfn, logs=logs))
        resp = call(rt, {"deploy_phase": deploy.deploy_phase}, "POST", "/deploy/p4",
                    {"deploymentId": dep_id, "params": params})
    assert resp.status == 200, resp.body
    kw = cfn.create_stack.call_args.kwargs
    assert kw["StackName"] == ASR_STACK_NAME
    assert kw["TemplateURL"] == ASR_TEMPLATE_URL
