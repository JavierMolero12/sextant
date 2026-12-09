"""The web backend, with fake tools, a scripted model and fake GitHub / Terraform checks."""

import asyncio
import json
from contextlib import asynccontextmanager, nullcontext

import httpx
import pytest
from llm_fakes import ScriptedLLM, reply, text
from test_agent import (
    EVENTS,
    GUARDRAIL,
    SG,
    SG_DRIFT,
    call,
    finding_args,
    recorded,
)
from toolbox_fakes import FakeToolBox

from sextant.config import load_settings
from sextant.toolbox import ToolOutcome
from sextant.tools.infra import FILE_CHANGED, FILE_EXISTS
from sextant.web.app import FollowDeps, create_app

KEYS = {"ANTHROPIC_API_KEY": "sk-ant-test", "GITHUB_TOKEN": "github_pat_test"}
LOCAL = "http://127.0.0.1:8765"  # the address the browser uses
PROPOSED = ToolOutcome(ok=True, data=GUARDRAIL, text="{}")
PR = {"number": 7, "url": "https://github.com/JavierMolero12/sextant-infra/pull/7"}
PR_OPENED = ToolOutcome(ok=True, data={**PR, "branch": "sextant/fix-1"}, text="{}")
MERGE_SHA = "9f8e7d6c5b4a39281706f5e4d3c2b1a098765432"


def never(*_args):
    raise AssertionError("this test does not follow a fix")


NO_FOLLOW = FollowDeps(get_pr=never, get_runs=never, get_drift_addresses=never)


def make_app(toolbox=None, llm=None, env=KEYS, follow=NO_FOLLOW, account="1234"):
    return create_app(
        settings=load_settings(env),
        toolbox_factory=lambda: nullcontext(toolbox or FakeToolBox()),
        llm_factory=lambda: llm or ScriptedLLM(),
        follow_deps=follow,
        account_lookup=lambda: account,
    )


def scan_script(args=None) -> list:
    """The model checks drift, proposes a fix, records the finding, then answers."""
    args = args or finding_args()
    return [
        call("check_drift"),
        call("propose_fix", {k: v for k, v in GUARDRAIL.items() if k != "diff"}, id="toolu_2"),
        call("record_finding", args, id="toolu_3"),
        reply(text("Una diferencia de riesgo alto.")),
    ]


def scan_toolbox(**extra) -> FakeToolBox:
    return FakeToolBox(
        check_drift=SG_DRIFT,
        get_resource_events=EVENTS,
        propose_fix=PROPOSED,
        record_finding=recorded(finding_args()),
        **extra,
    )


def sse(response: httpx.Response) -> list[tuple[str, dict]]:
    """Split a text/event-stream body into (event, data) pairs."""
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for block in response.text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


def opened(toolbox: FakeToolBox) -> int:
    return sum(1 for name, _ in toolbox.calls if name == "open_pull_request")


