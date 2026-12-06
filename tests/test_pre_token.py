import copy

from lambdas.pre_token.handler import handler


def _event(groups, **extra):
    return {
        "version": "2",
        "triggerSource": "TokenGeneration_Authentication",
        "request": {
            "userAttributes": {"sub": "u1", "custom:role": "MdrAdmin"},
            "groupConfiguration": {"groupsToOverride": groups, "iamRolesToOverride": [], "preferredRole": None},
        },
        "response": extra.get("response", {}),
    }


def _claims(out, key):
    return out["response"]["claimsAndScopeOverrideDetails"][key]["claimsToAddOrOverride"]


def test_admin_beats_others_and_both_tokens():
    out = handler(_event(["MdrViewer", "MdrAdmin", "MdrOperator"]))
    assert _claims(out, "idTokenGeneration")["mdr_role"] == "MdrAdmin"
    assert _claims(out, "accessTokenGeneration")["mdr_role"] == "MdrAdmin"


def test_operator_over_viewer():
    assert _claims(handler(_event(["MdrViewer", "MdrOperator"])), "accessTokenGeneration")["mdr_role"] == "MdrOperator"


def test_viewer_and_non_mdr_groups_ignored():
    out = handler(_event(["other", "admins", "MdrViewer"]))
    assert _claims(out, "idTokenGeneration")["mdr_role"] == "MdrViewer"


def test_no_mdr_group_adds_nothing():
    for groups in (["other"], [], None):
        ev = _event(groups)
        before = copy.deepcopy(ev)
        assert handler(ev) == before
        assert "claimsAndScopeOverrideDetails" not in ev["response"]


def test_user_attributes_not_trusted():
    out = handler(_event(["other"]))
    assert "claimsAndScopeOverrideDetails" not in out["response"]


def test_existing_fields_preserved():
    ev = _event(["MdrOperator"], response={"claimsAndScopeOverrideDetails": {
        "idTokenGeneration": {"claimsToAddOrOverride": {"x": "1"}, "claimsToSuppress": ["email"]},
        "groupOverrideDetails": {"groupsToOverride": ["MdrOperator"]},
    }})
    out = handler(ev)
    assert out is ev
    d = out["response"]["claimsAndScopeOverrideDetails"]
    assert d["idTokenGeneration"]["claimsToAddOrOverride"] == {"x": "1", "mdr_role": "MdrOperator"}
    assert d["idTokenGeneration"]["claimsToSuppress"] == ["email"]
    assert d["groupOverrideDetails"] == {"groupsToOverride": ["MdrOperator"]}
    assert out["triggerSource"] == "TokenGeneration_Authentication"


def test_configured_lambda_entry_point_exists():
    # The CDK stacks configure "pre_token.handler.lambda_handler"; it must resolve.
    import lambdas.pre_token.handler as mod
    assert mod.lambda_handler is handler


def test_real_cognito_v2_event_with_null_override_details():
    # Shape seen from real Cognito (spike S2): the response section is present but null.
    event = {"version": "2", "triggerSource": "TokenGeneration_Authentication",
             "request": {"groupConfiguration": {"groupsToOverride": ["MdrViewer"]}},
             "response": {"claimsAndScopeOverrideDetails": None}}
    out = handler(event)
    d = out["response"]["claimsAndScopeOverrideDetails"]
    assert d["accessTokenGeneration"]["claimsToAddOrOverride"] == {"mdr_role": "MdrViewer"}
    assert d["idTokenGeneration"]["claimsToAddOrOverride"] == {"mdr_role": "MdrViewer"}
