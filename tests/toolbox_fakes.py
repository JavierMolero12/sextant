"""A stand-in for ToolBox, shared by the agent tests and the web tests."""

from sextant.toolbox import ToolOutcome

TITLES = {
    "check_drift": "Comprobar drift",
    "get_resource_events": "Buscar en CloudTrail",
    "get_security_group_usage": "Ver a qué está conectado",
    "record_finding": "Registrar conclusión",
    "propose_fix": "Proponer arreglo",
    "read_terraform_file": "Leer código",
}
DRIFT_OK = ToolOutcome(
    ok=True, data={"drift": [], "count": 0, "summary": "Sin diferencias"}, text="{}"
)
FIX = {
    "address": "aws_security_group.web",
    "file_path": "envs/demo/main.tf",
    "new_content": 'resource "aws_security_group" "web" {\n  name = "web"\n}\n',
    "title": "Cerrar SSH al mundo",
    "explanation": "El puerto 22 estaba abierto a 0.0.0.0/0.",
    "diff": '-  cidr_blocks = ["0.0.0.0/0"]\n',
    "base_blob_sha": "abc123",
    "summary": "Propuesta: cambiar envs/demo/main.tf",
}


class FakeToolBox:
    """What the agent needs from a ToolBox: the model's tools, titles and canned outcomes.

    An outcome that is an exception is raised, like a ToolBox whose MCP server has gone away.
    """

    def __init__(self, **outcomes: ToolOutcome | Exception):
        self.outcomes = outcomes
        self.calls: list[tuple[str, dict]] = []

    def model_tools(self) -> list[dict]:
        return [
            {"name": name, "description": f"{name} tool", "input_schema": {"type": "object"}}
            for name in TITLES
        ]

    def title(self, name: str) -> str:
        return TITLES.get(name, name)

    async def call(self, name: str, arguments: dict) -> ToolOutcome:
        self.calls.append((name, arguments))
        outcome = self.outcomes[name]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
