import re

import pytest
from llm_fakes import (
    ScriptedLLM,
    connection_error,
    reply,
    text,
    thinking,
    tool_use,
    with_usage,
)
from toolbox_fakes import DRIFT_OK, FakeToolBox

from sextant.agent import (
    SCAN_TASK,
    SYSTEM_PROMPT,
    AgentError,
    FindingRecorded,
    FixProposed,
    Scan,
    ScanFinished,
    StepFinished,
    StepStarted,
    run_scan,
    scan_once,
)
from sextant.config import load_settings
from sextant.findings import Decision, Risk
from sextant.terraform import AttributeChange, DriftItem
from sextant.toolbox import ToolOutcome

MODEL = "claude-sonnet-5-5"
SG = "aws_security_group.web"
SG_ID = "sg-0a1b2c3d4e5f60718"
EVENT_ID = "3f1c9a2e-7b41-4d0a-9c55-0e8d2b6a1f77"
SSH_RULE = {
    "protocol": "tcp",
    "from_port": 22,
    "to_port": 22,
    "cidr_blocks": ["0.0.0.0/0"],
    "ipv6_cidr_blocks": [],
}
SG_DRIFT = ToolOutcome(
    ok=True,
    data={
        "drift": [
            {
                "address": SG,
                "type": "aws_security_group",
                "name": "web",
                "action": "update",
                "changes": [{"attribute": "ingress", "before": [], "after": [SSH_RULE]}],
                "resource_id": SG_ID,
            }
        ],
        "count": 1,
        "summary": f"1 recursos distintos: {SG}",
    },
    text="{}",
)
EVENTS = ToolOutcome(
    ok=True,
    data={
        "resource_id": "sg-0a1b2c3d4e5f60718",
        "events": [
            {
                "event_id": EVENT_ID,
                "event_name": "AuthorizeSecurityGroupIngress",
                "time": "2026-11-30T09:12:00+00:00",
                "user": "ana.garcia",
                "source": "consola",
                "source_ip": "203.0.113.7",
            }
        ],
        "summary": "1 cambios; el último: AuthorizeSecurityGroupIngress por ana.garcia",
    },
    text="{}",
)
USAGE = ToolOutcome(
    ok=True,
    data={
        "group_id": "sg-0a1b2c3d4e5f60718",
        "interfaces": [],
        "exposure": "latente",
        "summary": "No está conectado a nada: riesgo latente",
    },
    text="{}",
)
GUARDRAIL = {
    "address": SG,
    "file_path": "guardrails/no-ssh-from-internet.yaml",
    "new_content": "id: no-ssh-from-internet\nkind: deny_security_group_ingress\n",
    "title": "Impedir SSH desde Internet",
    "explanation": "Rechaza cualquier grupo con el 22 abierto a 0.0.0.0/0.",
    "diff": "+id: no-ssh-from-internet\n",
    "base_blob_sha": None,
    "is_new_file": True,
    "summary": "Propuesta: crear guardrails/no-ssh-from-internet.yaml",
}


def finding_args(risk="alto", decision="revertir", ref=EVENT_ID) -> dict:
    return {
        "address": SG,
        "attribute": "ingress",
        "before": "[]",
        "after": "TCP 22 desde 0.0.0.0/0",
        "risk": risk,
        "decision": decision,
        "explanation": "Alguien abrió SSH a todo Internet desde la consola.",
        "evidence": [{"tool": "get_resource_events", "detail": "Quién lo abrió", "ref": ref}],
    }


def recorded(args: dict) -> ToolOutcome:
    """What the server returns for record_finding: the validated arguments, echoed."""
    data = {**args, "verified": True, "rule_note": None, "summary": "Conclusión"}
    return ToolOutcome(ok=True, data=data, text="{}")


def call(name: str, arguments: dict | None = None, id: str = "toolu_1"):
    return reply(thinking(), tool_use(name, arguments or {}, id=id), stop_reason="tool_use")


