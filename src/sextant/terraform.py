"""Read infrastructure drift from a Terraform refresh-only plan (never applies anything)."""

import json
import os
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sextant.config import DEMO_DIR, Settings
from sextant.display import plural

HIDDEN = "(oculto)"
AUTH_MARKERS = (
    "AccessDenied",
    "ExpiredToken",
    "NoCredentialProviders",
    "failed to get shared config profile",
    "failed to load assume role",  # e.g. source_profile is an `aws login` profile
)

COMMAND_TIMEOUT_SECONDS = 600
# Never handed to the child processes: Terraform's Go SDK prefers static AWS keys over
# AWS_PROFILE (the agent must stay on its read-only profile), and git/terraform need no more.
SCRUBBED_ENV = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "ANTHROPIC_API_KEY",
    "GITHUB_TOKEN",
)

# (command, working directory, extra environment) -> (exit code, stdout, stderr)
Runner = Callable[[list[str], Path, Mapping[str, str]], tuple[int, str, str]]


@dataclass(frozen=True)
class AttributeChange:
    attribute: str
    before: Any
    after: Any


@dataclass(frozen=True)
class DriftItem:
    address: str
    type: str
    name: str
    action: str  # "update" or "delete"
    changes: list[AttributeChange]
    resource_id: str | None = None  # the real id in AWS (sg-…, bucket name), when the plan has it


class DriftCheckError(Exception):
    """The drift check could not run; the message is in Spanish and meant for the user."""


