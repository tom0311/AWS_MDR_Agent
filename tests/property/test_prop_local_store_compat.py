"""Property 3: 兼容 local_store 文件格式 (task 3.8).

Validates: Requirements 3.2
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.repositories.local_json import LocalJsonRepository
from tests.fixtures import legacy_local_store as legacy

from .repo_strategies import deployment_ids, deployment_records, phases, statuses

legacy_ops = st.one_of(
    st.tuples(st.just("put"), deployment_records),
    st.tuples(st.just("phase"), deployment_ids, phases, statuses),
    st.tuples(st.just("status"), deployment_ids, st.sampled_from(["authorizing", "connected"])),
)


def _apply(op) -> None:
    kind = op[0]
    if kind == "put":
        legacy.put_item(op[1])
    elif kind == "phase":
        legacy.update_phase(op[1], op[2], op[3])
    else:
        legacy.update_status(op[1], op[2])


def _ids(ops) -> set[str]:
    return {op[1]["deploymentId"] if op[0] == "put" else op[1] for op in ops}


@settings(max_examples=150, deadline=None)
@given(st.lists(legacy_ops, min_size=1, max_size=10))
def test_new_repo_reads_what_legacy_wrote(ops) -> None:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "state.json"
        saved = os.environ.get("MDR_STATE_FILE")
        os.environ["MDR_STATE_FILE"] = str(path)
        try:
            for op in ops:
                _apply(op)
            repo = LocalJsonRepository(path)
            for dep_id in _ids(ops):
                assert repo.get_deployment(dep_id) == legacy.get_item(dep_id)
            assert repo.get_latest_deployment() == legacy.get_latest()

            # Writing back through the new repository keeps records readable by legacy code.
            for dep_id in _ids(ops):
                rec = repo.get_deployment(dep_id)
                if rec is None:
                    continue
                repo.put_deployment(rec)
                back = legacy.get_item(dep_id)
                assert {k: v for k, v in back.items() if k not in ("createdAt", "updatedAt")} == \
                    {k: v for k, v in rec.items() if k not in ("createdAt", "updatedAt")}
        finally:
            if saved is None:
                os.environ.pop("MDR_STATE_FILE", None)
            else:
                os.environ["MDR_STATE_FILE"] = saved
