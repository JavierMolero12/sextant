import httpx

from sextant.followup import FollowUpdate, watch_fix
from sextant.github import GitHubError
from sextant.terraform import DriftCheckError

SHA = "9f8e7d6c5b4a39281706f5e4d3c2b1a098765432"
ADDRESS = "aws_security_group.web"
OPEN = {"number": 7, "state": "open", "merged": False, "merge_commit_sha": None}
CLOSED = {"number": 7, "state": "closed", "merged": False, "merge_commit_sha": None}
MERGED = {"number": 7, "state": "closed", "merged": True, "merge_commit_sha": SHA}


def run(name="apply", status="completed", conclusion="success", url="https://gh/run/1"):
    return {"id": 1, "name": name, "status": status, "conclusion": conclusion, "url": url}


def phases(*values):
    """A fake check: each call returns the next value, then keeps returning the last one."""
    remaining = list(values)

    def check(*_args):
        value = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        if isinstance(value, Exception):
            raise value
        return value

    return check


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


async def watch(get_pr, get_runs, get_drift) -> tuple[list[FollowUpdate], FakeClock]:
    clock = FakeClock()
    updates = [
        update
        async for update in watch_fix(
            7, ADDRESS, get_pr, get_runs, get_drift, sleep=clock.sleep, clock=clock
        )
    ]
    return updates, clock


async def test_full_path_to_resolved():
    updates, _ = await watch(
        phases(OPEN, OPEN, MERGED),
        phases([], [run(status="in_progress", conclusion=None)], [run()]),
        phases({ADDRESS}, set()),
    )

    assert updates == [
        FollowUpdate(
            "waiting_merge", "Esperando a que revises y fusiones el PR #7 en GitHub.", False
        ),
        FollowUpdate(
            "merged", "PR #7 fusionado. Esperando a que la CI ejecute terraform apply…", False
        ),
        FollowUpdate("applied", "La CI ha aplicado el commit 9f8e7d6.", False),
        FollowUpdate(
            "resolved", f"Resuelto. AWS vuelve a coincidir con el código en {ADDRESS}.", True
        ),
    ]


async def test_other_sha_run_is_ignored():
    # A run with another name (e.g. "plan") that succeeded must not count as the apply.
    updates, _ = await watch(
        phases(MERGED),
        phases([run(name="plan")], [run(name="plan"), run()]),
        phases(set()),
    )

    assert [u.stage for u in updates] == ["merged", "applied", "resolved"]


async def test_apply_failure_ends():
    updates, _ = await watch(
        phases(MERGED),
        phases([run(conclusion="failure", url="https://gh/run/9")]),
        phases({ADDRESS}),
    )

    assert [u.stage for u in updates] == ["merged", "apply_failed"]
    assert updates[-1] == FollowUpdate(
        "apply_failed", "La CI ha fallado al aplicar: https://gh/run/9. AWS no ha cambiado.", True
    )


async def test_closed_without_merge():
    updates, _ = await watch(phases(OPEN, CLOSED), phases([]), phases({ADDRESS}))

    assert [u.stage for u in updates] == ["waiting_merge", "closed"]
    assert updates[-1].done is True
    assert "#7" in updates[-1].message and "sin fusionarlo" in updates[-1].message


async def test_timeout_mentions_last_error():
    updates, clock = await watch(
        phases(MERGED),
        phases(GitHubError("GitHub respondió 502")),
        phases(set()),
    )

    assert [u.stage for u in updates] == ["merged", "timeout"]
    assert updates[-1].done is True
    assert updates[-1].message.startswith(
        "Han pasado 15 minutos sin resolverse. Revisa la CI y vuelve a escanear."
    )
    assert updates[-1].message.endswith("Último error: GitHub respondió 502")
    assert clock.now == 900.0


async def test_transient_errors_are_retried():
    updates, _ = await watch(
        phases(MERGED),
        phases(httpx.ConnectError("boom"), [run()]),
        phases(DriftCheckError("terraform busy"), set()),
    )

    assert [u.stage for u in updates] == ["merged", "applied", "resolved"]


async def test_drift_still_present_keeps_waiting():
    updates, clock = await watch(
        phases(MERGED),
        phases([run()]),
        phases({ADDRESS}, {ADDRESS, "aws_s3_bucket.x"}, {"aws_s3_bucket.x"}),
    )

    assert [u.stage for u in updates] == ["merged", "applied", "resolved"]
    assert len(clock.sleeps) == 2


async def test_only_non_apply_runs_never_count_as_applied():
    updates, _ = await watch(phases(MERGED), phases([run(name="plan")]), phases(set()))

    assert [u.stage for u in updates] == ["merged", "timeout"]


async def test_runs_are_looked_up_by_the_merge_commit_sha():
    seen: list[str] = []

    def get_runs(sha):
        seen.append(sha)
        return [run()]

    await watch(phases(MERGED), get_runs, phases(set()))

    assert seen == [SHA]


async def test_resolved_only_after_apply_succeeds():
    calls: list[str] = []
    runs = phases([run(status="in_progress", conclusion=None)], [run()])

    def get_runs(sha):
        calls.append("runs")
        return runs(sha)

    def get_drift():
        calls.append("drift")
        return set()  # already clean from the very start

    updates, _ = await watch(phases(MERGED), get_runs, get_drift)

    assert [u.stage for u in updates] == ["merged", "applied", "resolved"]
    assert calls == ["runs", "runs", "drift"]


async def test_timeout_without_error_has_no_last_error_part():
    updates, _ = await watch(phases(OPEN), phases([]), phases(set()))

    assert [u.stage for u in updates] == ["waiting_merge", "timeout"]
    assert "Último error" not in updates[-1].message


async def test_cancelled_apply_is_not_final_a_newer_run_applies_the_commit():
    superseded = {**run(conclusion="cancelled", url="https://gh/run/1"), "id": 1}
    newer = {**run(), "id": 2}
    updates, _ = await watch(
        phases(MERGED),
        phases([superseded], [superseded, newer]),
        phases(set()),
    )

    assert [u.stage for u in updates] == ["merged", "applied", "resolved"]


async def test_cancelled_apply_with_no_newer_run_ends_in_timeout_not_failure():
    updates, clock = await watch(
        phases(MERGED), phases([run(conclusion="cancelled")]), phases(set())
    )

    assert [u.stage for u in updates] == ["merged", "timeout"]
    assert clock.now == 900.0
