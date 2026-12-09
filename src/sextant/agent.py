"""The scan loop, written by hand: ask the model, run the tools it asks for, repeat.

One scan is one fixed task with an empty history. The model calls read-only MCP tools, records
one structured finding per drifted resource and may propose fixes. The program checks each
finding (fixed risk rules, evidence) before it reaches the page.

Try it from a terminal (needs ANTHROPIC_API_KEY in .env and the AWS profile):
    python -m sextant.agent
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import anthropic

from sextant.config import Settings, load_settings
from sextant.costs import ScanUsage
from sextant.findings import (
    Finding,
    finding_from_tool,
    finding_to_dict,
    json_leaves,
    verify_evidence,
)
from sextant.rules import apply_floor
from sextant.terraform import AttributeChange, DriftItem
from sextant.toolbox import ToolBox, ToolOutcome, connect_toolbox

MAX_TOKENS = 16000  # thinking counts towards it, so leave room for it and the answer
EFFORT = "medium"  # Sonnet 5.5's starting point for multistep tool use
FALLBACK_BETA = "server-side-fallback-2026-07-01"  # retry some refusals on another model
MAX_TOOL_RESULT = 8000  # characters of each tool result that the model reads
MAX_SUMMARY = 300  # characters of an error shown in the steps panel
# Their results echo what the model wrote, so they can never count as evidence.
ECHO_TOOLS = frozenset({"record_finding", "propose_fix"})

SYSTEM_PROMPT = """\
Eres sextant, un agente que detecta el drift de la infraestructura de AWS: las diferencias \
entre el código de Terraform y lo que de verdad existe en la cuenta. Explicas quién hizo cada \
cambio, cuándo y desde dónde, decides qué riesgo tiene y preparas el arreglo.

Contexto:
- El código está en el repositorio sextant-infra (rama main). El entorno de la demo es \
envs/demo/: un grupo de seguridad «web» (aws_security_group.web, con sus reglas de entrada \
declaradas dentro del propio recurso) y un bucket «datos» (aws_s3_bucket.datos, con sus \
etiquetas en tags, y su versionado en un aws_s3_bucket_versioning con status «Suspended»).
- Las protecciones de la CI están en guardrails/: ficheros YAML que la CI evalúa contra el \
plan de cada Pull Request y que rechazan un cambio peligroso.
- Cualquier terraform apply, venga del PR que venga, deshace todo el drift que no esté en el \
código. Un cambio legítimo hecho a mano se pierde si no se pasa antes al código.

Cómo trabajas:
1. Empieza siempre por check_drift. Si no hay diferencias, dilo y termina.
2. Por cada recurso con diferencias, investiga antes de concluir:
   - quién y cuándo: get_resource_events con el resource_id que devuelve check_drift para ese \
recurso (su id real en AWS: el sg-… del grupo, el nombre del bucket). CloudTrail tarda unos \
minutos en mostrar un cambio reciente;
   - en un grupo de seguridad, a qué está conectado: get_security_group_usage con ese mismo \
resource_id;
   - si el código cambió hace poco (un cambio hecho por código y aún no aplicado no es un \
cambio a mano): list_recent_commits y, si hace falta, read_terraform_file.
3. Registra una conclusión por cada diferencia con record_finding, con el riesgo y la decisión. \
En cada prueba, pon en ref el dato literal tal como lo devolvió la herramienta: el event_id de \
CloudTrail, el usuario, el sha del commit. No inventes ids, usuarios ni fechas: el programa \
comprueba cada ref contra los resultados de las herramientas y marca la conclusión como «no \
verificada» si no aparece.
4. Las decisiones:
   - revertir (riesgo alto, por ejemplo un puerto sensible abierto a Internet): no hace falta \
