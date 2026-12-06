"""Account authorisation and connection check (from ``lambdas/api/handler.py``).

- ``initialize_auth`` creates the deployment record with a new External ID, or
  returns the existing one (``recovered: true``) so a re-run never invalidates a trust
  role the customer already created.
- ``verify_connection`` calls ``sts:AssumeRole`` on the MDR trust role and returns
  only ``connected``, ``roleArn`` and ``expiration`` — never the credentials. Any
  AssumeRole failure maps to TARGET_ACCOUNT_ACCESS_FAILED via the CallOrigin tag.
  The role's account and the External ID must match the deployment record, both
  values the caller cannot change after ``initialize_auth``.
"""

from __future__ import annotations

import uuid

from ..errors import UnauthorizedError

ROLE_NAME = "MDR-CrossAccount-Role"
TEMPLATE_URL = "https://norvex-mdr.s3.amazonaws.com/trust-role.yaml"
EXTERNAL_ID_PREFIX = "norvex-mdr"
SESSION_NAME = "MDR-Tool-Verify"


def role_arn(account_id: str) -> str:
    return f"arn:aws:iam::{account_id}:role/{ROLE_NAME}"


def initialize_auth(op, rt) -> dict:
    account_id, region = op.body["accountId"], op.body["region"]
    deployment_id = f"deploy-{account_id}-{region}"
    result = {"deploymentId": deployment_id, "roleArn": role_arn(account_id), "templateUrl": TEMPLATE_URL}

    existing = rt.repo.get_deployment(deployment_id)
    if existing and existing.get("externalId"):
        return {**result, "externalId": existing["externalId"], "recovered": True}

    external_id = f"{EXTERNAL_ID_PREFIX}-{uuid.uuid4().hex[:8]}-{account_id[-4:]}"
    stored = rt.repo.create_deployment({
        "deploymentId": deployment_id,
        "accountId": account_id,
        "region": region,
        "externalId": external_id,
        "status": "authorizing",
        "phases": {p: "pending" for p in ("p1", "p2", "p3", "p4", "p5")},
    })
    if stored and stored.get("externalId") and stored["externalId"] != external_id:
        # Another request created the record first; return its External ID.
        return {**result, "externalId": stored["externalId"], "recovered": True}
    if existing and not existing.get("externalId"):
        # Record existed (e.g. created by update_phase) without an External ID.
        rt.repo.put_deployment({**existing, "accountId": account_id, "region": region,
                                "externalId": external_id, "status": "authorizing"})
    return {**result, "externalId": external_id}


def verify_connection(op, rt) -> dict:
    arn, external_id = op.body["roleArn"], op.body["externalId"]
    deployment_id = op.body.get("deploymentId", "")

    if deployment_id:
        account_in_arn = arn.split(":")[4]
        if deployment_id.split("-")[1] != account_in_arn:
            raise UnauthorizedError("角色所属账户与部署记录不一致。")
        record = rt.repo.get_deployment(deployment_id)
        if record and record.get("externalId") and record["externalId"] != external_id:
            raise UnauthorizedError("External ID 与部署记录不一致。")

    sts = rt.aws.client("sts", target_account=False)
    resp = sts.assume_role(RoleArn=arn, RoleSessionName=SESSION_NAME, ExternalId=external_id, DurationSeconds=900)
    expiration = resp["Credentials"]["Expiration"]
    del resp  # temporary credentials are not used further in Phase 0 and never returned

    if deployment_id:
        rt.repo.update_status(deployment_id, "connected")
    return {
        "connected": True,
        "roleArn": arn,
        "expiration": expiration.isoformat() if hasattr(expiration, "isoformat") else str(expiration),
    }
