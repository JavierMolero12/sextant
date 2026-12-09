"""Break and restore the demo (case 1: SSH open to the world on the web security group).

    python scripts/demo.py break ssh    # opens SSH to 0.0.0.0/0 (uses the admin profile)
    python scripts/demo.py restore      # brings the infra repo back to the demo baseline

Breaking uses the admin profile on purpose: the agent's own profile is read-only and must stay so.
Restoring goes through Git (a pull request that CI applies), never straight to AWS.
"""

import argparse
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

from sextant.aws import AwsUnavailable, guard_aws
from sextant.config import DEMO_DIR, load_settings
from sextant.terraform import Runner, subprocess_runner

POLL_SECONDS = 20
CLOCK_MARGIN = timedelta(seconds=60)
EVENT_NAME = "AuthorizeSecurityGroupIngress"
OUTPUT_NAME = "web_security_group_id"
BASELINE_TAG = "demo-baseline"
RESTORE_PATHS = ["envs/demo", "guardrails"]
RULE_DESCRIPTION = "sextant demo: SSH abierto"


class DemoError(Exception):
    """A step of the demo failed; the message is in Spanish and meant for the user."""


def _authorize_ssh(ec2_admin: Any, group_id: str) -> bool:
    """Open TCP 22 to the world. False when the rule was already there."""
    try:
        ec2_admin.authorize_security_group_ingress(
            GroupId=group_id,
            IpPermissions=[
                {
                    "IpProtocol": "tcp",
                    "FromPort": 22,
                    "ToPort": 22,
                    "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": RULE_DESCRIPTION}],
                }
            ],
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "InvalidPermission.Duplicate":
            return False
        raise
    return True


def _find_event(cloudtrail: Any, group_id: str, since: datetime, until: datetime) -> str | None:
    response = guard_aws(
        lambda: cloudtrail.lookup_events(
            LookupAttributes=[{"AttributeKey": "ResourceName", "AttributeValue": group_id}],
            StartTime=since - timedelta(minutes=1),
            EndTime=until + timedelta(minutes=1),
            MaxResults=50,
        )
    )
    for event in response.get("Events", []):
        if event.get("EventName") == EVENT_NAME and event["EventTime"] >= since:
            return event["EventId"]
    return None


def break_ssh(
    ec2_admin: Any,
    cloudtrail: Any,
    group_id: str,
    now: Callable[[], datetime],
    sleep: Callable[[float], None],
    timeout_seconds: int = 900,
) -> str:
    """Open SSH to the world, then wait for CloudTrail to show it.

    Returns the event id, or "" when CloudTrail has not shown it after `timeout_seconds`.
    """
    started = now()
    # CloudTrail times have one-second resolution and the PC clock may run ahead of AWS's.
    since = started.replace(microsecond=0) - CLOCK_MARGIN
    created = guard_aws(lambda: _authorize_ssh(ec2_admin, group_id))
    if created:
        print(f"SSH (puerto 22, 0.0.0.0/0) abierto en {group_id}.")
    else:
        print(f"La regla SSH ya existía en {group_id}; espero igualmente el evento de CloudTrail.")
    print("Esperando a CloudTrail (suele tardar unos 5-15 min)...")

    while True:
        current = now()
        try:
            event_id = _find_event(cloudtrail, group_id, since, current)
        except AwsUnavailable as exc:
            raise AwsUnavailable(
                f"La regla SSH ya está abierta en {group_id}, pero no pude consultar CloudTrail: {exc}"
            ) from exc
        if event_id:
            minutes = (current - started).total_seconds() / 60
            print(f"Listo: CloudTrail ya muestra el cambio (tardó {minutes:.1f} min)")
            return event_id
        if (current - started).total_seconds() >= timeout_seconds:
            print("CloudTrail aún no lo muestra; espera un poco antes de escanear")
            return ""
        sleep(POLL_SECONDS)


def _git(run: Runner, infra_dir: Path, cmd: list[str], what: str) -> str:
    code, out, err = run(cmd, infra_dir, {})
    if code != 0:
        tail = "\n".join(err.strip().splitlines()[-5:])
        raise DemoError(f"{what} ha fallado: {tail}")
    return out


