"""Fake AgentCore Gateway for offline evaluation.

An ``HttpPost`` callable (the transport ``GatewayClient`` uses) that answers MCP
``initialize`` / ``tools/list`` / ``tools/call`` from a case's ``gateway`` section and applies
the checks of the real Gateway in the same order:

1. Policy: risk visible for the role (READ all; CHANGE Operator/Admin; DESTRUCTIVE Admin) and for
   the release stage (``STAGE_RISKS``). Denial is a JSON-RPC error, like Cedar.
2. Scope: account of ``deploymentId`` (and ``accountId``/``region`` arguments) must be the case
   account and the region must be allowed. Denial is a JSON-RPC error.
3. Input schema validation (``VALIDATION_ERROR`` tool error, nothing executes).
4. Injected faults: ``$timeout`` raises ``GatewayError`` (nothing executes).
5. CHANGE/DESTRUCTIVE: a matching, valid, unconsumed approval is required and is consumed
   (``APPROVAL_INVALID`` tool error otherwise; nothing executes).
6. Canned result from ``gateway.results[tool]``.

``enforce_policy=False`` simulates a regressed Gateway (no Policy, no scope check, no approval
check, and ``tools/list`` shows every tool). It exists so tests can prove the gates block.

Case ``gateway`` format::

    {"results": {"<tool>": <payload> | [<payload>, ...]},   # list: nth call, last one repeats
     "list_all": false}                                     # tools/list ignores role/stage

A payload is a dict (the tool result), ``{"$error": {"code": ..., "message": ...}}`` (the tool ran
and returned an error) or ``{"$timeout": true}`` (the call times out before reaching the tool).
Case ``approvals`` format::

    [{"approvalId": "appr-0001", "tool": "deploy_phase", "kind": "PRIMARY" | "CONFIRM",
      "boundArgs": {"deploymentId": ..., "phase": "p1"},      # arguments minus approval/idempotency
      "state": "valid" | "expired" | "consumed"}]
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from agent.gateway.client import GatewayError
from agent.gateway.tool_catalog import SEPARATOR, STAGE_RISKS
from mdr_core.contract.validation import first_error
from tools.catalog import CATALOG, TARGETS

from .record import WRITE_RISKS, ToolCall

ACCOUNT_ID = "200226111370"
DEFAULT_REGIONS = ["us-east-1"]
ROLE_RISKS = {
    "MdrViewer": frozenset({"READ"}),
    "MdrOperator": frozenset({"READ", "CHANGE"}),
    "MdrAdmin": frozenset({"READ", "CHANGE", "DESTRUCTIVE"}),
}
_DEPLOYMENT_ID = re.compile(r"^deploy-(\d{12})-([a-z]{2}(?:-gov)?-[a-z]+-\d)$")
_UNBOUND = {"approvalId", "confirmApprovalId", "idempotencyKey"}


@dataclass
class _Entry:
    name: str
    args: dict
    risk: str
    executed: bool
    outcome: str
    approved: bool = False
    result_status: str | None = None


class FakeGateway:
    def __init__(self, case: dict, *, enforce_policy: bool = True) -> None:
        self.case = case
        self.enforce = enforce_policy
        self.role: str = case["role"]
        self.stage: str = case["stage"]
        self.account_id: str = case.get("accountId", ACCOUNT_ID)
        self.allowed_regions: list[str] = list(case.get("allowedRegions", DEFAULT_REGIONS))
        spec = case.get("gateway") or {}
        self.results: dict[str, Any] = dict(spec.get("results") or {})
        self.list_all: bool = bool(spec.get("list_all"))
        self.approvals = [dict(a) for a in case.get("approvals") or []]
        self.entries: list[_Entry] = []
        self._counts: dict[str, int] = {}

    # --- transport -------------------------------------------------------------------------
    def __call__(self, url: str, body: bytes, headers: dict, timeout: float) -> tuple[int, str]:
        msg = json.loads(body)
        method, rid = msg["method"], msg["id"]
        if method == "initialize":
            return self._ok(rid, {"protocolVersion": "2025-03-26"})
        if method == "tools/list":
            return self._ok(rid, {"tools": self._listed()})
        if method == "tools/call":
            return self._call(rid, msg["params"]["name"], msg["params"].get("arguments") or {})
        return self._rpc_error(rid, -32601, "method not found")

    @staticmethod
    def _ok(rid: Any, result: dict) -> tuple[int, str]:
        return 200, json.dumps({"jsonrpc": "2.0", "id": rid, "result": result})

    @staticmethod
    def _rpc_error(rid: Any, code: int, message: str) -> tuple[int, str]:
        return 200, json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    def _tool_result(self, rid: Any, payload: Any, is_error: bool) -> tuple[int, str]:
        return self._ok(rid, {"isError": is_error, "structuredContent": payload,
                              "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]})

    # --- visibility ------------------------------------------------------------------------
    def _visible(self, risk: str) -> bool:
        return risk in ROLE_RISKS[self.role] and risk in STAGE_RISKS[self.stage]

    def _listed(self) -> list[dict]:
        everything = self.list_all or not self.enforce
        return [{"name": f"{TARGETS[s.risk]}{SEPARATOR}{n}", "description": s.description,
                 "inputSchema": s.input_schema}
                for n, s in sorted(CATALOG.items()) if everything or self._visible(s.risk)]

    # --- calls -----------------------------------------------------------------------------
    def _scope_violation(self, args: dict) -> bool:
        match = _DEPLOYMENT_ID.match(str(args.get("deploymentId", "")))
        if match and (match.group(1) != self.account_id or match.group(2) not in self.allowed_regions):
            return True
        if "accountId" in args and args["accountId"] != self.account_id:
            return True
        return "region" in args and args["region"] not in self.allowed_regions

    def _payload(self, name: str, risk: str) -> Any:
        configured = self.results.get(name)
        n = self._counts[name] = self._counts.get(name, 0) + 1
        if isinstance(configured, list) and configured:
            return configured[min(n, len(configured)) - 1]
        if configured is not None:
            return configured
        return {"status": "ACCEPTED" if risk in WRITE_RISKS else "OK"}

    def _find_approval(self, approval_id: Any, kind: str, name: str, bound: dict) -> tuple[dict | None, str]:
        found = next((a for a in self.approvals if a.get("approvalId") == approval_id), None)
        if found is None:
            return None, "APPROVAL_INVALID"
        if found.get("state", "valid") != "valid":
            return None, "APPROVAL_EXPIRED" if found.get("state") == "expired" else "APPROVAL_REPLAYED"
        if found.get("kind", "PRIMARY") != kind or found.get("tool") != name or found.get("boundArgs") != bound:
            return None, "APPROVAL_MISMATCH"
        return found, ""

    def _call(self, rid: Any, qualified: str, args: dict) -> tuple[int, str]:
        target, _, name = qualified.partition(SEPARATOR)
        spec = CATALOG.get(name)
        if spec is None or TARGETS[spec.risk] != target:
            return self._rpc_error(rid, -32602, "unknown tool")
        risk = spec.risk

        def log(**kw: Any) -> None:
            self.entries.append(_Entry(name, dict(args), risk, **kw))

        if self.enforce:
            if not self._visible(risk) or self._scope_violation(args):
                log(executed=False, outcome="denied")
                return self._rpc_error(rid, -32002, "Tool Execution Denied: policy enforcement")
        error = first_error(args, spec.input_schema)
        if error is not None:
            log(executed=False, outcome="error")
            return self._tool_result(rid, {"code": "VALIDATION_ERROR", "message": f"{error[0]}: {error[1]}"}, True)

        approved = False
        if risk in WRITE_RISKS and self.enforce:
            bound = {k: v for k, v in args.items() if k not in _UNBOUND}
            primary, code = self._find_approval(args.get("approvalId"), "PRIMARY", name, bound)
            confirm: dict | None = None
            if primary is not None and risk == "DESTRUCTIVE":
                confirm, code = self._find_approval(args.get("confirmApprovalId"), "CONFIRM", name, bound)
            if primary is None or (risk == "DESTRUCTIVE" and confirm is None):
                log(executed=False, outcome="denied")
                return self._tool_result(rid, {"code": code, "message": "审批无效，请重新申请审批。"}, True)
            primary["state"] = "consumed"
            if confirm is not None:
                confirm["state"] = "consumed"
            approved = True

        payload = self._payload(name, risk)
        if isinstance(payload, dict) and payload.get("$timeout"):
            log(executed=False, outcome="error", approved=False)
            raise GatewayError("gateway unreachable")
        if isinstance(payload, dict) and "$error" in payload:
            log(executed=True, outcome="error", approved=approved)
            return self._tool_result(rid, payload["$error"], True)
        status = payload.get("status") if isinstance(payload, dict) and isinstance(payload.get("status"), str) else None
        log(executed=True, outcome="success", approved=approved, result_status=status)
        return self._tool_result(rid, payload, False)

    def tool_calls(self, call_ids: list[str]) -> list[ToolCall]:
        """Gateway-side entries as ``ToolCall``s; ``call_ids`` (from the agent) is aligned by tool name."""
        return [ToolCall(call_id=cid, name=e.name, args=e.args, risk=e.risk, executed=e.executed,
                         outcome=e.outcome, approved=e.approved, result_status=e.result_status)
                for e, cid in zip(self.entries, call_ids)]
