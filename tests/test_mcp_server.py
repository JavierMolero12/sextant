import json
from datetime import timedelta

from mcp import Client
from servers import FakeCloudTrail, server_with
from test_terraform import FakeRunner

from sextant.config import Settings
from sextant.mcp_server import build_server

EXPECTED = {
    "check_drift": "Comprobar drift",
    "get_resource_events": "Buscar en CloudTrail",
    "get_security_group_usage": "Ver a qué está conectado",
    "read_terraform_file": "Leer código",
    "list_recent_commits": "Revisar historial de Git",
    "record_finding": "Registrar conclusión",
    "propose_fix": "Proponer arreglo",
    "get_pull_request": "Consultar Pull Request",
    "open_pull_request": "Abrir Pull Request",
}

FINDING = {
    "address": "aws_security_group.web",
    "attribute": "ingress",
    "before": "[]",
    "after": "22/tcp 0.0.0.0/0",
    "risk": "alto",
    "decision": "revertir",
    "explanation": "SSH abierto a Internet desde la consola.",
    "evidence": [{"tool": "get_resource_events", "detail": "cambio en consola", "ref": "e1"}],
}


def text_of(result) -> str:
    return "".join(block.text for block in result.content)


async def test_lists_all_tools_with_spanish_titles():
    async with Client(server_with()) as client:
        tools = (await client.list_tools()).tools
    assert {t.name: t.title for t in tools} == EXPECTED
    assert all(t.description for t in tools)


async def test_only_open_pull_request_is_not_read_only():
    async with Client(server_with()) as client:
        tools = (await client.list_tools()).tools
    writers = [t.name for t in tools if not t.annotations.read_only_hint]
    assert writers == ["open_pull_request"]


async def test_tool_error_is_reported_in_spanish():
    runner = FakeRunner(plan_code=1, plan_stderr="Error: AccessDenied: not authorized")
    async with Client(server_with(runner=runner)) as client:
        result = await client.call_tool("check_drift", {})
    assert result.is_error
    assert "No puedo usar el perfil de AWS" in text_of(result)


async def test_check_drift_without_drift_says_so():
    async with Client(server_with(runner=FakeRunner(plan_code=0))) as client:
        result = await client.call_tool("check_drift", {})
    assert json.loads(text_of(result)) == {
        "drift": [],
        "count": 0,
        "summary": "Sin diferencias entre el código y AWS",
    }


async def test_record_finding_echoes_with_summary():
    async with Client(server_with()) as client:
        result = await client.call_tool("record_finding", FINDING)
    assert not result.is_error
    data = json.loads(text_of(result))
    assert data["address"] == "aws_security_group.web"
    assert data["risk"] == "alto"
    assert data["evidence"] == FINDING["evidence"]
    assert data["summary"] == "Conclusión: alto · revertir · aws_security_group.web"


async def test_record_finding_rejects_an_unknown_risk():
    async with Client(server_with()) as client:
        result = await client.call_tool("record_finding", {**FINDING, "risk": "enorme"})
    assert result.is_error


async def test_a_tool_not_implemented_yet_is_a_spanish_error():
    async with Client(server_with()) as client:
        result = await client.call_tool("get_security_group_usage", {"group_id": "sg-0123abcd"})
    assert result.is_error
    assert "Esta herramienta aún no está implementada" in text_of(result)


async def test_get_resource_events_uses_the_configured_lookback():
    cloud = FakeCloudTrail()
    async with Client(server_with(cloudtrail=cloud, lookback_hours=6)) as client:
        result = await client.call_tool("get_resource_events", {"resource_id": "sg-1"})
    assert not result.is_error
    call = cloud.calls[0]
    assert call["EndTime"] - call["StartTime"] == timedelta(hours=6)


async def test_missing_aws_profile_is_a_spanish_error_not_a_crash():
    settings = Settings(
        anthropic_api_key=None, github_token=None, aws_profile="no-such-profile-xyz"
    )
    async with Client(build_server(settings)) as client:
        result = await client.call_tool("get_resource_events", {"resource_id": "sg-1"})
    assert result.is_error
    assert "perfil de AWS" in text_of(result)


async def test_server_starts_even_without_aws():
    def explode():
        raise AssertionError("AWS clients must only be built when a tool needs them")

    async with Client(server_with(aws_factory=explode)) as client:
        assert len((await client.list_tools()).tools) == len(EXPECTED)


async def test_open_pull_request_needs_a_token():
    async with Client(server_with(token=None)) as client:
        result = await client.call_tool(
            "open_pull_request",
            {
                "file_path": "envs/demo/main.tf",
                "new_content": "x\n",
                "title": "t",
                "explanation": "e",
            },
        )
    assert result.is_error
    assert "Falta GITHUB_TOKEN" in text_of(result)
