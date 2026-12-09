"""The demo mode: a recorded scan replayed through the real agent loop, with no AWS, GitHub or
Anthropic. Turn it on with SEXTANT_DEMO=1 (the whole server) or ?demo=1 (one page).

What is recorded and what is real:
- The model's answers are a script (DemoLLM): which tool it calls, with what, and its final text.
  The token counts are illustrative, not measured.
- The tool results come from the real code where it can run without the network: the Terraform
  plan is the test fixture tests/fixtures/plan_ssh_drift.json (copied here) read by parse_drift,
  CloudTrail and the security group go through the real tools with recorded AWS answers, and
  record_finding validates like the MCP server does.
- Everything after that is the real program: the fixed risk rules, the evidence check, the
  account id masking, the SSE events and the page. Opening the PR and following it are
  simulated: nothing reaches GitHub and the PR has no link.
"""

import asyncio
import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sextant.findings import finding_from_tool, finding_to_dict
from sextant.terraform import drift_item_to_dict, drift_summary, parse_drift
from sextant.toolbox import ToolOutcome
from sextant.tools import cloudtrail, network

PLAN_FILE = Path(__file__).parent / "plan_ssh_drift.json"
DEMO_ACCOUNT_HINT = "9012"  # the fake account id of the fixture, 123456789012
REGION = "eu-north-1"

SG_ID = "sg-0abc123def4567890"
BUCKET = "sextant-demo-datos-123456789012"
SESSION = "04581448-a041-7078-6aca-533fc73c74ff"
ROLE_ARN = f"arn:aws:sts::123456789012:assumed-role/AccountFullAccessRole/{SESSION}"
SSH_EVENT = "5e175684-7800-44c3-8cbf-76f531f6b416"
TAG_EVENT = "9b2d7c1e-4f3a-4e8b-a6d5-2c1f0e9d8b7a"
LAST_COMMIT = "d4bb16419f1158ea92c79979b827bafd81d01c05"
GUARDRAIL = "guardrails/no-ssh-from-internet.yaml"
GUARDRAIL_CONTENT = (
    "id: no-ssh-from-internet\n"
    "kind: deny_security_group_ingress\n"
    "ports: [22]\n"
    'cidrs: ["0.0.0.0/0", "::/0"]\n'
    "message: No se permite abrir SSH (puerto 22) a Internet. Usa una IP concreta o un bastión.\n"
)
TITLES = {
    "check_drift": "Comprobar drift",
    "get_resource_events": "Buscar en CloudTrail",
    "get_security_group_usage": "Ver a qué está conectado",
    "read_terraform_file": "Leer código",
    "list_recent_commits": "Revisar historial de Git",
    "record_finding": "Registrar conclusión",
    "propose_fix": "Proponer arreglo",
}


# -- the recorded world ---------------------------------------------------------------------


def demo_plan() -> dict:
    """The fixture's plan (case 1, SSH open), plus case 3 of the design: the owner tag."""
    plan = json.loads(PLAN_FILE.read_text(encoding="utf-8"))
    tags_before = {"Name": "datos", "owner": "equipo-a"}
    plan["resource_drift"].append(
        {
            "address": "aws_s3_bucket.datos",
            "mode": "managed",
            "type": "aws_s3_bucket",
            "name": "datos",
            "change": {
                "actions": ["update"],
                "before": {"id": BUCKET, "tags": tags_before},
                "after": {"id": BUCKET, "tags": {**tags_before, "owner": "equipo-b"}},
            },
        }
    )
    return plan


def _raw_event(event_id: str, name: str, minutes_ago: int, console: bool) -> dict:
    """A LookupEvents entry as AWS returns it (an `aws login` session)."""
    detail = {
        "userIdentity": {"type": "AssumedRole", "arn": ROLE_ARN},
        "userAgent": "console.amazonaws.com" if console else "aws-cli/2.31.0",
        "sourceIPAddress": "203.0.113.24",
    }
    return {
        "EventId": event_id,
        "EventName": name,
        "ReadOnly": "false",
        "EventTime": datetime.now(UTC) - timedelta(minutes=minutes_ago),
        "Username": SESSION,
        "CloudTrailEvent": json.dumps(detail),
    }


class _RecordedCloudTrail:
    def lookup_events(self, **params: Any) -> dict:
        resource = params["LookupAttributes"][0]["AttributeValue"]
        if resource == SG_ID:
            return {"Events": [_raw_event(SSH_EVENT, "AuthorizeSecurityGroupIngress", 6, False)]}
        if resource == BUCKET:
            return {"Events": [_raw_event(TAG_EVENT, "PutBucketTagging", 9, True)]}
        return {"Events": []}


