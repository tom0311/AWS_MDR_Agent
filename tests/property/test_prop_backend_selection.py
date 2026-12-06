"""Property 4: 状态后端选择规则 (task 2.8).

Validates: Requirements 3.4, 3.7, 4.3
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.config import select_backend
from mdr_core.errors import ConfigError

values = st.one_of(st.none(), st.sampled_from(["true", "false", "TRUE", "False", "", "local", "dynamodb",
                                               "DynamoDB", "LOCAL", "x"]), st.text(max_size=8))


def _env(local_mode, backend, lambda_name):
    env = {}
    if local_mode is not None:
        env["LOCAL_MODE"] = local_mode
    if backend is not None:
        env["STATE_BACKEND"] = backend
    if lambda_name is not None:
        env["AWS_LAMBDA_FUNCTION_NAME"] = lambda_name
    return env


@settings(max_examples=300)
@given(values, values, st.one_of(st.none(), st.just(""), st.sampled_from(["MDR-ApiHandler", "fn"])))
def test_backend_selection_rule(local_mode, backend, lambda_name) -> None:
    env = _env(local_mode, backend, lambda_name)
    lm_enabled = (local_mode if local_mode is not None else "true").strip().lower() != "false"
    b = (backend or "").strip().lower()

    if b == "local" or lm_enabled:
        assert select_backend(env) == "local"
    elif b == "dynamodb":
        assert select_backend(env) == "dynamodb"
    elif lambda_name:
        with pytest.raises(ConfigError):
            select_backend(env)
    else:
        assert select_backend(env) == "local"


@settings(max_examples=100)
@given(st.sampled_from(["MDR-ApiHandler", "MDR-Orchestrator", "MDR-Compliance"]),
       st.sampled_from(["false", "FALSE", " false "]), st.sampled_from(["dynamodb", "DYNAMODB", " dynamodb"]))
def test_lambda_configuration_always_dynamodb(fn, local_mode, backend) -> None:
    env = {"AWS_LAMBDA_FUNCTION_NAME": fn, "LOCAL_MODE": local_mode, "STATE_BACKEND": backend}
    assert select_backend(env) == "dynamodb"
