"""Structured findings the model records, plus the evidence check."""

import json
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
        return cls(str(value).strip().lower())
    except ValueError:
        valid = ", ".join(m.value for m in cls)
        raise ValueError(f"Valor no valido para {field}: {value!r} (validos: {valid})") from None


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def finding_from_tool(data: dict) -> Finding:
    """Build a Finding from the arguments of the `record_finding` tool."""
    missing = [k for k in _REQUIRED if k not in data]
    if missing:
        raise ValueError(f"Faltan campos obligatorios en la conclusion: {', '.join(missing)}")
    raw_evidence = data.get("evidence")
    if raw_evidence is None:
        raw_evidence = []
    if not isinstance(raw_evidence, list):
        raise ValueError(f"El campo evidence debe ser una lista, no {raw_evidence!r}")  # noqa: TRY004
    evidence = []
    for raw in raw_evidence:
        if not isinstance(raw, dict):
            raise ValueError(f"Prueba mal formada: {raw!r}")  # noqa: TRY004
        evidence.append(
            Evidence(
                tool=_text(raw.get("tool")),
                detail=_text(raw.get("detail")),
                ref=_text(raw.get("ref")),
            )
        )
    return Finding(
        address=str(data["address"]).strip(),
        attribute=str(data["attribute"]),
        before=str(data["before"]),
        after=str(data["after"]),
        risk=_enum(Risk, "risk", data["risk"]),
        decision=_enum(Decision, "decision", data["decision"]),
        explanation=str(data["explanation"]),
        evidence=evidence,
    )


def json_leaves(value: object) -> set[str]:
    """Every string leaf (stripped) and number leaf (as text) of a JSON value. Keys, booleans
    and nulls are not leaves."""
    if isinstance(value, bool) or value is None:
        return set()
    if isinstance(value, str):
        return {value.strip()} if value.strip() else set()
    if isinstance(value, int | float):
        return {str(value)}
    if isinstance(value, dict):
        return set().union(*(json_leaves(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(json_leaves(v) for v in value))
    return set()


def _text_leaves(text: str) -> set[str]:
    try:
        return json_leaves(json.loads(text))
    except ValueError:
        return json_leaves(text)  # not JSON: the whole text is one leaf


def verify_evidence(finding: Finding, seen: list[str]) -> Finding:
    """Mark the finding unverified unless every evidence ref equals a whole leaf (a string or a
    number) of some tool result in `seen`, which holds JSON texts. A substring is not enough."""
    leaves = set().union(*(_text_leaves(text) for text in seen))
    ok = bool(finding.evidence) and all(e.ref and e.ref.strip() in leaves for e in finding.evidence)
    return finding if ok else replace(finding, verified=False)


def finding_to_dict(finding: Finding) -> dict:
    """Plain JSON-serializable form of a finding."""
    data = asdict(finding)
    data["risk"] = finding.risk.value
    data["decision"] = finding.decision.value
    return data