async def run(scan, toolbox, llm, max_steps=20) -> list:
    return [event async for event in run_scan(scan, toolbox, llm, MODEL, max_steps)]


def last_tool_results(llm: ScriptedLLM) -> list[dict]:
    return llm.calls[-1]["messages"][-1]["content"]


def finding_scan(args: dict) -> tuple[ScriptedLLM, FakeToolBox]:
    llm = ScriptedLLM(
        call("check_drift"),
        call("get_resource_events", {"resource_id": "sg-0a1b2c3d4e5f60718"}, id="toolu_2"),
        call("record_finding", args, id="toolu_3"),
        reply(text("Hecho.")),
    )
    toolbox = FakeToolBox(
        check_drift=SG_DRIFT, get_resource_events=EVENTS, record_finding=recorded(args)
    )
    return llm, toolbox


async def test_case1_happy_path():
    scan = Scan()
    args = finding_args()
    llm = ScriptedLLM(
        call("check_drift"),
        call("get_resource_events", {"resource_id": "sg-0a1b2c3d4e5f60718"}, id="toolu_2"),
        call("get_security_group_usage", {"group_id": "sg-0a1b2c3d4e5f60718"}, id="toolu_3"),
        call("propose_fix", {k: GUARDRAIL[k] for k in GUARDRAIL if k != "diff"}, id="toolu_4"),
        call("record_finding", args, id="toolu_5"),
        reply(thinking(), text("Una diferencia de riesgo alto: SSH abierto a Internet.")),
    )
    toolbox = FakeToolBox(
        check_drift=SG_DRIFT,
        get_resource_events=EVENTS,
        get_security_group_usage=USAGE,
        propose_fix=ToolOutcome(ok=True, data=GUARDRAIL, text="{}"),
        record_finding=recorded(args),
    )
    events = await run(scan, toolbox, llm)

    assert [type(e) for e in events] == [
        *[StepStarted, StepFinished] * 4,
        FixProposed,
        StepStarted,
        StepFinished,
        FindingRecorded,
        ScanFinished,
    ]
    assert [e.tool for e in events if isinstance(e, StepStarted)] == [
        "check_drift",
        "get_resource_events",
        "get_security_group_usage",
        "propose_fix",
        "record_finding",
    ]
    assert all(e.ok for e in events if isinstance(e, StepFinished))

    proposal = events[8].proposal
    assert re.fullmatch(r"[0-9a-f]{8}", proposal.id)
    assert scan.proposals == {proposal.id: proposal}
    assert proposal.address == SG
    assert proposal.file_path == "guardrails/no-ssh-from-internet.yaml"
    assert proposal.base_blob_sha is None
    assert proposal.is_new_file is True
    assert proposal.pr is None

    finding = events[11].finding
    assert finding.risk == Risk.ALTO
    assert finding.decision == Decision.REVERTIR
    assert finding.verified is True
    assert scan.findings == [finding]
    assert events[-1] == ScanFinished(
        count=1, text="Una diferencia de riesgo alto: SSH abierto a Internet."
    )

    assert scan.drift == {
        SG: DriftItem(
            SG,
            "aws_security_group",
            "web",
            "update",
            [AttributeChange("ingress", [], [SSH_RULE])],
            resource_id=SG_ID,
        )
    }
    # Every scan starts from an empty history with the fixed task.
    assert llm.calls[0]["messages"] == [{"role": "user", "content": SCAN_TASK}]


async def test_floor_applied_when_model_says_bajo():
    scan = Scan()
    llm, toolbox = finding_scan(finding_args(risk="bajo", decision="informar"))
    events = await run(scan, toolbox, llm)

    [recorded_event] = [e for e in events if isinstance(e, FindingRecorded)]
    finding = recorded_event.finding
    assert finding.risk == Risk.ALTO
    assert finding.decision == Decision.REVISAR_A_MANO
    assert finding.rule_note == "Regla fija: puerto 22 abierto a 0.0.0.0/0"
    assert scan.findings == [finding]
    # The model is told what the program decided, so its summary matches the card.
    [result] = last_tool_results(llm)
    assert '"risk": "alto"' in result["content"]
    assert "Regla fija" in result["content"]


