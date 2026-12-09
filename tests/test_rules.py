import pytest

from sextant.findings import Decision, Evidence, Finding, Risk
from sextant.rules import apply_floor, minimum_risk
from sextant.terraform import AttributeChange, DriftItem


def sg_item(rules) -> DriftItem:
    return DriftItem(
        address="aws_security_group.web",
        type="aws_security_group",
        name="web",
        action="update",
        changes=[AttributeChange("ingress", [], rules)],
    )


def rule(port=22, cidr="0.0.0.0/0", protocol="tcp", to_port=None, v6=None):
    return {
        "from_port": port,
        "to_port": port if to_port is None else to_port,
        "protocol": protocol,
        "cidr_blocks": [cidr] if cidr else [],
        "ipv6_cidr_blocks": v6 or [],
    }


def make_finding(risk=Risk.BAJO, decision=Decision.INFORMAR) -> Finding:
    return Finding(
        address="aws_security_group.web",
        attribute="ingress",
        before="[]",
        after="ssh abierto",
        risk=risk,
        decision=decision,
        explanation="x",
        evidence=[Evidence("check_drift", "d", "r")],
    )


def test_ssh_world_floor_is_alto():
    risk, note = minimum_risk(sg_item([rule(22)]))
    assert risk == Risk.ALTO
    assert note == "Regla fija: puerto 22 abierto a 0.0.0.0/0"


def test_rdp_ipv6_floor_is_alto():
    item = sg_item([rule(3389, cidr=None, v6=["::/0"])])
    risk, note = minimum_risk(item)
    assert risk == Risk.ALTO
    assert "3389" in note and "::/0" in note


def test_private_cidr_has_no_floor():
    assert minimum_risk(sg_item([rule(22, cidr="10.0.0.0/8")])) is None


def test_port_range_covering_22_counts():
    assert minimum_risk(sg_item([rule(0, to_port=65535)])) is not None


def test_all_protocols_counts():
    assert minimum_risk(sg_item([rule(0, to_port=0, protocol="-1")])) is not None


def test_other_port_and_protocol_have_no_floor():
    assert minimum_risk(sg_item([rule(443)])) is None
    assert minimum_risk(sg_item([rule(22, protocol="udp")])) is None


def test_other_type_and_bad_shapes_have_no_floor():
    other = DriftItem(
        "a.b", "aws_instance", "b", "update", [AttributeChange("ingress", [], [rule()])]
    )
    assert minimum_risk(other) is None
    assert minimum_risk(sg_item("nope")) is None
    assert minimum_risk(sg_item([{"from_port": 22, "cidr_blocks": None}])) is None


def test_floor_overrides_model_bajo():
    out = apply_floor(make_finding(Risk.BAJO, Decision.INFORMAR), sg_item([rule(22)]))
    assert out.risk == Risk.ALTO
    assert out.decision == Decision.REVISAR_A_MANO
    assert "22" in out.rule_note


def test_floor_keeps_revertir():
    out = apply_floor(make_finding(Risk.BAJO, Decision.REVERTIR), sg_item([rule(22)]))
    assert out.risk == Risk.ALTO
    assert out.decision == Decision.REVERTIR


def test_floor_never_lowers_and_ignores_missing_item():
    f = make_finding(Risk.ALTO, Decision.INFORMAR)
    assert apply_floor(f, sg_item([rule(22)])) == f
    assert apply_floor(make_finding(), None) == make_finding()
    assert apply_floor(make_finding(), sg_item([rule(443)])) == make_finding()


def test_unknown_risk_raises():
    with pytest.raises(ValueError):
        Risk("x")


def test_protocol_is_case_insensitive_and_all_counts():
    assert minimum_risk(sg_item([rule(22, protocol="TCP")])) is not None
    assert minimum_risk(sg_item([rule(0, to_port=0, protocol=" All ")])) is not None


def test_protocol_number_six_counts():
    assert minimum_risk(sg_item([rule(22, protocol="6")])) is not None


def test_range_below_22_has_no_floor():
    assert minimum_risk(sg_item([rule(1, to_port=21)])) is None


def test_rdp_ipv4_floor_is_alto():
    risk, note = minimum_risk(sg_item([rule(3389)]))
    assert risk == Risk.ALTO and note == "Regla fija: puerto 3389 abierto a 0.0.0.0/0"


def test_infinite_port_does_not_crash():
    assert minimum_risk(sg_item([rule(float("inf"))])) is None