def subprocess_runner(cmd: list[str], cwd: Path, env: Mapping[str, str]) -> tuple[int, str, str]:
    """Real runner: runs `cmd` in `cwd` with `env` merged over the current environment.

    No stdin (the MCP server's stdin is its JSON-RPC pipe), a time limit, UTF-8 output and
    none of the secrets in SCRUBBED_ENV.
    """
    child_env = {k: v for k, v in {**os.environ, **env}.items() if k not in SCRUBBED_ENV}
    try:
        result = subprocess.run(
            cmd,
            cwd=cwd,
            env=child_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        what = " ".join(cmd[:3])
        minutes = COMMAND_TIMEOUT_SECONDS // 60
        raise DriftCheckError(
            f"«{what}» ha tardado más de {minutes} minutos y lo he cancelado. "
            "Revisa la red, la sesión de AWS y el bloqueo del estado."
        ) from exc
    except OSError as exc:
        raise DriftCheckError(
            f"No encuentro el programa «{cmd[0]}» o no puedo ejecutarlo: "
            "instálalo o añade su carpeta al PATH."
        ) from exc
    return result.returncode, result.stdout, result.stderr


def _is_sensitive(marker: Any) -> bool:
    """True when a *_sensitive marker is true, or has a true anywhere inside."""
    if isinstance(marker, bool):
        return marker
    if isinstance(marker, dict):
        return any(_is_sensitive(v) for v in marker.values())
    if isinstance(marker, list):
        return any(_is_sensitive(v) for v in marker)
    return False


def _marker(sensitive: Any, key: str) -> Any:
    # A bare `true` means the whole object is sensitive.
    if sensitive is True:
        return True
    if isinstance(sensitive, dict):
        return sensitive.get(key)
    return None


def _resource_id(before: dict, after: dict | None) -> str | None:
    for state in (before, after or {}):
        value = state.get("id") if isinstance(state, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def parse_drift(plan: dict) -> list[DriftItem]:
    """Turn the `resource_drift` section of a `terraform show -json` plan into DriftItems."""
    items: list[DriftItem] = []
    for resource in plan.get("resource_drift", []):
        change = resource.get("change", {})
        before = change.get("before") or {}
        after = change.get("after")
        changes: list[AttributeChange] = []
        if after is None:
            action = "delete"
        else:
            action = "update"
            for key in sorted(set(before) | set(after)):
                old, new = before.get(key), after.get(key)
                if old == new:
                    continue
                hidden = _is_sensitive(
                    _marker(change.get("before_sensitive"), key)
                ) or _is_sensitive(_marker(change.get("after_sensitive"), key))
                if hidden:
                    old, new = HIDDEN, HIDDEN
                changes.append(AttributeChange(attribute=key, before=old, after=new))
        items.append(
            DriftItem(
                address=resource["address"],
                type=resource["type"],
                name=resource["name"],
                action=action,
                changes=changes,
                resource_id=_resource_id(before, after),
            )
        )
    return items


def _failure(settings: Settings, what: str, stderr: str) -> DriftCheckError:
    """Spanish error for a failed step: names the profile on auth problems, else the step."""
    if any(marker in stderr for marker in AUTH_MARKERS):
        return DriftCheckError(
            f"No puedo usar el perfil de AWS «{settings.aws_profile}»: "
            "revisa ~/.aws/config y que la sesión no haya caducado"
        )
    tail = "\n".join(stderr.strip().splitlines()[-5:])
    return DriftCheckError(f"{what} ha fallado: {tail}")


def _run_checked(
    settings: Settings, runner: Runner, cmd: list[str], cwd: Path, env: Mapping[str, str], what: str
) -> str:
    code, out, err = runner(cmd, cwd, env)
    if code != 0:
        raise _failure(settings, what, err)
    return out


def run_drift_check(settings: Settings, runner: Runner = subprocess_runner) -> list[DriftItem]:
    """Pull sextant-infra, run a read-only refresh-only plan and return the drift found."""
    infra = settings.infra_dir
    if infra is None:
        raise DriftCheckError("Falta INFRA_DIR en .env: la carpeta local de sextant-infra")
    env = {"AWS_PROFILE": settings.aws_profile, "AWS_REGION": settings.aws_region}
    tf = ["terraform", f"-chdir={DEMO_DIR}"]

    branch = _run_checked(
        settings,
        runner,
        ["git", "-C", str(infra), "rev-parse", "--abbrev-ref", "HEAD"],
        infra,
        env,
        "git rev-parse",
    ).strip()
    if branch != settings.infra_branch:
        raise DriftCheckError(
            f"INFRA_DIR está en la rama «{branch}» y sextant compara con «{settings.infra_branch}». "
            f"Ejecuta `git switch {settings.infra_branch}` en esa carpeta "
            "(o cambia INFRA_BRANCH en .env)."
        )
    init = [*tf, "init", "-input=false"]
    if settings.tf_state_bucket:
        init.append(f"-backend-config=bucket={settings.tf_state_bucket}")

    _run_checked(
        settings, runner, ["git", "-C", str(infra), "pull", "--ff-only"], infra, env, "git pull"
    )
    _run_checked(settings, runner, init, infra, env, "terraform init")

    with tempfile.TemporaryDirectory() as tmp:
        plan_file = str(Path(tmp) / "drift.tfplan")
        code, _, err = runner(
            [
                *tf,
                "plan",
                "-refresh-only",
                "-lock=false",
                "-input=false",
                "-detailed-exitcode",
                f"-out={plan_file}",
            ],
            infra,
            env,
        )
        if code == 0:
            return []
        if code != 2:
            raise _failure(settings, "terraform plan", err)
        out = _run_checked(
            settings, runner, [*tf, "show", "-json", plan_file], infra, env, "terraform show"
        )
    try:
        plan = json.loads(out)
    except json.JSONDecodeError as exc:
        raise DriftCheckError("terraform show no ha devuelto un JSON válido") from exc
    return parse_drift(plan)


def drift_summary(items: list[DriftItem]) -> str:
    """One line for the steps panel: how many resources differ, and which."""
    if not items:
        return "Sin diferencias entre el código y AWS"
    addresses = ", ".join(i.address for i in items)
    return f"{plural(len(items), 'recurso distinto', 'recursos distintos')}: {addresses}"


def drift_item_to_dict(item: DriftItem) -> dict:
    """JSON-friendly form of a DriftItem, for tool output."""
    return {
        "address": item.address,
        "type": item.type,
        "name": item.name,
        "action": item.action,
        "resource_id": item.resource_id,
        "changes": [
            {"attribute": c.attribute, "before": c.before, "after": c.after} for c in item.changes
        ],
    }
