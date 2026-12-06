"""Error codes, error classification and the Error_Envelope (Requirements 3.8, 5.4, 5.5, 5.8).

Every entry point turns exceptions into a response only through ``to_error_envelope``.
The envelope never contains raw exception text, tracebacks or credentials; the
original exception is redacted and written to the server log only.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .redaction import redact_text

logger = logging.getLogger("mdr_core.errors")


class ErrorCode(str, Enum):
    VALIDATION_FAILED = "VALIDATION_FAILED"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    UNAUTHORIZED = "UNAUTHORIZED"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    OPERATION_DISABLED = "OPERATION_DISABLED"
    AWS_CALL_FAILED = "AWS_CALL_FAILED"
    TARGET_ACCOUNT_ACCESS_FAILED = "TARGET_ACCOUNT_ACCESS_FAILED"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.VALIDATION_FAILED: 400,
    ErrorCode.UNAUTHENTICATED: 401,
    ErrorCode.UNAUTHORIZED: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.OPERATION_DISABLED: 403,
    ErrorCode.AWS_CALL_FAILED: 502,
    ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED: 403,
    ErrorCode.LIMIT_EXCEEDED: 429,
    ErrorCode.INTERNAL_ERROR: 500,
}

DEFAULT_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.VALIDATION_FAILED: "请求参数校验失败。",
    ErrorCode.UNAUTHENTICATED: "未认证，请重新登录。",
    ErrorCode.UNAUTHORIZED: "没有执行该操作的权限。",
    ErrorCode.NOT_FOUND: "请求的资源不存在。",
    ErrorCode.CONFLICT: "当前状态不允许该操作，请稍后重试。",
    ErrorCode.OPERATION_DISABLED: "该操作在当前环境中已禁用。",
    ErrorCode.AWS_CALL_FAILED: "调用 AWS 服务失败，请查看服务端日志。",
    ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED: "无法访问目标账户，请检查跨账户角色与授权配置。",
    ErrorCode.LIMIT_EXCEEDED: "已达到调用上限，请稍后再试。",
    ErrorCode.INTERNAL_ERROR: "服务内部错误，请查看服务端日志。",
}

DETAIL_KEYS = frozenset({"awsErrorCode", "phase", "field", "stackName", "component", "limit"})
_DETAIL_VALUE = re.compile(r"^[A-Za-z0-9_.:/\-\[\]]{1,128}$")


class MdrError(Exception):
    """Base error carrying a stable code and a user-safe message."""

    code: ErrorCode = ErrorCode.INTERNAL_ERROR

    def __init__(self, message: str | None = None, *, code: ErrorCode | None = None, details: dict | None = None):
        if code is not None:
            self.code = code
        self.message = message or DEFAULT_MESSAGES[self.code]
        self.details = dict(details or {})
        super().__init__(self.message)


class ValidationError(MdrError):
    code = ErrorCode.VALIDATION_FAILED


class UnauthenticatedError(MdrError):
    code = ErrorCode.UNAUTHENTICATED


class UnauthorizedError(MdrError):
    code = ErrorCode.UNAUTHORIZED


class NotFoundError(MdrError):
    code = ErrorCode.NOT_FOUND


class ConflictError(MdrError):
    code = ErrorCode.CONFLICT


class OperationDisabledError(MdrError):
    code = ErrorCode.OPERATION_DISABLED


class AwsCallError(MdrError):
    code = ErrorCode.AWS_CALL_FAILED


class TargetAccountAccessError(MdrError):
    code = ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED


class ConfigError(MdrError):
    """Configuration problem (e.g. Lambda without STATE_BACKEND)."""

    code = ErrorCode.INTERNAL_ERROR


class RepositoryUnavailableError(MdrError):
    """DynamoDB_Repository could not be initialised or accessed (Requirement 3.8).

    Mapped to AWS_CALL_FAILED when caused by an AWS error, INTERNAL_ERROR otherwise.
    """

    code = ErrorCode.INTERNAL_ERROR


# ─── Target account classification (Requirement 5.8) ────────────────────────

TARGET_ACCESS_DENIED_CODES = frozenset(
    {
        "AccessDenied",
        "AccessDeniedException",
        "UnauthorizedOperation",
        "UnrecognizedClientException",
        "InvalidClientTokenId",
        "ExpiredToken",
        "AuthorizationError",
        "AuthFailure",
    }
)

CALL_ORIGIN_ATTR = "mdr_call_origin"


@dataclass(frozen=True)
class CallOrigin:
    """Where an AWS error came from: ``service:Operation`` and whether the client used target-account credentials."""

    operation: str = ""
    target_account: bool = False


def _client_error_code(err: Any) -> str:
    response = getattr(err, "response", None) or {}
    return str((response.get("Error") or {}).get("Code", ""))


def classify_client_error(err: Any, *, origin: CallOrigin) -> ErrorCode:
    code = _client_error_code(err)
    if origin.operation.lower() == "sts:assumerole":
        return ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED
    if origin.target_account and code in TARGET_ACCESS_DENIED_CODES:
        return ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED
    return ErrorCode.AWS_CALL_FAILED


def _is_client_error(exc: BaseException) -> bool:
    try:
        from botocore.exceptions import ClientError
    except ImportError:  # pragma: no cover - botocore always present in runtime
        return False
    return isinstance(exc, ClientError)


def _is_aws_error(exc: BaseException) -> bool:
    try:
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:  # pragma: no cover
        return False
    return isinstance(exc, (ClientError, BotoCoreError))


def _origin_of(exc: BaseException) -> CallOrigin:
    origin = getattr(exc, CALL_ORIGIN_ATTR, None)
    return origin if isinstance(origin, CallOrigin) else CallOrigin()


def _safe_details(details: dict | None) -> dict:
    out = {}
    for key, value in (details or {}).items():
        if key in DETAIL_KEYS and isinstance(value, str) and _DETAIL_VALUE.match(value):
            out[key] = value
    return out


def _find_aws_cause(exc: BaseException) -> BaseException | None:
    seen = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if _is_aws_error(cur):
            return cur
        cur = cur.__cause__ or cur.__context__
    return None


def error_code_for(exc: BaseException) -> tuple[ErrorCode, str, dict]:
    """Return ``(code, safe message, details)`` for any exception."""
    if isinstance(exc, RepositoryUnavailableError):
        cause = _find_aws_cause(exc)
        if cause is not None:
            details = dict(exc.details)
            if _is_client_error(cause):
                details.setdefault("awsErrorCode", _client_error_code(cause))
            return ErrorCode.AWS_CALL_FAILED, DEFAULT_MESSAGES[ErrorCode.AWS_CALL_FAILED], details
        return ErrorCode.INTERNAL_ERROR, exc.message, dict(exc.details)
    if isinstance(exc, MdrError):
        return exc.code, exc.message, dict(exc.details)
    if _is_client_error(exc):
        code = classify_client_error(exc, origin=_origin_of(exc))
        return code, DEFAULT_MESSAGES[code], {"awsErrorCode": _client_error_code(exc)}
    if _is_aws_error(exc):
        return ErrorCode.AWS_CALL_FAILED, DEFAULT_MESSAGES[ErrorCode.AWS_CALL_FAILED], {}
    return ErrorCode.INTERNAL_ERROR, DEFAULT_MESSAGES[ErrorCode.INTERNAL_ERROR], {}


MAX_MESSAGE_LENGTH = 300


def _safe_message(message: str, code: ErrorCode) -> str:
    """User-facing message: first line only, no traceback text, redacted, bounded length."""
    text = (message or "").strip()
    first = text.splitlines()[0].strip() if text else ""
    if not first or "Traceback" in text or 'File "' in text:
        return DEFAULT_MESSAGES[code]
    return redact_text(first)[:MAX_MESSAGE_LENGTH]


def to_error_envelope(exc: BaseException, request_id: str | None = None) -> tuple[int, dict]:
    """Convert ``exc`` to ``(http_status, envelope)``; log the redacted original."""
    request_id = request_id or str(uuid.uuid4())
    code, message, details = error_code_for(exc)
    message = _safe_message(message, code)

    log_level = logging.WARNING if HTTP_STATUS[code] < 500 else logging.ERROR
    logger.log(
        log_level,
        "request %s failed: %s: %s",
        request_id,
        type(exc).__name__,
        redact_text(str(exc)),
        exc_info=(type(exc), exc, exc.__traceback__) if HTTP_STATUS[code] >= 500 else None,
    )

    body: dict[str, Any] = {"code": code.value, "message": message, "requestId": request_id, "error": message}
    safe = _safe_details(details)
    if safe:
        body["details"] = safe
    return HTTP_STATUS[code], body