async def test_invented_event_id_is_unverified():
    scan = Scan()
    llm, toolbox = finding_scan(finding_args(ref="00000000-dead-beef-0000-000000000000"))
    events = await run(scan, toolbox, llm)

    [recorded_event] = [e for e in events if isinstance(e, FindingRecorded)]
    assert recorded_event.finding.verified is False
    assert scan.findings[0].verified is False


async def test_finding_cannot_verify_itself():
    """A ref that only appears in the model's own record_finding echo is not evidence."""
    scan = Scan()
    args = finding_args(ref="evento-inventado")
    llm = ScriptedLLM(
        call("check_drift"),
        call("record_finding", args, id="toolu_2"),
        call("record_finding", args, id="toolu_3"),
        reply(text("Hecho.")),
    )
    toolbox = FakeToolBox(check_drift=SG_DRIFT, record_finding=recorded(args))
    await run(scan, toolbox, llm)

    assert [f.verified for f in scan.findings] == [False]  # recorded twice, kept once
    assert not any("evento-inventado" in seen for seen in scan.seen)


async def test_no_drift_finishes_with_zero_findings():
    scan = Scan()
    llm = ScriptedLLM(call("check_drift"), reply(text("No hay diferencias.")))
    events = await run(scan, FakeToolBox(check_drift=DRIFT_OK), llm)

    assert events == [
        StepStarted(index=1, tool="check_drift", title="Comprobar drift", arguments={}),
        StepFinished(
            index=1, tool="check_drift", title="Comprobar drift", ok=True, summary="Sin diferencias"
        ),
        ScanFinished(count=0, text="No hay diferencias."),
    ]
    assert scan.findings == []
    assert scan.drift == {}
    assert len(scan.seen) == 1


async def test_unknown_tool_is_refused():
    scan = Scan()
    sneaky = {"file_path": "envs/demo/main.tf", "new_content": "x", "title": "t"}
    llm = ScriptedLLM(call("open_pull_request", sneaky), reply(text("No puedo.")))
    toolbox = FakeToolBox()
    events = await run(scan, toolbox, llm)

    assert toolbox.calls == []
    finished = next(e for e in events if isinstance(e, StepFinished))
    assert finished.ok is False
    [result] = last_tool_results(llm)
    assert result["is_error"] is True
    assert "no está disponible" in result["content"]
    assert scan.seen == []


async def test_step_limit_finishes_with_message():
    scan = Scan()
    endless = [call("check_drift", id=f"toolu_{i}") for i in range(2)]
    llm = ScriptedLLM(*endless)
    events = await run(scan, FakeToolBox(check_drift=DRIFT_OK), llm, max_steps=2)

    assert len(llm.calls) == 2
    assert events[-1] == ScanFinished(
        count=0,
        text=(
            "He llegado al límite de 2 pasos. Las conclusiones registradas hasta ahora son "
            "válidas; vuelve a escanear para el resto."
        ),
    )


async def test_llm_connection_error_is_spanish():
    scan = Scan()
    llm = ScriptedLLM(call("check_drift"), connection_error())
    events = await run(scan, FakeToolBox(check_drift=DRIFT_OK), llm)

    assert events[-1] == AgentError(
        "No he podido hablar con el modelo: no hay conexión con la API de Anthropic"
    )


async def test_failed_record_finding_stores_nothing():
    scan = Scan()
    error = ToolOutcome(ok=False, data=None, text="Valor no valido para risk: 'altísimo'")
    llm = ScriptedLLM(call("record_finding", finding_args()), reply(text("Hecho.")))
    events = await run(scan, FakeToolBox(record_finding=error), llm)

    assert not any(isinstance(e, FindingRecorded) for e in events)
    assert scan.findings == []
    [result] = last_tool_results(llm)
    assert result["is_error"] is True


