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

HIDDEN = "(oculto)"
AUTH_MARKERS = (
    "AccessDenied",
    "ExpiredToken",
    "NoCredentialProviders",
    "failed to get shared config profile",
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
    """Real runner: runs `cmd` in `cwd` with `env` merged over the current environment."""
    result = subprocess.run(
        cmd, cwd=cwd, env={**os.environ, **env}, capture_output=True, text=True, check=False
    )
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
                hidden = _is_sensitive(_marker(change.get("before_sensitive"), key)) or _is_sensitive(
                    _marker(change.get("after_sensitive"), key)
                )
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

    _run_checked(settings, runner, ["git", "-C", str(infra), "pull", "--ff-only"], infra, env, "git pull")
    _run_checked(settings, runner, [*tf, "init", "-input=false"], infra, env, "terraform init")

    with tempfile.TemporaryDirectory() as tmp:
        plan_file = str(Path(tmp) / "drift.tfplan")
        code, _, err = runner(
            [*tf, "plan", "-refresh-only", "-lock=false", "-input=false", "-detailed-exitcode",
             f"-out={plan_file}"],
            infra,
            env,
        )
        if code == 0:
            return []
        if code != 2:
            raise _failure(settings, "terraform plan", err)
        out = _run_checked(settings, runner, [*tf, "show", "-json", plan_file], infra, env, "terraform show")
    try:
        plan = json.loads(out)
    except json.JSONDecodeError as exc:
        raise DriftCheckError("terraform show no ha devuelto un JSON válido") from exc
    return parse_drift(plan)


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
