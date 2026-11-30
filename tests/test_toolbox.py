from mcp import Client
from mcp.server.mcpserver import MCPServer
from servers import server_with
from test_terraform import FakeRunner

from sextant.toolbox import ToolBox, connect_toolbox

READ_ONLY_TOOLS = [
    "check_drift",
    "get_resource_events",
    "get_security_group_usage",
    "read_terraform_file",
    "list_recent_commits",
    "record_finding",
    "propose_fix",
    "get_pull_request",
]


async def test_model_tools_filters_by_read_only_hint():
    async with Client(server_with()) as client:
        toolbox = ToolBox(client)
        tools = await toolbox.refresh()

    assert len(tools) == 9
    assert next(t for t in tools if t.name == "open_pull_request").read_only is False
    assert [t["name"] for t in toolbox.model_tools()] == READ_ONLY_TOOLS
    assert all(set(t) == {"name", "description", "input_schema"} for t in toolbox.model_tools())


async def test_model_tools_exclude_open_pull_request():
    async with Client(server_with()) as client:
        toolbox = ToolBox(client)
        await toolbox.refresh()

    assert "open_pull_request" not in [t["name"] for t in toolbox.model_tools()]


async def test_a_tool_that_does_not_declare_itself_read_only_is_never_offered():
    server = MCPServer("bare")

    @server.tool()
    def ping() -> str:
        """Answers pong."""
        return "pong"

    async with Client(server) as client:
        toolbox = ToolBox(client)
        await toolbox.refresh()

    assert toolbox.model_tools() == []


async def test_call_returns_the_structured_data():
    async with Client(server_with(runner=FakeRunner(plan_code=0))) as client:
        toolbox = ToolBox(client)
        await toolbox.refresh()
        outcome = await toolbox.call("check_drift", {})

    assert outcome.ok
    assert outcome.data["summary"] == "Sin diferencias entre el código y AWS"


async def test_a_failing_tool_keeps_only_the_spanish_message():
    runner = FakeRunner(plan_code=1, plan_stderr="AccessDenied")
    async with Client(server_with(runner=runner)) as client:
        toolbox = ToolBox(client)
        await toolbox.refresh()
        outcome = await toolbox.call("check_drift", {})

    assert not outcome.ok
    assert outcome.data is None
    assert outcome.text.startswith("No puedo usar el perfil de AWS")


async def test_an_unknown_tool_is_an_error_not_a_crash():
    async with Client(server_with()) as client:
        toolbox = ToolBox(client)
        await toolbox.refresh()
        outcome = await toolbox.call("no_such_tool", {})

    assert not outcome.ok


async def test_title_is_the_spanish_title_or_else_the_name():
    async with Client(server_with()) as client:
        toolbox = ToolBox(client)
        await toolbox.refresh()

    assert toolbox.title("check_drift") == "Comprobar drift"
    assert toolbox.title("no_such_tool") == "no_such_tool"


async def test_connect_toolbox_starts_the_real_server_over_stdio():
    async with connect_toolbox() as toolbox:
        names = [t["name"] for t in toolbox.model_tools()]

    assert names == READ_ONLY_TOOLS
