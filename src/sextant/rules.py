"""Fixed risk rules applied in code, whatever the model concluded."""

from dataclasses import replace

from sextant.findings import Decision, Finding, Risk
from sextant.terraform import DriftItem

SENSITIVE_PORTS = (22, 3389)
WORLD_CIDRS = ("0.0.0.0/0", "::/0")


def _as_int(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return None


def _opens_port(rule: dict, port: int) -> bool:
    protocol = str(rule.get("protocol")).strip().lower()
    if protocol not in ("-1", "all"):
        if protocol not in ("tcp", "6"):
            return False
        low, high = _as_int(rule.get("from_port")), _as_int(rule.get("to_port"))
        if low is None or high is None or not low <= port <= high:
            return False
    return True


def _world_cidr(rule: dict) -> str | None:
    for key in ("cidr_blocks", "ipv6_cidr_blocks"):
        for cidr in rule.get(key) or []:
            if cidr in WORLD_CIDRS:
                return cidr
    return None


def minimum_risk(item: DriftItem) -> tuple[Risk, str] | None:
    """Return the risk floor for a drift item, or None when no fixed rule applies."""
    if item.type != "aws_security_group":
        return None
    for change in item.changes:
        if change.attribute != "ingress" or not isinstance(change.after, list):
            continue
        for rule in change.after:
            if not isinstance(rule, dict):
                continue
            cidr = _world_cidr(rule)
            if cidr is None:
                continue
            for port in SENSITIVE_PORTS:
                if _opens_port(rule, port):
                    return Risk.ALTO, f"Regla fija: puerto {port} abierto a {cidr}"
    return None


def apply_floor(finding: Finding, item: DriftItem | None) -> Finding:
    """Raise the finding to the rule's minimum risk; never lowers it."""
    floor = minimum_risk(item) if item is not None else None
    if floor is None or finding.risk == Risk.ALTO:
        return finding
    decision = (
        finding.decision if finding.decision == Decision.REVERTIR else Decision.REVISAR_A_MANO
    )
    return replace(finding, risk=Risk.ALTO, decision=decision, rule_note=floor[1])
