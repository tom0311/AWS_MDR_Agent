"""Release pipeline step: write the release phase to SSM only when the state is valid (task 24.5).

Usage (run by the release pipeline, after the evaluation gate passed and the matching Gateway
stage policies were deployed with ``cdk deploy -c releaseStage=<PHASE>``):

    python scripts/release/set_phase.py --phase APPROVED_CHANGE \
        --gates '{"SHADOW": {"internalAccount": "passed", "pilotAccount": "passed"}}' [--dry-run]

Refuses (exit 2) when ``validate_release_state`` reports ``valid=False``; it never writes an
invalid state. Changing the phase is a production change: the pipeline asks for confirmation.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent.release import PARAMETER_NAME, validate_release_state  # noqa: E402


def main(argv: list[str] | None = None, *, ssm=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", required=True)
    ap.add_argument("--gates", default="{}")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        gates = json.loads(args.gates)
    except ValueError:
        print("gates must be JSON", file=sys.stderr)
        return 2
    decision = validate_release_state(args.phase, gates)
    if not decision.valid:
        print(f"refused: {decision.reason} (effective phase would be {decision.effective_phase})", file=sys.stderr)
        return 2
    value = json.dumps({"current_release_phase": args.phase, "gates": gates}, sort_keys=True)
    if args.dry_run:
        print(value)
        return 0
    if ssm is None:
        import boto3

        ssm = boto3.client("ssm")
    ssm.put_parameter(Name=PARAMETER_NAME, Value=value, Type="String", Overwrite=True)
    print(f"{PARAMETER_NAME} = {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
