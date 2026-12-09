"""After the fix PR is opened: follow it until the drift is gone.

Stages, in order: waiting_merge -> merged -> applied -> resolved.
Or it ends early: closed, apply_failed, timeout.

A green CI "apply" is not enough to call the drift resolved, so after it the drift check runs
again and the resource address must be gone from it.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from sextant.github import GitHubError
from sextant.terraform import DriftCheckError

APPLY_WORKFLOW = "apply"

# Blips (network, GitHub, a busy terraform): try again next round instead of giving up.
TRANSIENT_ERRORS = (GitHubError, DriftCheckError, OSError, httpx.HTTPError)


@dataclass(frozen=True)
class FollowUpdate:
    stage: str
    message: str
    done: bool


def _apply_run(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest run of the apply workflow (runs are already filtered by the merge sha)."""
    applies = [r for r in runs if r.get("name") == APPLY_WORKFLOW]
    return max(applies, key=lambda r: r.get("id", 0)) if applies else None


async def watch_fix(
    pr_number: int,
    address: str,
    get_pr: Callable[[int], dict[str, Any]],
    get_runs: Callable[[str], list[dict[str, Any]]],
    get_drift_addresses: Callable[[], set[str]],
    poll_seconds: float = 10.0,
    timeout_seconds: float = 900.0,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> AsyncIterator[FollowUpdate]:
    """Poll GitHub and Terraform, and announce each stage once, when it is reached.

    The checks are ordinary blocking functions (HTTP calls, a terraform subprocess), so they
    run in a worker thread and the web server keeps answering in the meantime.
    """
    started = clock()
    reached: set[str] = set()
    last_error: str | None = None
    while True:
        try:
            pr = await asyncio.to_thread(get_pr, pr_number)
            if pr["merged"]:
                if "merged" not in reached:
                    reached.add("merged")
                    message = (
                        f"PR #{pr_number} fusionado. Esperando a que la CI ejecute terraform apply…"
                    )
                    yield FollowUpdate("merged", message, False)
                sha = pr["merge_commit_sha"]
                if "applied" not in reached:
                    runs = await asyncio.to_thread(get_runs, sha)
                    run = _apply_run(runs)
                    # A run cancelled by a newer one (concurrency: apply) is not the end: the
                    # newer run applies this commit too, so keep polling until the timeout.
                    if run and run["status"] == "completed" and run["conclusion"] != "cancelled":
                        if run["conclusion"] == "success":
                            reached.add("applied")
                            message = f"La CI ha aplicado el commit {sha[:7]}."
                            yield FollowUpdate("applied", message, False)
                        else:
                            message = (
                                f"La CI ha fallado al aplicar: {run['url']}. AWS no ha cambiado."
                            )
                            yield FollowUpdate("apply_failed", message, True)
                            return
                if "applied" in reached:
                    addresses = await asyncio.to_thread(get_drift_addresses)
                    if address not in addresses:
                        message = f"Resuelto. AWS vuelve a coincidir con el código en {address}."
                        yield FollowUpdate("resolved", message, True)
                        return
            elif pr["state"] == "closed":
                message = f"Has cerrado el PR #{pr_number} sin fusionarlo. No se ha aplicado nada."
                yield FollowUpdate("closed", message, True)
                return
            elif "waiting_merge" not in reached:
                reached.add("waiting_merge")
                message = f"Esperando a que revises y fusiones el PR #{pr_number} en GitHub."
                yield FollowUpdate("waiting_merge", message, False)
            last_error = None
        except TRANSIENT_ERRORS as exc:
            last_error = str(exc)

        if clock() - started >= timeout_seconds:
            minutes = f"{timeout_seconds / 60:g}"
            message = (
                f"Han pasado {minutes} minutos sin resolverse. Revisa la CI y vuelve a escanear."
            )
            if last_error:
                message += f" Último error: {last_error}"
            yield FollowUpdate("timeout", message, True)
            return
        await sleep(poll_seconds)
