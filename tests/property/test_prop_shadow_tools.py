"""Property 22: Shadow stage exposes only READ tools. Validates: Requirements 10.4"""
from hypothesis import given, strategies as st

from agent.gateway.tool_catalog import visible_tools
from tools.catalog import CATALOG, TARGETS

_names = st.one_of(
    st.builds(lambda t, g: f"{g}___{t}", st.sampled_from(sorted(CATALOG)), st.sampled_from(sorted(TARGETS.values()))),
    st.builds(lambda t: f"{TARGETS[CATALOG[t].risk]}___{t}", st.sampled_from(sorted(CATALOG))),
    st.text(max_size=40),
)


@given(st.lists(_names, max_size=30))
def test_shadow_only_read(names):
    for tool in visible_tools("SHADOW", [{"name": n} for n in names]):
        tool_name = tool["name"].split("___")[1]
        assert CATALOG[tool_name].risk == "READ"
        assert tool["name"].startswith("mdr-read-tools___")