async def test_request_uses_adaptive_thinking_caching_and_refusal_fallback():
    llm = ScriptedLLM(reply(text("Hola.")))
    await run(Scan(), FakeToolBox(), llm)

    request = llm.calls[0]
    assert request["model"] == MODEL
    assert request["system"] == SYSTEM_PROMPT
    assert request["max_tokens"] == 16000
    assert request["thinking"] == {"type": "adaptive"}
    assert request["output_config"] == {"effort": "medium"}
    assert request["cache_control"] == {"type": "ephemeral"}
    assert request["fallbacks"] == "default"
    assert request["betas"] == ["server-side-fallback-2026-07-01"]


def test_system_prompt_keeps_the_rules():
    for rule in (
        "español",
        "check_drift",
        "record_finding",
        "propose_fix",
        "guardrails/",
        "envs/demo/",
        "deny_security_group_ingress",
        "sin_decidir",
        "revisar_a_mano",
        "ref",
    ):
        assert rule in SYSTEM_PROMPT


async def test_scan_without_api_key_says_what_is_missing(capsys):
    await scan_once(settings=load_settings({}))

    assert capsys.readouterr().out.strip() == "Falta ANTHROPIC_API_KEY en el fichero .env"


async def test_echoed_arguments_do_not_count_as_evidence():
    """A model that passes a made-up value as an argument cannot then cite its echo."""
    scan = Scan()
    args = finding_args(ref="ana.garcia")
    echo = ToolOutcome(
        ok=True,
        data={"resource_id": "ana.garcia", "events": [], "summary": "Sin cambios registrados"},
        text="{}",
    )
    llm = ScriptedLLM(
        call("check_drift"),
        call("get_resource_events", {"resource_id": "ana.garcia"}, id="toolu_2"),
        call("record_finding", args, id="toolu_3"),
        reply(text("Hecho.")),
    )
    toolbox = FakeToolBox(
        check_drift=SG_DRIFT, get_resource_events=echo, record_finding=recorded(args)
    )
    await run(scan, toolbox, llm)

    assert scan.findings[0].verified is False
    assert "Sin cambios registrados" in scan.seen[1]
    assert "ana.garcia" not in scan.seen[1]


async def test_finding_for_an_address_without_drift_is_refused():
    """Otherwise a made-up address would skip the fixed rule."""
    scan = Scan()
    args = {**finding_args(risk="bajo", decision="informar"), "address": "aws_s3_bucket.otro"}
    llm = ScriptedLLM(
        call("check_drift"),
        call("record_finding", args, id="toolu_2"),
        reply(text("Hecho.")),
    )
    toolbox = FakeToolBox(check_drift=SG_DRIFT, record_finding=recorded(args))
    events = await run(scan, toolbox, llm)

    assert not any(isinstance(e, FindingRecorded) for e in events)
    assert scan.findings == []
    finished = [e for e in events if isinstance(e, StepFinished)]
    assert finished[-1].ok is False
    [result] = last_tool_results(llm)
    assert result["is_error"] is True
    assert result["content"].startswith(
        "Esa dirección no está entre las diferencias de check_drift: aws_s3_bucket.otro"
    )


async def test_padded_address_matches_the_drift():
    scan = Scan()
    args = {**finding_args(risk="bajo", decision="informar"), "address": f"  {SG} "}
    llm, toolbox = finding_scan(args)
    await run(scan, toolbox, llm)

    [finding] = scan.findings
    assert finding.address == SG
    assert finding.risk == Risk.ALTO  # the floor still applies