@asynccontextmanager
async def served(app):
    """The app with its lifespan, and an async client, so two requests can overlap."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as client:
            yield client


async def scanned(client) -> list[tuple[str, dict]]:
    return sse(await client.post("/api/scan"))


async def test_index_and_info():
    async with served(make_app()) as client:
        page = await client.get("/")
        info = await client.get("/api/info")

    assert page.status_code == 200
    assert "sextant" in page.text
    assert info.json() == {
        "account_hint": "1234",
        "region": "eu-north-1",
        "model": "claude-sonnet-5-5",
        "infra_repo": "JavierMolero12/sextant-infra",
        "demo": False,
    }


async def test_info_without_aws_credentials_has_null_hint():
    async with served(make_app(account=None)) as client:
        info = await client.get("/api/info")

    assert info.json()["account_hint"] is None


async def test_scan_streams_steps_findings_and_end():
    app = make_app(scan_toolbox(), ScriptedLLM(*scan_script()))
    async with served(app) as client:
        events = await scanned(client)

    names = [name for name, _ in events]
    assert names == [
        "scan_started",
        "step_started",
        "step_finished",
        "step_started",
        "step_finished",
        "fix_proposed",
        "step_started",
        "step_finished",
        "finding",
        "scan_finished",
    ]
    assert events[1][1]["tool"] == "check_drift"
    fix = events[5][1]
    assert set(fix) == {"id", "address", "file_path", "title", "explanation", "diff", "is_new_file"}
    assert "new_content" not in fix  # the browser only ever sends the id back
    end = events[-1][1]
    assert end["count"] == 1
    assert end["text"] == "Una diferencia de riesgo alto."
    assert end["finished_at"].endswith("+00:00")


async def test_finding_carries_proposal_id():
    app = make_app(scan_toolbox(), ScriptedLLM(*scan_script()))
    async with served(app) as client:
        events = await scanned(client)

    fix = next(data for name, data in events if name == "fix_proposed")
    finding = next(data for name, data in events if name == "finding")
    assert finding["address"] == SG
    assert finding["proposal_id"] == fix["id"]


async def test_finding_without_a_fix_has_no_proposal_id():
    args = finding_args()
    llm = ScriptedLLM(
        call("check_drift"), call("record_finding", args, id="toolu_2"), reply(text("Hecho."))
    )
    toolbox = FakeToolBox(check_drift=SG_DRIFT, record_finding=recorded(args))
    async with served(make_app(toolbox, llm)) as client:
        events = await scanned(client)

    finding = next(data for name, data in events if name == "finding")
    assert "proposal_id" not in finding


class GatedLLM(ScriptedLLM):
    """A model that holds its answers until the test opens the gate."""

    def __init__(self, *script):
        super().__init__(*script)
        self.asked = asyncio.Event()
        self.gate = asyncio.Event()

    async def _create(self, **request):
        self.asked.set()
        await self.gate.wait()
        return await super()._create(**request)


async def test_second_scan_while_running_is_409():
    llm = GatedLLM(reply(text("Nada que contar.")))
    async with served(make_app(FakeToolBox(), llm)) as client:
        first = asyncio.create_task(client.post("/api/scan"))
        await llm.asked.wait()  # the first scan is running
        second = await client.post("/api/scan")
        llm.gate.set()
        await first

    assert second.status_code == 409
    assert second.json() == {"detail": "Ya hay un escaneo en marcha"}


async def test_a_new_scan_replaces_the_previous_one():
    llm = ScriptedLLM(*scan_script(), *scan_script())
    async with served(make_app(scan_toolbox(), llm)) as client:
        first = await scanned(client)
        second = await scanned(client)
        old_id = next(d["id"] for n, d in first if n == "fix_proposed")
        gone = await client.post(f"/api/proposals/{old_id}/pull-request")

    assert next(d["id"] for n, d in second if n == "fix_proposed") != old_id
    assert gone.status_code == 404


async def test_missing_anthropic_key_is_spanish_error():
    env = {"GITHUB_TOKEN": "github_pat_test"}
    async with served(make_app(env=env)) as client:
        events = await scanned(client)
        page = await client.get("/")

    assert events == [("error", {"message": "Falta ANTHROPIC_API_KEY en .env"})]
    assert page.status_code == 200  # the page keeps working


async def test_a_dead_mcp_server_ends_the_stream_with_an_error():
    llm = ScriptedLLM(call("check_drift"))
    toolbox = FakeToolBox(check_drift=ConnectionError("server gone"))
    async with served(make_app(toolbox, llm)) as client:
        events = await scanned(client)

    name, data = events[-1]
    assert name == "error"
    assert "ConnectionError" in data["message"]
    assert "Mira la terminal" in data["message"]


async def _proposal_id(client) -> str:
    events = await scanned(client)
    return next(data["id"] for name, data in events if name == "fix_proposed")


async def test_open_pr_uses_stored_proposal():
    toolbox = scan_toolbox(open_pull_request=PR_OPENED)
    async with served(make_app(toolbox, ScriptedLLM(*scan_script()))) as client:
        fix_id = await _proposal_id(client)
        response = await client.post(f"/api/proposals/{fix_id}/pull-request")

    assert response.json() == PR
    name, arguments = toolbox.calls[-1]
    assert name == "open_pull_request"
    assert arguments == {
        "file_path": GUARDRAIL["file_path"],
        "new_content": GUARDRAIL["new_content"],
        "title": GUARDRAIL["title"],
        "explanation": GUARDRAIL["explanation"],
        "base_blob_sha": None,
    }


async def test_open_pr_without_token_is_400():
    toolbox = scan_toolbox(open_pull_request=PR_OPENED)
    env = {"ANTHROPIC_API_KEY": "sk-ant-test"}
    async with served(make_app(toolbox, ScriptedLLM(*scan_script()), env=env)) as client:
        fix_id = await _proposal_id(client)
        response = await client.post(f"/api/proposals/{fix_id}/pull-request")

    assert response.status_code == 400
    assert response.json() == {"detail": "Falta GITHUB_TOKEN en .env"}
    assert opened(toolbox) == 0


async def test_unknown_proposal_is_404():
    async with served(make_app()) as client:
        response = await client.post("/api/proposals/nope/pull-request")

    assert response.status_code == 404


class GatedToolBox(FakeToolBox):
    """Opening the PR waits until the test opens the gate, like a slow GitHub."""

    def __init__(self, **outcomes):
        super().__init__(**outcomes)
        self.opening = asyncio.Event()
        self.gate = asyncio.Event()

    async def call(self, name, arguments):
        if name == "open_pull_request":
            self.opening.set()
            await self.gate.wait()
        return await super().call(name, arguments)


async def test_double_click_opens_one_pr():
    toolbox = GatedToolBox(
        check_drift=SG_DRIFT,
        propose_fix=PROPOSED,
        record_finding=recorded(finding_args()),
        open_pull_request=PR_OPENED,
    )
    async with served(make_app(toolbox, ScriptedLLM(*scan_script()))) as client:
        fix_id = await _proposal_id(client)
        url = f"/api/proposals/{fix_id}/pull-request"

        async def release():
            await toolbox.opening.wait()  # the first click is opening the PR
            await asyncio.sleep(0.05)  # the second click arrives in the meantime
            toolbox.gate.set()

        first, second, _ = await asyncio.gather(client.post(url), client.post(url), release())

    assert first.json() == second.json() == PR
    assert opened(toolbox) == 1


@pytest.mark.parametrize("message", [FILE_EXISTS, FILE_CHANGED])
async def test_a_stale_file_is_409_with_the_tool_message_and_can_be_retried(message):
    # The messages come from the real tool, so a rewording there cannot silently become a 502.
    stale = ToolOutcome(ok=False, data=None, text=message)
    toolbox = scan_toolbox(open_pull_request=stale)
    async with served(make_app(toolbox, ScriptedLLM(*scan_script()))) as client:
        fix_id = await _proposal_id(client)
        url = f"/api/proposals/{fix_id}/pull-request"
        refused = await client.post(url)
        toolbox.outcomes["open_pull_request"] = PR_OPENED
        retried = await client.post(url)

    assert refused.status_code == 409
    assert refused.json() == {"detail": stale.text}
    assert retried.json() == PR


async def test_another_failure_to_open_the_pr_is_502():
    broken = ToolOutcome(ok=False, data=None, text="GitHub ha rechazado la acción.")
    toolbox = scan_toolbox(open_pull_request=broken)
    async with served(make_app(toolbox, ScriptedLLM(*scan_script()))) as client:
        fix_id = await _proposal_id(client)
        response = await client.post(f"/api/proposals/{fix_id}/pull-request")

    assert response.status_code == 502
    assert response.json() == {"detail": broken.text}


def phases(*values):
    remaining = list(values)

    def check(*_args):
        return remaining.pop(0) if len(remaining) > 1 else remaining[0]

    return check


async def _with_open_pr(client) -> str:
    fix_id = await _proposal_id(client)
    opened_pr = await client.post(f"/api/proposals/{fix_id}/pull-request")
    assert opened_pr.json() == PR
    return fix_id


async def test_follow_streams_updates():
    merged = {"number": 7, "state": "closed", "merged": True, "merge_commit_sha": MERGE_SHA}
    open_pr = {"number": 7, "state": "open", "merged": False, "merge_commit_sha": None}
    run = {"id": 1, "name": "apply", "status": "completed", "conclusion": "success", "url": "u"}
    follow = FollowDeps(
        get_pr=phases(open_pr, merged),
        get_runs=lambda sha: [run],
        get_drift_addresses=lambda: set(),
        poll_seconds=0,
    )
    toolbox = scan_toolbox(open_pull_request=PR_OPENED)
    async with served(make_app(toolbox, ScriptedLLM(*scan_script()), follow=follow)) as client:
        await _with_open_pr(client)
        response = await client.get("/api/pull-requests/7/follow", params={"address": SG})

    events = sse(response)
    assert [name for name, _ in events] == ["follow"] * 4
    assert [data["stage"] for _, data in events] == [
        "waiting_merge",
        "merged",
        "applied",
        "resolved",
    ]
    assert [data["done"] for _, data in events] == [False, False, False, True]


async def test_follow_of_a_pr_the_scan_did_not_open_is_404():
    toolbox = scan_toolbox(open_pull_request=PR_OPENED)
    async with served(make_app(toolbox, ScriptedLLM(*scan_script()))) as client:
        before_scan = await client.get("/api/pull-requests/7/follow", params={"address": SG})
        fix_id = await _proposal_id(client)
        no_pr_yet = await client.get("/api/pull-requests/7/follow", params={"address": SG})
        await client.post(f"/api/proposals/{fix_id}/pull-request")
        wrong_number = await client.get("/api/pull-requests/8/follow", params={"address": SG})
        wrong_address = await client.get("/api/pull-requests/7/follow", params={"address": "x.y"})
        zero = await client.get("/api/pull-requests/0/follow", params={"address": SG})

    for response in (before_scan, no_pr_yet, wrong_number, wrong_address, zero):
        assert response.status_code == 404
        assert "No encuentro" in response.json()["detail"]


async def test_a_second_scan_works_after_the_stream_died():
    toolbox = FakeToolBox(check_drift=ConnectionError("server gone"))
    llm = ScriptedLLM(call("check_drift"), reply(text("Todo bien.")))
    async with served(make_app(toolbox, llm)) as client:
        first = await scanned(client)
        toolbox.outcomes["check_drift"] = SG_DRIFT
        second = await client.post("/api/scan")

    assert first[-1][0] == "error"
    assert second.status_code == 200
    assert sse(second)[-1][0] == "scan_finished"


async def test_cross_site_posts_are_refused():
    toolbox = scan_toolbox(open_pull_request=PR_OPENED)
    llm = ScriptedLLM(*scan_script())
    async with served(make_app(toolbox, llm)) as client:
        evil = {"Origin": "https://evil.example.com"}
        scan = await client.post("/api/scan", headers=evil)
        pr = await client.post("/api/proposals/abc/pull-request", headers=evil)
        null_origin = await client.post("/api/scan", headers={"Origin": "null"})
        assert llm.calls == []  # no tokens were spent
        for origin in ("http://127.0.0.1:8765", "http://localhost:8765"):
            ok = await client.post("/api/scan", headers={"Origin": origin})
            assert ok.status_code == 200
            llm.script = scan_script()
        no_origin = await client.post("/api/scan")

    for response in (scan, pr, null_origin):
        assert response.status_code == 403
        assert "origen" in response.json()["detail"]
    assert no_origin.status_code == 200


async def test_a_follow_that_breaks_still_ends_with_a_final_update():
    def broken(_number):
        raise RuntimeError("boom")

    follow = FollowDeps(get_pr=broken, get_runs=never, get_drift_addresses=never)
    toolbox = scan_toolbox(open_pull_request=PR_OPENED)
    async with served(make_app(toolbox, ScriptedLLM(*scan_script()), follow=follow)) as client:
        await _with_open_pr(client)
        response = await client.get("/api/pull-requests/7/follow", params={"address": SG})

    stage, data = sse(response)[-1]
    assert stage == "follow"
    assert data["stage"] == "error"
    assert data["done"] is True


async def test_foreign_host_is_rejected():
    async with served(make_app()) as client:
        evil = await client.get("/api/info", headers={"Host": "evil.example.com"})
        local = await client.get("/api/info", headers={"Host": "localhost:8765"})

    assert evil.status_code == 400
    assert local.status_code == 200


async def test_the_account_id_never_reaches_the_page_in_full():
    # A CloudTrail event without Username falls back to the ARN, which carries the account id.
    arn = "arn:aws:sts::123456789012:assumed-role/AccountFullAccessRole/04581448"
    events = ToolOutcome(
        ok=True, data={**EVENTS.data, "summary": f"1 cambio; el último por {arn}"}, text="{}"
    )
    args = finding_args()
    args["explanation"] = f"Lo hizo {arn} en la cuenta 123456789012."
    llm = ScriptedLLM(
        call("check_drift"),
        call("get_resource_events", {"resource_id": "sg-0a1b2c3d4e5f60718"}, id="toolu_2"),
        call("record_finding", args, id="toolu_3"),
        reply(text("Cuenta 123456789012: una diferencia.")),
    )
    toolbox = FakeToolBox(
        check_drift=SG_DRIFT, get_resource_events=events, record_finding=recorded(args)
    )
    async with served(make_app(toolbox, llm)) as client:
        body = (await client.post("/api/scan")).text

    assert "123456789012" not in body
    assert "arn:aws:sts::…9012:assumed-role/AccountFullAccessRole/04581448" in body
    assert "Cuenta …9012: una diferencia." in body


async def test_scan_finished_carries_the_tokens_and_cost():
    app = make_app(scan_toolbox(), ScriptedLLM(*scan_script()))
    async with served(app) as client:
        events = await scanned(client)

    usage = events[-1][1]["usage"]
    assert usage["requests"] == 4
    assert set(usage) >= {"input_tokens", "output_tokens", "cost_usd", "models"}


async def test_each_scan_has_an_id_and_latest_says_which_one_is_current():
    llm = ScriptedLLM(reply(text("Nada.")), reply(text("Nada.")))
    async with served(make_app(FakeToolBox(), llm)) as client:
        before = (await client.get("/api/scan/latest")).json()
        first = (await scanned(client))[0]
        second = (await scanned(client))[0]
        latest = (await client.get("/api/scan/latest")).json()

    assert before == {"scan_id": None, "started_at": None, "running": False, "demo": False}
    assert first[0] == second[0] == "scan_started"
    assert first[1]["scan_id"] != second[1]["scan_id"]
    assert latest["scan_id"] == second[1]["scan_id"]
    assert latest["started_at"] == second[1]["started_at"]
    assert latest["running"] is False