def restore(
    infra_dir: Path,
    run: Runner,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:
    """Bring envs/demo and guardrails back to the baseline tag, via a PR or an apply run.

    Returns the PR URL, or "apply lanzado" when the code already matches the baseline.
    Always ends on main.
    """
    branch = f"sextant/restore-{now().strftime('%Y%m%d-%H%M%S')}"
    try:
        _git(run, infra_dir, ["git", "fetch"], "git fetch")
        _git(run, infra_dir, ["git", "switch", "-c", branch, "origin/main"], "git switch")
        _git(
            run,
            infra_dir,
            [
                "git",
                "restore",
                f"--source={BASELINE_TAG}",
                "--staged",
                "--worktree",
                *RESTORE_PATHS,
            ],
            "git restore",
        )
        code, _, err = run(["git", "diff", "--cached", "--quiet"], infra_dir, {})
        if code == 0:
            # The code already is the baseline; only AWS is out of line, so run the apply again.
            _git(run, infra_dir, ["git", "switch", "main"], "git switch main")
            run(["git", "branch", "-D", branch], infra_dir, {})
            _git(
                run,
                infra_dir,
                ["gh", "workflow", "run", "apply.yml", "--ref", "main"],
                "gh workflow run",
            )
            return "apply lanzado"
        if code != 1:
            raise DemoError(f"git diff ha fallado: {err.strip()}")

        _git(run, infra_dir, ["git", "commit", "-m", "chore: restore demo baseline"], "git commit")
        _git(run, infra_dir, ["git", "push", "-u", "origin", "HEAD"], "git push")
        out = _git(
            run,
            infra_dir,
            [
                "gh",
                "pr",
                "create",
                "--base",
                "main",
                "--head",
                branch,
                "--title",
                "chore: restore demo baseline",
                "--body",
                "Restaura envs/demo y guardrails a la línea base de la demo.",
            ],
            "gh pr create",
        )
        lines = out.strip().splitlines()
        return lines[-1].strip() if lines else ""
    finally:
        # Never leave the checkout on the restore branch (harmless when already on main).
        code, _, _ = run(["git", "switch", "main"], infra_dir, {})
        if code != 0:
            print(
                f"Aviso: no he podido volver a main; sigues en la rama {branch}. "
                "Ejecuta `git switch main` en sextant-infra.",
                file=sys.stderr,
            )


def _group_id(infra_dir: Path, readonly_env: dict[str, str]) -> str:
    code, out, err = subprocess_runner(
        ["terraform", f"-chdir={DEMO_DIR}", "output", "-raw", OUTPUT_NAME], infra_dir, readonly_env
    )
    value = out.strip()
    if code != 0 or not value.startswith("sg-"):
        tail = "\n".join(err.strip().splitlines()[-3:])
        raise DemoError(f"No puedo leer la salida {OUTPUT_NAME} de Terraform: {tail}")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rompe y restaura la demo de sextant.")
    sub = parser.add_subparsers(dest="command", required=True)
    break_parser = sub.add_parser("break", help="provoca el caso 1")
    break_parser.add_argument("what", choices=["ssh"])
    sub.add_parser("restore", help="devuelve la infra a la línea base")
    args = parser.parse_args(argv)

    settings = load_settings()
    if settings.infra_dir is None:
        print("Falta INFRA_DIR en .env: la carpeta local de sextant-infra", file=sys.stderr)
        return 1
    try:
        if args.command == "break":
            readonly_env = {"AWS_PROFILE": settings.aws_profile, "AWS_REGION": settings.aws_region}
            group_id = _group_id(settings.infra_dir, readonly_env)
            region = settings.aws_region
            admin = boto3.Session(profile_name=settings.admin_profile, region_name=region)
            readonly = boto3.Session(profile_name=settings.aws_profile, region_name=region)
            break_ssh(
                admin.client("ec2"),
                readonly.client("cloudtrail"),
                group_id,
                lambda: datetime.now(UTC),
                time.sleep,
            )
        else:
            result = restore(settings.infra_dir, subprocess_runner)
            if result == "apply lanzado":
                print(result)
            else:
                print(f"PR abierto: {result}")
                print("Fusiónalo y la CI aplicará la restauración.")
    except (DemoError, AwsUnavailable) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except OSError as exc:
        program = exc.filename or "un programa externo"
        print(
            f"No encuentro el programa «{program}»: instálalo y comprueba que está en el PATH",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
