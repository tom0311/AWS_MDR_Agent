"""Property 26: 日志与工具返回值无条件不含凭证 (task 2.11).

Validates: Requirements 13.4
"""

from __future__ import annotations

import io
import json
import logging
import os

from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core import logging as mdr_logging
from mdr_core.redaction import finalize_tool_result

from .strategies import credential_values, safe_keys, safe_text

logger_names = st.text(alphabet="abcdefghij.", min_size=1, max_size=12).filter(
    lambda n: not n.startswith(".") and not n.endswith(".") and ".." not in n)
levels = st.sampled_from([logging.INFO, logging.WARNING, logging.ERROR, logging.CRITICAL])
env_vars = st.dictionaries(st.sampled_from(["LOCAL_MODE", "MDR_DISABLE_REDACTION", "LOG_LEVEL", "DEBUG",
                                            "AWS_LAMBDA_FUNCTION_NAME"]),
                           st.sampled_from(["true", "false", "0", "1", "off", ""]), max_size=4)


@settings(max_examples=150, deadline=None)
@given(logger_names, levels, safe_text, credential_values, st.sampled_from(["msg", "arg", "extra", "extra_key"]),
       env_vars)
def test_logs_never_contain_credentials(name, level, text, secret, where, env) -> None:
    saved_env = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s %(field)s"))
    root.handlers = [handler]
    try:
        mdr_logging.configure()
        log = logging.getLogger(name)
        if where == "msg":
            log.log(level, f"{text} {secret}", extra={"field": "-"})
        elif where == "arg":
            log.log(level, "%s %s", text, secret, extra={"field": "-"})
        elif where == "extra":
            log.log(level, text, extra={"field": f"{text} {secret}"})
        else:
            log.log(level, text, extra={"field": {"SessionToken": secret}})
        assert secret not in stream.getvalue()
    finally:
        root.handlers, root.level = saved_handlers, saved_level
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@settings(max_examples=150)
@given(st.data(), credential_values)
def test_tool_results_never_contain_credentials(data, secret) -> None:
    base = data.draw(st.dictionaries(safe_keys, safe_text, max_size=4))
    key = data.draw(st.sampled_from(["note", "Credentials", "items"]))
    result = {**base, key: secret if key != "items" else [{"v": f"x {secret}"}]}
    assert secret not in json.dumps(finalize_tool_result(result), ensure_ascii=False)
