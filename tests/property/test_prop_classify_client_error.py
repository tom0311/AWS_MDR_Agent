"""Property 25: 目标账户访问失败的错误分类 (task 2.6).

Validates: Requirements 5.8
"""

from __future__ import annotations

from botocore.exceptions import ClientError
from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.errors import TARGET_ACCESS_DENIED_CODES, CallOrigin, ErrorCode, classify_client_error

error_codes = st.one_of(st.sampled_from(sorted(TARGET_ACCESS_DENIED_CODES)), st.text(max_size=30))

origins = st.one_of(
    st.just(CallOrigin("sts:AssumeRole", target_account=False)),
    st.builds(CallOrigin, st.sampled_from(["guardduty:ListDetectors", "cloudformation:CreateStack", "s3:ListObjectsV2"]),
              st.just(True)),
    st.builds(CallOrigin, st.sampled_from(["dynamodb:GetItem", "stepfunctions:StartExecution", "s3:GetObject"]),
              st.just(False)),
)


@settings(max_examples=300)
@given(error_codes, origins)
def test_classification_rule(code: str, origin: CallOrigin) -> None:
    err = ClientError({"Error": {"Code": code, "Message": "m"}}, "Op")
    expected = (
        ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED
        if origin.operation == "sts:AssumeRole" or (origin.target_account and code in TARGET_ACCESS_DENIED_CODES)
        else ErrorCode.AWS_CALL_FAILED
    )
    assert classify_client_error(err, origin=origin) == expected
