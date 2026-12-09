"""The report backend: serves the page, streams a scan and opens the PR on request.

Start it with: python -m sextant.web   (then open http://127.0.0.1:8765)

The scan's steps travel to the browser as Server-Sent Events (SSE): a response that stays open
and sends one small text block per event, so each step shows up while the agent is still working.
"""

import asyncio
import dataclasses
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, aclosing, asynccontextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anthropic
import boto3
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from sextant.agent import (
    AgentError,
    AgentEvent,
    FindingRecorded,
    FixProposed,
    Proposal,
    Scan,
    ScanFinished,
    StepFinished,
    StepStarted,
    run_scan,
)
from sextant.aws import guard_aws
from sextant.config import Settings, load_settings
from sextant.demo import DEMO_ACCOUNT_HINT, DemoFollow, DemoLLM, DemoToolBox
from sextant.display import mask_account_ids
from sextant.findings import finding_to_dict
from sextant.followup import watch_fix
from sextant.github import GitHubClient
from sextant.terraform import run_drift_check
from sextant.toolbox import ToolBox, connect_toolbox

STATIC_DIR = Path(__file__).parent / "static"
# The page has no login and only listens on 127.0.0.1. Checking the Host header as well stops
# DNS rebinding: a page on another domain that resolves to 127.0.0.1 gets a 400.
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
# A page on another site can still fire a POST at 127.0.0.1 from the user's browser (no CORS
# needed to send it), so browsers' Origin header is checked on every POST.
ALLOWED_ORIGINS = ["http://127.0.0.1:8765", "http://localhost:8765"]
SSE_HEADERS = {"Cache-Control": "no-cache"}
UNEXPECTED = "Mira la terminal donde lo arrancaste."

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FollowDeps:
    """The three checks the follow-up polls, and how often. Tests pass fakes."""

    get_pr: Callable[[int], dict[str, Any]]
    get_runs: Callable[[str], list[dict[str, Any]]]
    get_drift_addresses: Callable[[], set[str]]
    poll_seconds: float = 10.0
    timeout_seconds: float = 900.0


def default_follow_deps(settings: Settings) -> FollowDeps:
    github = GitHubClient(settings.infra_repo, settings.github_token)
    return FollowDeps(
        get_pr=github.get_pull_request,
        get_runs=github.list_workflow_runs,
        get_drift_addresses=lambda: {item.address for item in run_drift_check(settings)},
    )


def demo_follow_deps(pace: float) -> FollowDeps:
    """The follow-up of a demo PR: simulated, a little faster than the real one."""
    follow = DemoFollow()
    return FollowDeps(
        get_pr=follow.get_pr,
        get_runs=follow.get_runs,
        get_drift_addresses=follow.get_drift_addresses,
        poll_seconds=pace * 2,
    )


def default_account_lookup(settings: Settings) -> Callable[[], str | None]:
    """Last 4 digits of the AWS account (read-only profile), or None if AWS cannot say."""

    def lookup() -> str | None:
        try:
            session = boto3.Session(
                profile_name=settings.aws_profile, region_name=settings.aws_region
            )
            account = guard_aws(lambda: session.client("sts").get_caller_identity()["Account"])
        except Exception:  # noqa: BLE001 - any AWS or boto failure just means no hint
            return None
        return str(account)[-4:]

    return lookup


