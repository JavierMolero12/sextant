"""Settings and fixed facts about the sextant-infra repository."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

# The only folders of sextant-infra the agent may propose changes to.
WRITABLE_PREFIXES = ("envs/demo/", "guardrails/")
# The Terraform root where plans run, relative to the infra repo.
DEMO_DIR = "envs/demo"


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str | None
    github_token: str | None
    model: str = "claude-sonnet-5-5"
    max_steps: int = 20
    infra_repo: str = "JavierMolero12/sextant-infra"
    infra_branch: str = "main"
    # Local copy of sextant-infra, where Terraform runs.
    infra_dir: Path | None = None
    aws_profile: str = "sextant-readonly"
    admin_profile: str = "sextant-admin"
    aws_region: str = "eu-north-1"
    lookback_hours: int = 24
    # Terraform state bucket for `terraform init -backend-config=bucket=...` (partial backend).
    tf_state_bucket: str | None = None
    # Replay a recorded scan: no AWS, GitHub or Anthropic (see sextant.demo).
    demo: bool = False


def _secret(value: str | None) -> str | None:
    """An empty or blank secret is the same as a missing one."""
    if value is None or not value.strip():
        return None
    return value.strip()


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "si", "sí", "on"}


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build Settings from `env`, or from .env + the real environment when env is None."""
    if env is None:
        # Looks for .env starting from the current folder (run commands from the project root).
        load_dotenv(find_dotenv(usecwd=True))
        env = os.environ

    defaults = Settings(anthropic_api_key=None, github_token=None)
    infra_dir = env.get("INFRA_DIR")
    return Settings(
        anthropic_api_key=_secret(env.get("ANTHROPIC_API_KEY")),
        github_token=_secret(env.get("GITHUB_TOKEN")),
        model=env.get("SEXTANT_MODEL") or defaults.model,
        max_steps=int(env.get("SEXTANT_MAX_STEPS") or defaults.max_steps),
        infra_repo=env.get("INFRA_REPO") or defaults.infra_repo,
        infra_branch=env.get("INFRA_BRANCH") or defaults.infra_branch,
        infra_dir=Path(infra_dir) if infra_dir and infra_dir.strip() else None,
        aws_profile=env.get("SEXTANT_AWS_PROFILE") or defaults.aws_profile,
        admin_profile=env.get("SEXTANT_ADMIN_PROFILE") or defaults.admin_profile,
        aws_region=env.get("SEXTANT_AWS_REGION") or defaults.aws_region,
        lookback_hours=int(env.get("SEXTANT_LOOKBACK_HOURS") or defaults.lookback_hours),
        tf_state_bucket=_secret(env.get("TF_STATE_BUCKET")),
        demo=_flag(env.get("SEXTANT_DEMO")),
    )
