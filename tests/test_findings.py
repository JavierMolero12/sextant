import json

import pytest

from sextant.findings import (
    Decision,
    Evidence,
    Finding,
    Risk,
    finding_from_tool,
    finding_to_dict,
    verify_evidence,
)


def make_finding(evidence) -> Finding:
    return Finding(
        address="aws_security_group.web",
        attribute="ingress",
        before="[]",
        after="ssh abierto",
        risk=Risk.ALTO,
        decision=Decision.REVERTIR,
        explanation="x",
        evidence=evidence,
    )


def tool_args(**over) -> dict:
    data = {
        "address": "aws_security_group.web",
        "attribute": "ingress",
        "before": "[]",
        "after": "ssh abierto",
        "risk": "alto",
        "decision": "revertir",
        "explanation": "Alguien abrio el 22.",
        "evidence": [{"tool": "check_drift", "detail": "d", "ref": "sg-0abc"}],
    }
    data.update(over)
    return data


def test_seen_reference_is_verified():
    f = make_finding([Evidence("check_drift", "d", "sg-0abc")])
    assert verify_evidence(f, [json.dumps({"group_id": "sg-0abc"})]).verified is True


def test_unseen_reference_is_unverified():
    f = make_finding([Evidence("check_drift", "d", "sg-9999")])
    out = verify_evidence(f, [json.dumps({"group_id": "sg-0abc"})])
    assert out.verified is False
    assert f.verified is True  # original untouched


def test_missing_ref_is_unverified():
    f = make_finding([Evidence("check_drift", "d", "")])
    assert verify_evidence(f, ["algo"]).verified is False


def test_finding_from_tool_builds_finding():
    f = finding_from_tool(tool_args())
    assert f.risk is Risk.ALTO and f.decision is Decision.REVERTIR
    assert f.evidence == [Evidence("check_drift", "d", "sg-0abc")]
    assert f.verified is True and f.rule_note is None


def test_finding_from_tool_rejects_unknown_risk():
    with pytest.raises(ValueError, match="critico"):
        finding_from_tool(tool_args(risk="critico"))


def test_finding_from_tool_rejects_unknown_decision():
    with pytest.raises(ValueError, match="borrar"):
        finding_from_tool(tool_args(decision="borrar"))


def test_finding_from_tool_rejects_missing_field():
    data = tool_args()
    del data["explanation"]
    with pytest.raises(ValueError, match="explanation"):
        finding_from_tool(data)


def test_finding_to_dict_is_json_serializable():
    d = finding_to_dict(finding_from_tool(tool_args()))
    assert d["risk"] == "alto" and d["decision"] == "revertir"
    assert d["evidence"] == [{"tool": "check_drift", "detail": "d", "ref": "sg-0abc"}]
    json.dumps(d)


def test_empty_evidence_is_unverified():
    assert verify_evidence(make_finding([]), ["algo"]).verified is False


def test_one_of_two_refs_unseen_is_unverified():
    f = make_finding([Evidence("a", "d", "sg-0abc"), Evidence("b", "d", "sg-9999")])
    assert verify_evidence(f, [json.dumps(["sg-0abc"])]).verified is False


def test_null_and_blank_ref_are_unverified():
    for ref in (None, "   ", 5):
        f = finding_from_tool(tool_args(evidence=[{"tool": "t", "detail": "d", "ref": ref}]))
        assert f.evidence[0].ref == ""
        assert verify_evidence(f, ["None 5 con espacios"]).verified is False


def test_ref_is_stripped():
    f = finding_from_tool(tool_args(evidence=[{"tool": " t ", "detail": "d", "ref": " sg-0abc "}]))
    assert f.evidence[0].ref == "sg-0abc" and f.evidence[0].tool == "t"


def test_non_list_evidence_raises_value_error():
    with pytest.raises(ValueError, match="evidence"):
        finding_from_tool(tool_args(evidence=5))


def test_risk_and_decision_are_normalised():
    f = finding_from_tool(tool_args(risk=" ALTO ", decision="Revertir"))
    assert f.risk is Risk.ALTO and f.decision is Decision.REVERTIR


def test_ref_must_be_a_whole_leaf_not_a_substring():
    seen = [
        json.dumps({"summary": "Conectado a 1 interfaces", "cidrs": ["10.0.0.0/8 y 0.0.0.0/0"]})
    ]
    for ref in ("a", "1", "0.0.0.0/0", "Conectado"):
        f = make_finding([Evidence("t", "d", ref)])
        assert verify_evidence(f, seen).verified is False, ref


def test_nested_string_and_number_leaves_verify():
    seen = [
        json.dumps({"commits": [{"sha": "9f8e7d6c5b4a", "short_sha": "9f8e7d6"}]}),
        json.dumps({"rules": [{"from_port": 22, "cidr_blocks": ["0.0.0.0/0"]}]}),
    ]
    for ref in ("9f8e7d6", "22", "0.0.0.0/0"):
        f = make_finding([Evidence("t", "d", ref)])
        assert verify_evidence(f, seen).verified is True, ref


def test_booleans_and_keys_are_not_leaves():
    seen = [json.dumps({"merged": True, "sg-0abc": None})]
    for ref in ("True", "true", "sg-0abc"):
        f = make_finding([Evidence("t", "d", ref)])
        assert verify_evidence(f, seen).verified is False, ref


def test_address_is_stripped():
    assert finding_from_tool(tool_args(address=" aws_security_group.web ")).address == (
        "aws_security_group.web"
    )


def test_validation_messages_have_their_accents():
    with pytest.raises(ValueError, match="no válido para risk.*válidos:"):
        finding_from_tool(tool_args(risk="critico"))
    with pytest.raises(ValueError, match="en la conclusión"):
        finding_from_tool({})