async def test_two_tool_calls_in_one_turn_answer_in_one_message():
    scan = Scan()
    both = reply(
        thinking(),
        tool_use("check_drift", {}, id="toolu_a"),
        tool_use("get_resource_events", {"resource_id": SG_ID}, id="toolu_b"),
        stop_reason="tool_use",
    )
    llm = ScriptedLLM(both, reply(text("Hecho.")))
    toolbox = FakeToolBox(check_drift=SG_DRIFT, get_resource_events=EVENTS)
    await run(scan, toolbox, llm)

    sent = llm.calls[1]["messages"]
    assert len(sent) == 3
    assistant, results = sent[1], sent[2]
    assert assistant["role"] == "assistant"
    assert [b.type for b in assistant["content"]] == ["thinking", "tool_use", "tool_use"]
    assert assistant["content"][0].signature == "sig"
    assert results["role"] == "user"
    assert [r["tool_use_id"] for r in results["content"]] == ["toolu_a", "toolu_b"]
    assert [r["is_error"] for r in results["content"]] == [False, False]


async def test_record_finding_and_propose_fix_without_data_are_errors():
    for tool in ("record_finding", "propose_fix"):
        scan = Scan()
        empty = ToolOutcome(ok=True, data=None, text="no es JSON")
        llm = ScriptedLLM(call("check_drift"), call(tool, {}, id="toolu_2"), reply(text("Hecho.")))
        events = await run(scan, FakeToolBox(check_drift=SG_DRIFT, **{tool: empty}), llm)

        assert not any(isinstance(e, (FindingRecorded, FixProposed)) for e in events)
        assert scan.findings == [] and scan.proposals == {}
        [result] = last_tool_results(llm)
        assert result["is_error"] is True, tool


async def test_failed_tool_result_is_not_seen():
    scan = Scan()
    down = ToolOutcome(
        ok=False, data=None, text="No puedo usar el perfil de AWS «sextant-readonly»"
    )
    llm = ScriptedLLM(
        call("get_resource_events", {"resource_id": SG_ID}),
        reply(text("CloudTrail no responde.")),
    )
    await run(scan, FakeToolBox(get_resource_events=down), llm)

    assert scan.seen == []


def test_system_prompt_points_to_resource_id_and_legitimo():
    assert "resource_id" in SYSTEM_PROMPT
    assert "legitimo" in SYSTEM_PROMPT


def test_prompt_says_the_pr_is_public():
    assert "El PR es público" in SYSTEM_PROMPT
    assert "ARNs, ids de cuenta, IPs ni emails" in SYSTEM_PROMPT


async def test_each_step_has_a_tone_for_the_page():
    """ok in green, error in red, and a normal "not there yet" answer in neutral."""
    missing = ToolOutcome(
        ok=True,
        data={
            "path": "guardrails/no-ssh.yaml",
            "exists": False,
            "content": None,
            "summary": "El fichero aún no existe: guardrails/no-ssh.yaml",
        },
        text="{}",
    )
    llm = ScriptedLLM(
        call("check_drift"),
        call("read_terraform_file", {"path": "guardrails/no-ssh.yaml"}, id="toolu_2"),
        call("open_pull_request", {}, id="toolu_3"),
        reply(text("Hecho.")),
    )
    toolbox = FakeToolBox(check_drift=DRIFT_OK, read_terraform_file=missing)
    events = await run(Scan(), toolbox, llm)

    tones = [e.tone for e in events if isinstance(e, StepFinished)]
    assert tones == ["ok", "neutral", "error"]


async def test_the_scan_reports_its_tokens_and_cost():
    llm = ScriptedLLM(
        with_usage(call("check_drift"), 1_000_000, 0),
        with_usage(reply(text("No hay diferencias.")), 0, 100_000),
    )
    events = await run(Scan(), FakeToolBox(check_drift=DRIFT_OK), llm)

    usage = events[-1].usage
    assert (usage["input_tokens"], usage["output_tokens"], usage["requests"]) == (
        1_000_000,
        100_000,
        2,
    )
    assert usage["cost_usd"] == pytest.approx(2.0 + 1.0)  # Sonnet 5.5: 2 USD in, 10 out per 1M


async def test_a_scan_cut_by_the_step_limit_still_reports_its_usage():
    llm = ScriptedLLM(with_usage(call("check_drift"), 10, 5))
    events = await run(Scan(), FakeToolBox(check_drift=DRIFT_OK), llm, max_steps=1)

    assert events[-1].usage["input_tokens"] == 10