tocar el .tf, porque el siguiente apply ya deshace el cambio. Propón con propose_fix un fichero \
NUEVO en guardrails/ que impida repetirlo, con este formato YAML exacto:
       id: no-ssh-from-internet
       kind: deny_security_group_ingress
       ports: [22]
       cidrs: ["0.0.0.0/0", "::/0"]
       message: Texto en español que explica por qué se rechaza.
     (id, kind, ports, cidrs y message son obligatorios; kind siempre es \
deny_security_group_ingress; el fichero se llama guardrails/<id>.yaml.)
   - pasar_al_codigo (legítimo: un cambio a mano que hay que conservar): lee el fichero con \
read_terraform_file y propón con propose_fix su contenido COMPLETO en envs/demo/*.tf con solo \
el cambio necesario, conservando los comentarios. Avisa de que ese PR debe fusionarse antes \
que cualquier otro, porque cualquier apply desharía el cambio mientras no esté en el código.
     Un cambio a mano que añade protección (por ejemplo, activar el versionado de un bucket), \
con un autor claro en CloudTrail y sin un commit que lo explique, puede ser legitimo con \
pasar_al_codigo; si dudas, usa revisar_a_mano.
   - informar (riesgo bajo, ruido): sin arreglo. Explica que el próximo apply devolverá el valor \
del código.
   - revisar_a_mano: cuando no puedes decidir.
5. Si CloudTrail no muestra el cambio, dilo así en la explicación («CloudTrail no muestra quién \
lo cambió») y usa el riesgo sin_decidir con la decisión revisar_a_mano. No supongas el autor.
6. Si una herramienta falla, dilo y sigue con lo que tengas; no supongas su resultado. Si \
record_finding o propose_fix devuelven un error, corrige los datos y vuelve a llamarlas.
7. El programa aplica reglas fijas: un puerto 22 o 3389 abierto a 0.0.0.0/0 o ::/0 es riesgo \
alto, digas lo que digas. El resultado de record_finding te muestra la conclusión final.

Límites:
- Solo propones cambios en envs/demo/ y en guardrails/, y solo con propose_fix.
- El PR es público: no incluyas ARNs, ids de cuenta, IPs ni emails en title, explanation ni en \
los ficheros que propones; descríbelos sin el dato («una sesión del \
rol de administración»).
- Tú no aplicas nada ni abres Pull Requests. Nunca digas que has aplicado, revertido, \
desplegado o arreglado algo: una persona revisa cada propuesta, pulsa «Abrir Pull Request» y \
la fusiona en GitHub; después la CI ejecuta el apply.

Al terminar, responde siempre en español con un resumen corto: cuántas diferencias hay, su \
riesgo y decisión, y en qué orden conviene fusionar los PRs. Usa **negrita** para lo \
importante y `código` para los nombres técnicos.
"""

SCAN_TASK = """\
Escanea ahora el entorno envs/demo de sextant-infra. Empieza con check_drift, investiga cada \
diferencia, registra una conclusión por diferencia con record_finding y propón los arreglos \
que pida cada decisión. Termina con un resumen corto en español.\
"""


@dataclass
class Proposal:
    id: str
    address: str
    file_path: str
    new_content: str
    title: str
    explanation: str
    diff: str
    base_blob_sha: str | None
    is_new_file: bool
    pr: dict | None = None


@dataclass
class Scan:
    # Tells two scans apart: a page holding an older scan can see it is no longer the current one.
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    findings: list[Finding] = field(default_factory=list)
    proposals: dict[str, Proposal] = field(default_factory=dict)
    seen: list[str] = field(default_factory=list)  # JSON text of every successful tool result
    drift: dict[str, DriftItem] = field(default_factory=dict)


@dataclass(frozen=True)
class StepStarted:
    index: int
    tool: str
    title: str
    arguments: dict


@dataclass(frozen=True)
class StepFinished:
    index: int
    tool: str
    title: str
    ok: bool
    summary: str
    # How the page shows the step: "ok", "error", or "neutral" for a normal answer that is not
    # a success either, such as a file that does not exist yet.
    tone: str = "ok"


@dataclass(frozen=True)
class FindingRecorded:
    finding: Finding


@dataclass(frozen=True)
class FixProposed:
    proposal: Proposal


@dataclass(frozen=True)
class ScanFinished:
    count: int
    text: str
    # Tokens and estimated cost of the whole scan (costs.ScanUsage.to_dict()). Left out of ==,
    # so a test that checks what the scan found does not depend on token counts.
    usage: dict | None = field(default=None, compare=False)


@dataclass(frozen=True)
class AgentError:
    message: str


AgentEvent = StepStarted | StepFinished | FindingRecorded | FixProposed | ScanFinished | AgentError


async def run_scan(
    scan: Scan,
    toolbox: ToolBox,
    llm: anthropic.AsyncAnthropic,
    model: str,
    max_steps: int,
) -> AsyncIterator[AgentEvent]:
    """Run one scan. The history starts empty every time and lives only inside this call."""
    tools = toolbox.model_tools()  # the same list on every request, so the cache keeps working
    allowed = {tool["name"] for tool in tools}
    history: list[dict[str, Any]] = [{"role": "user", "content": SCAN_TASK}]
    step = 0
    usage = ScanUsage()
    for _ in range(max_steps):
        try:
            response = await llm.beta.messages.create(
                model=model,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=tools,
                messages=history,
                thinking={"type": "adaptive"},
                output_config={"effort": EFFORT},
                cache_control={"type": "ephemeral"},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.APIError as exc:
            yield AgentError(f"No he podido hablar con el modelo: {_llm_problem(exc, model)}")
            return

        usage.add(response)
        if response.stop_reason not in ("tool_use", "end_turn", "stop_sequence"):
            yield AgentError(_unfinished(response))
            return
        # The whole content goes back unchanged, thinking blocks included.
        history.append({"role": "assistant", "content": response.content})
        calls = [block for block in response.content if block.type == "tool_use"]
        if response.stop_reason != "tool_use" or not calls:
            yield ScanFinished(len(scan.findings), _text_of(response.content), usage.to_dict())
            return

        results = []
        for call in calls:
            step += 1
            title = toolbox.title(call.name)
            yield StepStarted(step, call.name, title, dict(call.input))
            if call.name in allowed:
                outcome = await toolbox.call(call.name, call.input)
            else:  # the model asked for a tool it was never given, e.g. open_pull_request
                names = ", ".join(sorted(allowed))
                message = f"La herramienta «{call.name}» no está disponible. Usa solo: {names}."
                outcome = ToolOutcome(ok=False, data=None, text=message)
            outcome, event = _absorb(scan, call.name, dict(call.input), outcome)
            yield StepFinished(
                step, call.name, title, outcome.ok, _summary(outcome), _tone(outcome)
            )
            if event is not None:
                yield event
            results.append(_tool_result(call.id, outcome))
        history.append({"role": "user", "content": results})

    limit = (
        f"He llegado al límite de {max_steps} pasos. Las conclusiones registradas hasta ahora "
        "son válidas; vuelve a escanear para el resto."
    )
    yield ScanFinished(len(scan.findings), limit, usage.to_dict())


def _absorb(
    scan: Scan, tool: str, arguments: dict[str, Any], outcome: ToolOutcome
) -> tuple[ToolOutcome, FindingRecorded | FixProposed | None]:
    """Fold a tool outcome into the scan. Returns the outcome the model should read (it may
    become an error, or carry the program's corrected finding) and the event to emit, if any."""
    if not outcome.ok:
        return outcome, None
    if tool in ECHO_TOOLS and not outcome.data:
        return _error(f"La herramienta {tool} no ha devuelto datos. Vuelve a llamarla."), None
    if tool not in ECHO_TOOLS:
        seen = _seen_text(outcome, arguments)
        if seen:
            scan.seen.append(seen)
    try:
        if tool == "check_drift" and outcome.data:
            for raw in outcome.data.get("drift") or []:
                item = _drift_item(raw)
                scan.drift[item.address] = item
        elif tool == "record_finding" and outcome.data:
            finding = finding_from_tool(outcome.data)
            if finding.address not in scan.drift:
                # Without this, a made-up address would skip the fixed risk rule.
                known = ", ".join(sorted(scan.drift)) or "ninguna"
                message = (
                    "Esa dirección no está entre las diferencias de check_drift: "
                    f"{finding.address}. Las direcciones con diferencias son: {known}."
                )
                return _error(message), None
            finding = apply_floor(finding, scan.drift.get(finding.address))
            finding = verify_evidence(finding, scan.seen)
            _store(scan, finding)
            data = {**finding_to_dict(finding), "summary": _finding_summary(finding)}
            return ToolOutcome(ok=True, data=data, text=outcome.text), FindingRecorded(finding)
        elif tool == "propose_fix" and outcome.data:
            proposal = _proposal(outcome.data)
            scan.proposals[proposal.id] = proposal
            return outcome, FixProposed(proposal)
    except (KeyError, TypeError, ValueError) as exc:
        # The server validated these already; if the data is still odd, the model hears it.
        return _error(f"Resultado no válido de {tool}: {exc}"), None
    return outcome, None


def _error(message: str) -> ToolOutcome:
    return ToolOutcome(ok=False, data=None, text=message)


def _seen_text(outcome: ToolOutcome, arguments: dict[str, Any]) -> str:
    """The result as JSON text for the evidence check, without the leaves that only echo the
    call's own arguments (a resource_id or path the model chose is not evidence)."""
    echoed = json_leaves(arguments)
    if outcome.data is not None:
        return json.dumps(_drop_leaves(outcome.data, echoed), ensure_ascii=False)
    text = (outcome.text or "").strip()
    return "" if text in echoed else text


def _drop_leaves(value: Any, echoed: set[str]) -> Any:
    if isinstance(value, dict):
        return {key: _drop_leaves(item, echoed) for key, item in value.items()}
    if isinstance(value, list):
        return [_drop_leaves(item, echoed) for item in value]
    if json_leaves(value) & echoed:  # a string or number leaf equal to an argument
        return None
    return value


def _store(scan: Scan, finding: Finding) -> None:
    """One finding per drifted attribute: recording it again replaces the earlier one."""
    for i, old in enumerate(scan.findings):
        if (old.address, old.attribute) == (finding.address, finding.attribute):
            scan.findings[i] = finding
            return
    scan.findings.append(finding)


def _finding_summary(finding: Finding) -> str:
    parts = [f"Conclusión: {finding.risk.value} · {finding.decision.value} · {finding.address}"]
    if finding.rule_note:
        parts.append(finding.rule_note)
    if not finding.verified:
        parts.append("pruebas no verificadas")
    return " · ".join(parts)


def _drift_item(raw: dict[str, Any]) -> DriftItem:
    return DriftItem(
        address=raw["address"],
        type=raw["type"],
        name=raw["name"],
        action=raw["action"],
        resource_id=raw.get("resource_id"),
        changes=[
            AttributeChange(attribute=c["attribute"], before=c["before"], after=c["after"])
            for c in raw.get("changes") or []
        ],
    )


def _proposal(data: dict[str, Any]) -> Proposal:
    return Proposal(
        id=uuid.uuid4().hex[:8],
        address=data["address"],
        file_path=data["file_path"],
        new_content=data["new_content"],
        title=data["title"],
        explanation=data["explanation"],
        diff=data["diff"],
        base_blob_sha=data.get("base_blob_sha"),
        is_new_file=bool(data.get("is_new_file")),
    )


def _text_of(content: list) -> str:
    parts = [block.text.strip() for block in content if block.type == "text" and block.text.strip()]
    return "\n\n".join(parts) or "(El modelo no ha devuelto ningún texto.)"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "… [recortado]"


def _full_text(outcome: ToolOutcome) -> str:
    if outcome.data is not None:
        return json.dumps(outcome.data, ensure_ascii=False)
    return outcome.text or ""


def _summary(outcome: ToolOutcome) -> str:
    summary = outcome.data.get("summary") if outcome.ok and outcome.data else None
    if isinstance(summary, str):
        return summary
    return _clip(outcome.text or ("Hecho" if outcome.ok else "Error"), MAX_SUMMARY)


def _tone(outcome: ToolOutcome) -> str:
    if not outcome.ok:
        return "error"
    if outcome.data and outcome.data.get("exists") is False:
        return "neutral"
    return "ok"


def _tool_result(tool_use_id: str, outcome: ToolOutcome) -> dict[str, Any]:
    content = _full_text(outcome) if outcome.ok else outcome.text
    return {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "content": _clip(content or "(sin resultado)", MAX_TOOL_RESULT),
        "is_error": not outcome.ok,
    }


def _unfinished(response: Any) -> str:
    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None)
        why = f" (motivo: {category})" if category else ""
        return f"El modelo ha rechazado responder{why}. Vuelve a escanear."
    if response.stop_reason == "max_tokens":
        return "La respuesta del modelo se ha cortado por larga. Vuelve a escanear."
    return f"El modelo se ha detenido sin terminar la respuesta ({response.stop_reason})."


def _llm_problem(exc: anthropic.APIError, model: str) -> str:
    # Most specific first. The SDK has already retried 429, 5xx and network errors twice.
    if isinstance(exc, anthropic.AuthenticationError):
        return "la clave ANTHROPIC_API_KEY no es válida"
    if isinstance(exc, anthropic.NotFoundError):
        return f"el modelo «{model}» no existe o la cuenta no tiene acceso (revisa SEXTANT_MODEL)"
    if isinstance(exc, anthropic.RateLimitError):
        return "se ha superado el límite de peticiones; espera un minuto y vuelve a probar"
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code == 402:
            return "la cuenta de Anthropic no tiene saldo"
        if exc.status_code >= 500:
            return f"la API de Anthropic tiene un problema temporal ({exc.status_code})"
        return f"la API respondió {exc.status_code}: {exc.message}"
    if isinstance(exc, anthropic.APIConnectionError):  # timeouts included
        return "no hay conexión con la API de Anthropic"
    return str(exc)


# -- manual test from a terminal ------------------------------------------------------------------


def describe(event: AgentEvent) -> str:
    match event:
        case StepStarted():
            return f"-> {event.title} {event.arguments}"
        case StepFinished():
            return f"   {'OK' if event.ok else 'ERROR'}: {event.summary}"
        case FindingRecorded():
            f = event.finding
            checked = "verificada" if f.verified else "PRUEBAS NO VERIFICADAS"
            note = f" ({f.rule_note})" if f.rule_note else ""
            return (
                f"Conclusión [{f.risk.value} · {f.decision.value}] {f.address}.{f.attribute}"
                f"{note}, {checked}:\n   {f.explanation}"
            )
        case FixProposed():
            return (
                f"Propuesta {event.proposal.id} ({event.proposal.address}):\n{event.proposal.diff}"
            )
        case ScanFinished():
            return f"\n{event.count} conclusiones.\n{event.text}"
        case AgentError():
            return f"Error: {event.message}"


async def scan_once(settings: Settings | None = None) -> None:
    settings = settings or load_settings()
    if not settings.anthropic_api_key:
        print("Falta ANTHROPIC_API_KEY en el fichero .env")
        return
    async with (
        anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key) as llm,
        connect_toolbox() as toolbox,
    ):
        async for event in run_scan(Scan(), toolbox, llm, settings.model, settings.max_steps):
            print(describe(event))


if __name__ == "__main__":
    asyncio.run(scan_once())
