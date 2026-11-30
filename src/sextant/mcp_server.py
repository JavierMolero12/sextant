"""MCP server that exposes the agent's tools. Run it with: python -m sextant.mcp_server

The agent starts this as a subprocess and talks to it over stdio. Any MCP client
(Claude Code, the MCP Inspector) can use the same tools.
"""

import functools
import logging
from collections.abc import Callable
from typing import Any, Literal, TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from sextant.aws import AwsClients, AwsUnavailable, aws_clients, guard_aws
from sextant.config import Settings, load_settings
from sextant.findings import Decision, Risk, finding_from_tool, finding_to_dict
from sextant.github import GitHubClient, GitHubError
from sextant.terraform import (
    DriftCheckError,
    Runner,
    drift_item_to_dict,
    run_drift_check,
    subprocess_runner,
)
from sextant.tools import cloudtrail, infra, network

READ_ONLY = ToolAnnotations(read_only_hint=True)
OPENS_PR = ToolAnnotations(read_only_hint=False, destructive_hint=False)

RiskValue = Literal[tuple(r.value for r in Risk)]
DecisionValue = Literal[tuple(d.value for d in Decision)]
Result = dict[str, Any]


class EvidenceItem(TypedDict):
    tool: str
    detail: str
    ref: str


def guarded(call: Callable[[], Result]) -> Result:
    """Run a tool; failures we expect reach the model as a Spanish error message."""
    try:
        return call()
    except NotImplementedError as exc:
        raise ToolError(f"Esta herramienta aún no está implementada: {exc}") from exc
    except (DriftCheckError, AwsUnavailable, GitHubError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    except OSError as exc:
        # Typically a program (terraform, git) that is not installed or not on PATH.
        program = exc.filename if isinstance(exc, FileNotFoundError) and exc.filename else None
        if program:
            raise ToolError(
                f"No se encuentra el programa: {program}. ¿Está instalado y en el PATH?"
            ) from exc
        raise ToolError(f"No puedo ejecutar un programa o leer un fichero: {exc}") from exc


def build_server(
    settings: Settings | None = None,
    aws_factory: Callable[[], AwsClients] | None = None,
    github_factory: Callable[[], GitHubClient] | None = None,
    runner: Runner | None = None,
) -> MCPServer:
    settings = settings or load_settings()
    # Built on first use, so the server starts even without AWS credentials. The guard turns a
    # missing profile (raised while building the session) into AwsUnavailable.
    aws = aws_factory or functools.cache(lambda: guard_aws(lambda: aws_clients(settings)))
    github = github_factory or functools.cache(
        lambda: GitHubClient(settings.infra_repo, settings.github_token)
    )
    drift_runner = runner or subprocess_runner
    server = MCPServer("sextant")

    # -- AWS and Terraform ----------------------------------------------------------------------
    @server.tool(title="Comprobar drift", annotations=READ_ONLY)
    def check_drift() -> Result:
        """Compare the Terraform code with what really exists in AWS (read-only refresh-only plan).
        Returns every resource whose real attributes differ from the code. Start here."""

        def run() -> Result:
            items = run_drift_check(settings, drift_runner)
            if items:
                addresses = ", ".join(i.address for i in items)
                summary = f"{len(items)} recursos distintos: {addresses}"
            else:
                summary = "Sin diferencias entre el código y AWS"
            return {
                "drift": [drift_item_to_dict(i) for i in items],
                "count": len(items),
                "summary": summary,
            }

        return guarded(run)

    @server.tool(title="Buscar en CloudTrail", annotations=READ_ONLY)
    def get_resource_events(resource_id: str, hours: int | None = None) -> Result:
        """Recent changes (write events) to one AWS resource from CloudTrail: who changed it,
        when, and whether from the console or the CLI. Default window: the configured lookback."""

        def run() -> Result:
            window = hours if hours is not None else settings.lookback_hours
            if window < 1:
                raise ValueError("El número de horas debe ser al menos 1")
            return cloudtrail.get_resource_events(resource_id, aws().cloudtrail, window)

        return guarded(run)

    @server.tool(title="Ver a qué está conectado", annotations=READ_ONLY)
    def get_security_group_usage(group_id: str) -> Result:
        """What a security group is attached to (network interfaces) and how exposed that makes
        it: unused (latent), internal, or with a public IP (immediate)."""
        return guarded(lambda: network.get_security_group_usage(group_id, aws().ec2))

    # -- infrastructure code --------------------------------------------------------------------
    @server.tool(title="Leer código", annotations=READ_ONLY)
    def read_terraform_file(path: str) -> Result:
        """Current content of a file of the sextant-infra repository, for example
        envs/demo/main.tf. Read it before proposing a fix."""
        return guarded(lambda: infra.read_terraform_file(path, github()))

    @server.tool(title="Revisar historial de Git", annotations=READ_ONLY)
    def list_recent_commits(path: str) -> Result:
        """Recent sextant-infra commits that touched a path. Tells whether the code changed
        recently, which helps decide if the drift is a deliberate change."""
        return guarded(lambda: infra.list_recent_commits(path, github()))

    # -- the conclusion -------------------------------------------------------------------------
    @server.tool(title="Registrar conclusión", annotations=READ_ONLY)
    def record_finding(
        address: str,
        attribute: str,
        before: str,
        after: str,
        risk: RiskValue,
        decision: DecisionValue,
        explanation: str,
        evidence: list[EvidenceItem],
    ) -> Result:
        """Record your conclusion for ONE drifted attribute: risk, decision, a Spanish
        explanation and the evidence (tool, detail and ref taken from a tool result). It stores
        nothing by itself: it validates the finding so the program can check it."""

        def run() -> Result:
            finding = finding_from_tool(
                {
                    "address": address,
                    "attribute": attribute,
                    "before": before,
                    "after": after,
                    "risk": risk,
                    "decision": decision,
                    "explanation": explanation,
                    "evidence": evidence,
                }
            )
            summary = f"Conclusión: {finding.risk.value} · {finding.decision.value} · {address}"
            return {**finding_to_dict(finding), "summary": summary}

        return guarded(run)

    # -- fixes ----------------------------------------------------------------------------------
    @server.tool(title="Proponer arreglo", annotations=READ_ONLY)
    def propose_fix(
        address: str, file_path: str, new_content: str, title: str, explanation: str
    ) -> Result:
        """Prepare a fix for ONE file under envs/demo/ or guardrails/. Pass the COMPLETE new
        content, a short title and the explanation in Spanish. It applies nothing: it returns a
        diff for a person to review, and only that person can open the pull request."""
        return guarded(
            lambda: infra.propose_fix(
                address,
                file_path,
                new_content,
                title,
                explanation,
                github(),
                fmt=infra.terraform_fmt,
                base=settings.infra_branch,
            )
        )

    @server.tool(title="Consultar Pull Request", annotations=READ_ONLY)
    def get_pull_request(number: int) -> Result:
        """State of a sextant-infra pull request: open, merged or closed."""

        def run() -> Result:
            pr = github().get_pull_request(number)
            state = "fusionado" if pr["merged"] else {"open": "abierto"}.get(pr["state"], "cerrado")
            return {**pr, "summary": f"PR #{pr['number']} · {state}"}

        return guarded(run)

    # -- the only write -------------------------------------------------------------------------
    @server.tool(title="Abrir Pull Request", annotations=OPENS_PR)
    def open_pull_request(
        file_path: str,
        new_content: str,
        title: str,
        explanation: str,
        base_blob_sha: str | None = None,
    ) -> Result:
        """Open the pull request for a proposal made with propose_fix. The web app calls this
        after a person presses the button; the agent's model is never given this tool."""
        if not settings.github_token:
            raise ToolError("Falta GITHUB_TOKEN en el fichero .env")
        return guarded(
            lambda: infra.open_pull_request(
                file_path,
                new_content,
                title,
                explanation,
                base_blob_sha,
                github(),
                base=settings.infra_branch,
            )
        )

    return server


def main() -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one INFO line per request is noise
    build_server().run()


if __name__ == "__main__":
    main()
