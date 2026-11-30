"""Structured findings the model records, plus the evidence check."""

from dataclasses import asdict, dataclass, replace
from enum import StrEnum


class Risk(StrEnum):
    ALTO = "alto"
    LEGITIMO = "legitimo"
    BAJO = "bajo"
    SIN_DECIDIR = "sin_decidir"


class Decision(StrEnum):
    REVERTIR = "revertir"
    PASAR_AL_CODIGO = "pasar_al_codigo"
    INFORMAR = "informar"
    REVISAR_A_MANO = "revisar_a_mano"


@dataclass(frozen=True)
class Evidence:
    tool: str
    detail: str
    ref: str


@dataclass(frozen=True)
class Finding:
    address: str
    attribute: str
    before: str
    after: str
    risk: Risk
    decision: Decision
    explanation: str
    evidence: list[Evidence]
    verified: bool = True
    rule_note: str | None = None


_REQUIRED = ("address", "attribute", "before", "after", "risk", "decision", "explanation")


def _enum(cls: type[StrEnum], field: str, value: object) -> StrEnum:
    try:
        return cls(value)
    except ValueError:
        valid = ", ".join(m.value for m in cls)
        raise ValueError(f"Valor no valido para {field}: {value!r} (validos: {valid})") from None


def finding_from_tool(data: dict) -> Finding:
    """Build a Finding from the arguments of the `record_finding` tool."""
    missing = [k for k in _REQUIRED if k not in data]
    if missing:
        raise ValueError(f"Faltan campos obligatorios en la conclusion: {', '.join(missing)}")
    evidence = []
    for raw in data.get("evidence") or []:
        if not isinstance(raw, dict):
            raise ValueError(f"Prueba mal formada: {raw!r}")  # noqa: TRY004
        evidence.append(
            Evidence(
                tool=str(raw.get("tool", "")),
                detail=str(raw.get("detail", "")),
                ref=str(raw.get("ref", "")),
            )
        )
    return Finding(
        address=str(data["address"]),
        attribute=str(data["attribute"]),
        before=str(data["before"]),
        after=str(data["after"]),
        risk=_enum(Risk, "risk", data["risk"]),
        decision=_enum(Decision, "decision", data["decision"]),
        explanation=str(data["explanation"]),
        evidence=evidence,
    )


def verify_evidence(finding: Finding, seen: list[str]) -> Finding:
    """Mark the finding unverified unless every evidence ref appears in a tool result."""
    ok = all(e.ref and any(e.ref in text for text in seen) for e in finding.evidence)
    return finding if ok else replace(finding, verified=False)


def finding_to_dict(finding: Finding) -> dict:
    """Plain JSON-serializable form of a finding."""
    data = asdict(finding)
    data["risk"] = finding.risk.value
    data["decision"] = finding.decision.value
    return data