class _RecordedEc2:
    meta = SimpleNamespace(region_name=REGION)

    def describe_security_groups(self, **params: Any) -> dict:
        return {"SecurityGroups": [{"GroupId": gid} for gid in params["GroupIds"]]}

    def describe_network_interfaces(self, **params: Any) -> dict:
        return {"NetworkInterfaces": []}  # attached to nothing: latent risk


def _commits(path: str) -> dict:
    commits = [
        {
            "sha": LAST_COMMIT,
            "short_sha": LAST_COMMIT[:7],
            "message": "fix: harden CI gate, mask account id, scope SG writes",
            "author": "Javier Molero",
            "date": "2026-12-02T18:40:11Z",
        }
    ]
    last = commits[0]
    summary = f"Último cambio: {last['short_sha']} «{last['message']}»"
    return {"path": path, "commits": commits, "summary": summary}


def _proposal(arguments: dict) -> dict:
    lines = GUARDRAIL_CONTENT.splitlines()
    diff = "\n".join(
        ["--- /dev/null", f"+++ b/{GUARDRAIL}", f"@@ -0,0 +1,{len(lines)} @@"]
        + [f"+{line}" for line in lines]
    )
    return {
        "address": arguments["address"],
        "file_path": GUARDRAIL,
        "new_content": GUARDRAIL_CONTENT,
        "title": arguments["title"],
        "explanation": arguments["explanation"],
        "diff": diff + "\n",
        "base_blob_sha": None,
        "is_new_file": True,
        "summary": f"Propuesta: crear {GUARDRAIL}",
    }


class DemoToolBox:
    """Looks like ToolBox to the agent and the web app; answers from the recorded world."""

    def __init__(self) -> None:
        self._next_pr = 101

    def model_tools(self) -> list[dict]:
        return [
            {"name": name, "description": title, "input_schema": {"type": "object"}}
            for name, title in TITLES.items()
        ]

    def title(self, name: str) -> str:
        return TITLES.get(name, name)

    async def call(self, name: str, arguments: dict) -> ToolOutcome:
        try:
            data = self._answer(name, arguments)
        except (KeyError, ValueError) as exc:
            return ToolOutcome(ok=False, data=None, text=str(exc))
        return ToolOutcome(ok=True, data=data, text=json.dumps(data, ensure_ascii=False))

    def _answer(self, name: str, arguments: dict) -> dict:
        match name:
            case "check_drift":
                items = parse_drift(demo_plan())
                return {
                    "drift": [drift_item_to_dict(i) for i in items],
                    "count": len(items),
                    "summary": drift_summary(items),
                }
            case "get_resource_events":
                return cloudtrail.get_resource_events(
                    arguments["resource_id"], _RecordedCloudTrail(), 24
                )
            case "get_security_group_usage":
                return network.get_security_group_usage(arguments["group_id"], _RecordedEc2())
            case "list_recent_commits":
                return _commits(arguments["path"])
            case "read_terraform_file":
                path = arguments["path"]
                return {
                    "path": path,
                    "exists": False,
                    "content": None,
                    "summary": f"El fichero aún no existe: {path}",
                }
            case "propose_fix":
                return _proposal(arguments)
            case "record_finding":
                finding = finding_from_tool(arguments)
                summary = (
                    f"Conclusión: {finding.risk.value} · {finding.decision.value} · "
                    f"{finding.address}"
                )
                return {**finding_to_dict(finding), "summary": summary}
            case "open_pull_request":
                number, self._next_pr = self._next_pr, self._next_pr + 1
                return {"number": number, "url": None, "branch": f"sextant/demo-{number}"}
        raise KeyError(f"La herramienta «{name}» no está en la demostración")


# -- the recorded model ----------------------------------------------------------------------

