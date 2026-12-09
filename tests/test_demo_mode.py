"""The demo mode: a recorded scan through the real loop, with no AWS, GitHub or Anthropic."""

import json
from contextlib import nullcontext
from pathlib import Path

from test_web import never, served, sse
from toolbox_fakes import FakeToolBox

from sextant.config import load_settings
from sextant.demo import PLAN_FILE
from sextant.web.app import FollowDeps, create_app

FIXTURES = Path(__file__).parent / "fixtures"
NO_FOLLOW = FollowDeps(get_pr=never, get_runs=never, get_drift_addresses=never)


def make_demo_app(env=None, toolbox=None):
    """No keys at all: the demo must not need them. The real toolbox fails if it is touched."""
    return create_app(
        settings=load_settings(env or {}),
        toolbox_factory=lambda: nullcontext(toolbox or FakeToolBox()),
        llm_factory=lambda: never(),
        follow_deps=NO_FOLLOW,
        account_lookup=never,
        demo_pace=0,
    )


async def demo_scan(client, query="?demo=1"):
    response = await client.post(f"/api/scan{query}")
    return response, sse(response)


def test_the_recorded_plan_is_the_test_fixture():
    # The demo starts from the same Terraform plan the tests use, copied into the package.
    assert json.loads(PLAN_FILE.read_text(encoding="utf-8")) == json.loads(
        (FIXTURES / "plan_ssh_drift.json").read_text(encoding="utf-8")
    )


async def test_a_demo_scan_goes_through_the_real_loop_without_keys():
    toolbox = FakeToolBox()
    async with served(make_demo_app(toolbox=toolbox)) as client:
        response, events = await demo_scan(client)

    assert toolbox.calls == []  # the real tools were never called
    names = [name for name, _ in events]
    assert names[0] == "scan_started"
    assert events[0][1]["demo"] is True
    assert names[-1] == "scan_finished"
    assert "error" not in names

    findings = [data for name, data in events if name == "finding"]
    ssh = next(f for f in findings if f["address"] == "aws_security_group.web")
    assert (ssh["risk"], ssh["decision"], ssh["verified"]) == ("alto", "revertir", True)
    assert ssh["proposal_id"]
    tags = next(f for f in findings if f["address"] == "aws_s3_bucket.datos")
    assert (tags["risk"], tags["decision"]) == ("bajo", "informar")

    tones = [data["tone"] for name, data in events if name == "step_finished"]
    assert "neutral" in tones  # the guardrail file does not exist yet
    assert "error" not in tones

    usage = events[-1][1]["usage"]
    assert usage["cost_usd"] is not None and usage["requests"] > 1
    assert "123456789012" not in response.text  # the recorded ARNs carry a fake account id


async def test_a_demo_pr_and_its_follow_up_never_touch_github():
    async with served(make_demo_app()) as client:
        _, events = await demo_scan(client)
        proposal = next(data for name, data in events if name == "fix_proposed")
        opened = await client.post(f"/api/proposals/{proposal['id']}/pull-request")
        pr = opened.json()
        follow = await client.get(
            f"/api/pull-requests/{pr['number']}/follow", params={"address": proposal["address"]}
        )

    assert opened.status_code == 200
    assert pr["url"] is None  # no link to a real PR from a demo
    stages = [data["stage"] for _, data in sse(follow)]
    assert stages == ["waiting_merge", "merged", "applied", "resolved"]


async def test_the_env_var_turns_the_whole_server_into_a_demo():
    async with served(make_demo_app(env={"SEXTANT_DEMO": "1"})) as client:
        info = (await client.get("/api/info")).json()
        _, events = await demo_scan(client, query="")

    assert info["demo"] is True
    assert info["account_hint"] == "9012"
    assert events[0][1]["demo"] is True


async def test_a_normal_scan_is_not_a_demo():
    async with served(make_demo_app()) as client:
        _, events = await demo_scan(client, query="")

    assert events == [("error", {"message": "Falta ANTHROPIC_API_KEY en .env"})]