def sse(event: str, data: dict[str, Any]) -> str:
    """One Server-Sent Event. json.dumps never writes a newline, so `data:` fits on one line.

    Every event goes through here, so this is where account ids are hidden: whatever a tool
    returned or the model wrote, the page only ever gets «…» and the last 4 digits."""
    payload = json.dumps(mask_account_ids(data), ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def _proposal_for(address: str, proposals: dict[str, Proposal]) -> Proposal | None:
    """The newest proposal for a resource address (dicts keep insertion order)."""
    return next((p for p in reversed(proposals.values()) if p.address == address), None)


def agent_event_to_sse(event: AgentEvent, scan: Scan) -> str:
    match event:
        case StepStarted() | StepFinished():
            name = "step_started" if isinstance(event, StepStarted) else "step_finished"
            return sse(name, dataclasses.asdict(event))
        case FindingRecorded():
            data = finding_to_dict(event.finding)
            proposal = _proposal_for(event.finding.address, scan.proposals)
            if proposal is not None:
                data["proposal_id"] = proposal.id
            return sse("finding", data)
        case FixProposed():
            p = event.proposal
            # The file content and its blob sha stay here: the browser only ever sends the id back.
            return sse(
                "fix_proposed",
                {
                    "id": p.id,
                    "address": p.address,
                    "file_path": p.file_path,
                    "title": p.title,
                    "explanation": p.explanation,
                    "diff": p.diff,
                    "is_new_file": p.is_new_file,
                },
            )
        case ScanFinished():
            finished_at = datetime.now(UTC).isoformat()
            data = {"count": event.count, "text": event.text, "finished_at": finished_at}
            return sse("scan_finished", {**data, "usage": event.usage})
        case AgentError():
            return sse("error", {"message": event.message})


def create_app(
    settings: Settings | None = None,
    toolbox_factory: Callable[[], AbstractAsyncContextManager[ToolBox]] = connect_toolbox,
    llm_factory: Callable[[], Any] | None = None,
    follow_deps: FollowDeps | None = None,
    account_lookup: Callable[[], str | None] | None = None,
    demo_pace: float = 0.6,
) -> FastAPI:
    """`demo_pace` is the pause, in seconds, between the steps of a demo scan (0 in tests)."""
    settings = settings or load_settings()
    make_llm = llm_factory or (lambda: anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key))
    follow = follow_deps or default_follow_deps(settings)
    lookup_account = account_lookup or default_account_lookup(settings)
    if settings.demo:
        # The whole server is a demo: no MCP server, no AWS account, no key needed.
        toolbox_factory = lambda: nullcontext(DemoToolBox())
        lookup_account = lambda: DEMO_ACCOUNT_HINT

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # One MCP server for the whole life of the app, not one per scan.
        async with toolbox_factory() as toolbox:
            app.state.toolbox = toolbox
            app.state.llm = make_llm() if settings.anthropic_api_key and not settings.demo else None
            app.state.demo_toolbox = DemoToolBox()  # answers ?demo=1 scans and their PRs
            app.state.scan = Scan()
            app.state.scan_is_demo = False
            app.state.scan_started_at = None  # None until the first scan of this server
            app.state.scan_lock = asyncio.Lock()  # one scan at a time
            app.state.pr_lock = asyncio.Lock()  # two clicks at once still open one PR
            try:
                yield
            finally:
                if app.state.llm is not None:
                    await app.state.llm.close()

    app = FastAPI(title="sextant", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    @app.middleware("http")
    async def same_origin_posts(request: Request, call_next):
        # No Origin means curl or a test; a browser always sends it on a cross-site POST.
        origin = request.headers.get("origin")
        if request.method == "POST" and origin is not None and origin not in ALLOWED_ORIGINS:
            detail = "Petición rechazada: el origen no es la página de sextant."
            return JSONResponse({"detail": detail}, status_code=403)
        return await call_next(request)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/como-funciona", include_in_schema=False)
    def explainer() -> FileResponse:
        # The 3D tour lives on its own page, so the report never loads Three.js.
        return FileResponse(STATIC_DIR / "como-funciona.html")

    @app.get("/api/info")
    def info() -> dict[str, Any]:
        # A plain def: FastAPI runs it in a worker thread, because the AWS call blocks.
        return {
            "account_hint": lookup_account(),
            "region": settings.aws_region,
            "model": settings.model,
            "infra_repo": settings.infra_repo,
            "demo": settings.demo,
        }

    @app.get("/api/scan/latest")
    def latest_scan() -> dict[str, Any]:
        # The page compares this id with the one it shows, to warn that its report is old.
        started = app.state.scan_started_at
        return {
            "scan_id": app.state.scan.id if started else None,
            "started_at": started,
            "running": app.state.scan_lock.locked(),
            "demo": app.state.scan_is_demo,
        }

    @app.post("/api/scan")
    async def scan(demo: bool = False) -> StreamingResponse:
        if app.state.scan_lock.locked():
            raise HTTPException(409, "Ya hay un escaneo en marcha")
        stream = scan_stream(demo or settings.demo)
        return StreamingResponse(stream, media_type="text/event-stream", headers=SSE_HEADERS)

    async def scan_stream(demo: bool) -> AsyncIterator[str]:
        lock = app.state.scan_lock
        if not demo and not settings.anthropic_api_key:
            yield sse("error", {"message": "Falta ANTHROPIC_API_KEY en .env"})
        elif lock.locked():  # another scan slipped in between the check and this stream
            yield sse("error", {"message": "Ya hay un escaneo en marcha"})
        else:
            # Nothing awaits between locked() and taking the lock, so no other scan can slip in.
            # If the browser goes away, the lock is released here as well.
            async with lock:
                scan = app.state.scan = Scan()  # a new scan replaces the previous one
                app.state.scan_is_demo = demo
                started_at = app.state.scan_started_at = datetime.now(UTC).isoformat()
                started = {"scan_id": scan.id, "started_at": started_at, "demo": demo}
                yield sse("scan_started", started)
                # A demo goes through the same loop, with the recorded tools and model.
                events = run_scan(
                    scan,
                    app.state.demo_toolbox if demo else app.state.toolbox,
                    DemoLLM(settings.model, demo_pace) if demo else app.state.llm,
                    settings.model,
                    settings.max_steps,
                )
                try:
                    async with aclosing(events):
                        async for event in events:
                            yield agent_event_to_sse(event, scan)
                except Exception as exc:  # a bug or a dead MCP server: still end cleanly
                    logger.exception("The scan failed")
                    problem = f"Error inesperado en el servidor ({type(exc).__name__})."
                    yield sse("error", {"message": f"{problem} {UNEXPECTED}"})

    @app.post("/api/proposals/{proposal_id}/pull-request")
    async def open_pull_request(proposal_id: str) -> dict[str, Any]:
        demo = app.state.scan_is_demo  # a demo PR is simulated: it never reaches GitHub
        if not demo and not settings.github_token:
            raise HTTPException(400, "Falta GITHUB_TOKEN en .env")
        proposal = app.state.scan.proposals.get(proposal_id)
        if proposal is None:
            raise HTTPException(
                404, "No encuentro esa propuesta. Puede que hayas hecho un escaneo nuevo."
            )
        async with app.state.pr_lock:
            # Checked with the lock held: the second of two clicks finds the PR of the first.
            if proposal.pr is None:
                # The stored proposal, never data from the browser: what was reviewed is
                # exactly what goes to GitHub.
                toolbox = app.state.demo_toolbox if demo else app.state.toolbox
                outcome = await toolbox.call(
                    "open_pull_request",
                    {
                        "file_path": proposal.file_path,
                        "new_content": proposal.new_content,
                        "title": proposal.title,
                        "explanation": proposal.explanation,
                        "base_blob_sha": proposal.base_blob_sha,
                    },
                )
                if not outcome.ok:
                    # The file changed or already exists: scanning again is the way out.
                    stale = "Vuelve a escanear" in outcome.text
                    raise HTTPException(409 if stale else 502, outcome.text)
                proposal.pr = {"number": outcome.data["number"], "url": outcome.data["url"]}
        return proposal.pr

    @app.get("/api/pull-requests/{number}/follow")
    async def follow_pull_request(number: int, address: str) -> StreamingResponse:
        # Each poll runs Terraform, so only follow a PR that this scan opened for this address.
        opened = any(
            p.address == address and p.pr is not None and p.pr["number"] == number
            for p in app.state.scan.proposals.values()
        )
        if number <= 0 or not opened:
            raise HTTPException(404, "No encuentro ese Pull Request en el escaneo actual.")
        return StreamingResponse(
            follow_stream(number, address), media_type="text/event-stream", headers=SSE_HEADERS
        )

    async def follow_stream(number: int, address: str) -> AsyncIterator[str]:
        deps = demo_follow_deps(demo_pace) if app.state.scan_is_demo else follow
        updates = watch_fix(
            number,
            address,
            deps.get_pr,
            deps.get_runs,
            deps.get_drift_addresses,
            poll_seconds=deps.poll_seconds,
            timeout_seconds=deps.timeout_seconds,
        )
        try:
            async with aclosing(updates):
                async for update in updates:
                    yield sse("follow", dataclasses.asdict(update))
        except Exception as exc:  # done=True so the browser stops listening
            logger.exception("The follow-up failed")
            problem = f"He dejado de vigilar por un error inesperado ({type(exc).__name__})."
            yield sse(
                "follow", {"stage": "error", "message": f"{problem} {UNEXPECTED}", "done": True}
            )

    return app