_SSH_EXPLANATION = (
    "Alguien abrió a mano el puerto 22 (SSH) a todo Internet con la CLI, desde una sesión de "
    "aws login. El código no declara esa regla y el último commit de envs/demo es anterior al "
    "cambio. El grupo no está conectado a nada: el riesgo es latente, pero es un puerto "
    "sensible. El siguiente apply quitará la regla; propongo una protección en la CI para que "
    "no se repita."
)
_TAG_EXPLANATION = (
    "La etiqueta owner del bucket datos cambió de equipo-a a equipo-b desde la consola. No "
    "afecta a la seguridad ni al coste. No propongo cambios: el próximo apply la devolverá a "
    "su valor del código."
)
_FINAL_TEXT = (
    "He encontrado **2 diferencias** entre el código y AWS.\n"
    "- **Riesgo alto:** `aws_security_group.web` tiene el puerto 22 abierto a Internet. "
    "Propongo `guardrails/no-ssh-from-internet.yaml` para que la CI lo rechace.\n"
    "- **Riesgo bajo:** la etiqueta `owner` de `aws_s3_bucket.datos`. Solo informo."
)
SCRIPT: list[tuple[str, dict] | str] = [
    ("check_drift", {}),
    ("get_resource_events", {"resource_id": SG_ID}),
    ("get_security_group_usage", {"group_id": SG_ID}),
    ("list_recent_commits", {"path": "envs/demo"}),
    ("read_terraform_file", {"path": GUARDRAIL}),
    (
        "propose_fix",
        {
            "address": "aws_security_group.web",
            "file_path": GUARDRAIL,
            "new_content": GUARDRAIL_CONTENT,
            "title": "Rechazar SSH abierto a Internet",
            "explanation": "Una protección en la CI: ningún grupo puede abrir el 22 a Internet.",
        },
    ),
    (
        "record_finding",
        {
            "address": "aws_security_group.web",
            "attribute": "ingress",
            "before": "[]",
            "after": "TCP 22 desde 0.0.0.0/0 («sextant demo: SSH abierto»)",
            "risk": "alto",
            "decision": "revertir",
            "explanation": _SSH_EXPLANATION,
            "evidence": [
                {
                    "tool": "get_resource_events",
                    "detail": "AuthorizeSecurityGroupIngress desde la CLI",
                    "ref": SSH_EVENT,
                },
                {
                    "tool": "get_security_group_usage",
                    "detail": "Sin interfaces de red: riesgo latente",
                    "ref": SG_ID,
                },
                {
                    "tool": "list_recent_commits",
                    "detail": "Último commit de envs/demo, anterior al cambio",
                    "ref": LAST_COMMIT,
                },
            ],
        },
    ),
    ("get_resource_events", {"resource_id": BUCKET}),
    (
        "record_finding",
        {
            "address": "aws_s3_bucket.datos",
            "attribute": "tags.owner",
            "before": "equipo-a",
            "after": "equipo-b",
            "risk": "bajo",
            "decision": "informar",
            "explanation": _TAG_EXPLANATION,
            "evidence": [
                {
                    "tool": "get_resource_events",
                    "detail": "PutBucketTagging desde la consola",
                    "ref": TAG_EVENT,
                }
            ],
        },
    ),
    _FINAL_TEXT,
]


def _usage(turn: int, final: bool) -> SimpleNamespace:
    """Illustrative token counts, shaped like a real cached agent loop: the system prompt and
    the tools are written to the cache once, then read back on every turn."""
    return SimpleNamespace(
        input_tokens=350 + 40 * turn,
        output_tokens=420 if final else 180 + 15 * turn,
        cache_creation_input_tokens=8200 if turn == 0 else 600,
        cache_read_input_tokens=0 if turn == 0 else 8200 + 600 * (turn - 1),
    )


class DemoLLM:
    """Looks like AsyncAnthropic for the one call the agent makes; replays SCRIPT."""

    def __init__(self, model: str, pace: float = 0.6) -> None:
        self.model = model
        self.pace = pace
        self._turn = 0
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    async def close(self) -> None:
        return None

    async def _create(self, **_request: Any) -> SimpleNamespace:
        if self.pace:
            await asyncio.sleep(self.pace)
        turn, self._turn = self._turn, self._turn + 1
        step = SCRIPT[min(turn, len(SCRIPT) - 1)]
        final = isinstance(step, str)
        if final:
            content = [SimpleNamespace(type="text", text=step)]
            stop = "end_turn"
        else:
            name, arguments = step
            call = SimpleNamespace(
                type="tool_use", id=f"toolu_demo_{turn}", name=name, input=copy.deepcopy(arguments)
            )
            content = [call]
            stop = "tool_use"
        return SimpleNamespace(
            content=content,
            stop_reason=stop,
            stop_details=None,
            model=self.model,
            usage=_usage(turn, final),
        )


# -- the simulated follow-up -----------------------------------------------------------------


class DemoFollow:
    """The three checks of the follow-up: the PR is merged on the second look, the CI applies
    it and the drift is gone. Nothing reaches GitHub or Terraform."""

    def __init__(self) -> None:
        self._looks: dict[int, int] = {}

    def get_pr(self, number: int) -> dict:
        self._looks[number] = self._looks.get(number, 0) + 1
        merged = self._looks[number] > 1
        return {
            "number": number,
            "merged": merged,
            "state": "closed" if merged else "open",
            "merge_commit_sha": "eec2fea0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6" if merged else None,
        }

    def get_runs(self, sha: str) -> list[dict]:
        return [{"name": "apply", "id": 1, "status": "completed", "conclusion": "success"}]

    def get_drift_addresses(self) -> set[str]:
        return set()
