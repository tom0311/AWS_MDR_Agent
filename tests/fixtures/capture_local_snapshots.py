"""Capture the current Dev_Server LOCAL_MODE responses (task 6.1; Requirements 2.8, 6.5).

Run BEFORE dev_server.py is rewritten:

    LOCAL_MODE=true .venv/bin/python tests/fixtures/capture_local_snapshots.py

Writes ``tests/fixtures/local_mode_snapshots.json``: for each call in a fixed wizard
sequence, the status code and body with unstable fields (random IDs, timestamps)
replaced by ``"<unstable>"``.

The legacy LOCAL_MODE ``/report`` handler imports ``lambdas.compliance.handler``,
which creates boto3 clients at import and, for ``acceptance``/``baseline``, calls AWS.
The capture runs inside ``moto.mock_aws`` with fake credentials so nothing leaves the
machine; those two report bodies are recorded but marked ``compare: "keys"`` because
the new simulator returns simulated data instead of calling AWS (Requirement 2.8).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).with_name("local_mode_snapshots.json")
UNSTABLE_KEYS = {"externalId", "timestamp", "expiration", "generatedAt", "startTime", "elapsedTotal"}
DEP = "deploy-123456789012-us-east-1"

SEQUENCE = [
    ("auth", "POST", "/api/auth", {"accountId": "123456789012", "region": "us-east-1"}),
    ("verify", "POST", "/api/verify", {"roleArn": "arn:aws:iam::123456789012:role/MDR-CrossAccount-Role",
                                       "externalId": "norvex-mdr-1a2b3c4d-9012", "deploymentId": DEP}),
    ("status_all_before", "GET", "/api/status/all", None),
    ("deploy_p1", "POST", "/api/deploy/p1", {"deploymentId": DEP}),
    ("deploy_p2", "POST", "/api/deploy/p2", {"deploymentId": DEP, "params": {"guardduty_frequency": "15",
                                                                             "fsbp": "true", "cis": "true",
                                                                             "pci": "false"}}),
    ("deploy_p3", "POST", "/api/deploy/p3", {"deploymentId": DEP, "params": {"email": "secops@example.com"}}),
    ("deploy_p4", "POST", "/api/deploy/p4", {"deploymentId": DEP, "params": {}}),
    ("deploy_optional", "POST", "/api/deploy/optional", {"item": "ebs_encryption"}),
    ("status_all", "GET", "/api/status/all", None),
    ("status_p1", "GET", "/api/status/p1", None),
    ("status_p5", "GET", "/api/status/p5", None),
    ("check_p1", "GET", "/api/check/p1", None),
    ("check_p2", "GET", "/api/check/p2", None),
    ("check_p3", "GET", "/api/check/p3", None),
    ("compliance", "GET", "/api/compliance", None),
    ("health", "GET", "/api/health", None),
    ("findings", "GET", "/api/findings", None),
    ("remediation_history", "GET", "/api/remediation-history", None),
    ("report_sop", "POST", "/api/report", {"action": "generate_report", "reportType": "sop"}),
    ("report_acceptance", "POST", "/api/report", {"action": "generate_report", "reportType": "acceptance"}),
    ("report_baseline", "POST", "/api/report", {"action": "generate_report", "reportType": "baseline"}),
    ("sns_subscribe", "POST", "/api/sns/subscribe", {"email": "secops@example.com",
                                                     "topicName": "mdr-security-alerts"}),
    ("sns_test", "POST", "/api/sns/test", {}),
    ("cleanup_preflight", "GET", "/api/cleanup/preflight", None),
    ("cleanup", "POST", "/api/cleanup", {"resetState": True, "emptyBuckets": False}),
    ("cleanup_status", "GET", "/api/cleanup/status", None),
    ("cleanup_retry", "POST", "/api/cleanup/retry", {}),
    ("status_all_after_cleanup", "GET", "/api/status/all", None),
]
KEYS_ONLY = {"report_acceptance", "report_baseline"}


def scrub(value):
    if isinstance(value, dict):
        return {k: ("<unstable>" if k in UNSTABLE_KEYS else scrub(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


def main() -> int:
    if os.environ.get("LOCAL_MODE", "true").lower() == "false":
        print("refusing to run with LOCAL_MODE=false", file=sys.stderr)
        return 2
    os.environ.update({"LOCAL_MODE": "true", "AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing",
                       "AWS_SECRET_ACCESS_KEY": "testing", "AWS_SESSION_TOKEN": "testing",
                       "AWS_EC2_METADATA_DISABLED": "true", "AWS_CONFIG_FILE": "/dev/null",
                       "AWS_SHARED_CREDENTIALS_FILE": "/dev/null"})
    sys.path.insert(0, str(ROOT))
    from fastapi.testclient import TestClient
    from moto import mock_aws

    with mock_aws():
        import dev_server

        client = TestClient(dev_server.app)
        snapshots = {}
        for key, method, path, body in SEQUENCE:
            resp = client.request(method, path, json=body) if body is not None else client.request(method, path)
            snapshots[key] = {
                "method": method,
                "path": path,
                "request": body,
                "status": resp.status_code,
                "body": scrub(resp.json()),
                "compare": "keys" if key in KEYS_ONLY else "exact",
            }
    OUT.write_text(json.dumps(snapshots, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(snapshots)} snapshots to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
