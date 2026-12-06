"""Hypothesis strategies for Repository properties."""

from __future__ import annotations

from hypothesis import strategies as st

REGIONS = ["us-east-1", "us-west-2", "eu-west-1", "ap-southeast-1", "ap-northeast-1"]

account_ids = st.text(alphabet="0123456789", min_size=12, max_size=12)
regions = st.sampled_from(REGIONS)
deployment_ids = st.builds(lambda a, r: f"deploy-{a}-{r}", account_ids, regions)
phases = st.sampled_from(["p1", "p2", "p3", "p4", "p5"])
statuses = st.sampled_from(["pending", "running", "done", "failed"])
phase_maps = st.dictionaries(phases, statuses, max_size=5)

deployment_records = st.builds(
    lambda dep_id, ext, status, phase_map, with_phases: {
        "deploymentId": dep_id,
        "accountId": dep_id.split("-")[1],
        "region": dep_id.split("-", 2)[2],
        "externalId": ext,
        "status": status,
        **({"phases": phase_map} if with_phases else {}),
    },
    deployment_ids,
    st.text(alphabet="abcdef0123456789-", min_size=1, max_size=20),
    st.sampled_from(["authorizing", "connected"]),
    phase_maps,
    st.booleans(),
)

result_items = st.fixed_dictionaries(
    {"stack": st.sampled_from(["mdr-asr-orchestrator", "mdr-routing", "mdr-foundation", "MDR-CrossAccount-Role"]),
     "status": st.sampled_from(["waiting", "deleting", "deleted", "not_found", "already_deleted", "error"])},
    optional={"errorCode": st.sampled_from(["AccessDenied", "DELETE_FAILED"])},
)

cleanup_jobs = st.fixed_dictionaries(
    {"inProgress": st.booleans(), "done": st.booleans(),
     "startTime": st.one_of(st.none(), st.integers(1_700_000_000, 1_800_000_000),
                            st.integers(1_700_000_000, 1_800_000_000).map(lambda x: x + 0.5)),
     "results": st.lists(result_items, max_size=4)},
    optional={"jobId": st.sampled_from(["cleanup", "retry"])},
)
