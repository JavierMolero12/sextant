import json
from pathlib import Path

import pytest

from sextant.config import Settings
from sextant.terraform import (
    DriftCheckError,
    drift_item_to_dict,
    parse_drift,
    run_drift_check,
)

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def plan_with(before: dict, after: dict | None, **extra) -> dict:
    change = {"actions": ["update"], "before": before, "after": after, **extra}
    return {
        "resource_drift": [
            {"address": "aws_db_instance.db", "type": "aws_db_instance", "name": "db", "change": change}
        ]
    }


def test_parse_ssh_drift():
    items = parse_drift(load("plan_ssh_drift.json"))
    assert len(items) == 1
    item = items[0]
    assert item.address == "aws_security_group.web"
    assert item.action == "update"
    [change] = item.changes
    assert change.attribute == "ingress"
    assert change.before == []
    assert change.after[0]["from_port"] == 22
    assert "0.0.0.0/0" in change.after[0]["cidr_blocks"]


def test_sensitive_values_are_hidden():
    plan = plan_with(
        {"password": "old-secret"},
        {"password": "new-secret"},
        before_sensitive={"password": True},
        after_sensitive={"password": True},
    )
    [change] = parse_drift(plan)[0].changes
    assert change.attribute == "password"
    assert change.before == "(oculto)"
    assert change.after == "(oculto)"


def test_nested_sensitive_marker_hides_value():
    plan = plan_with(
        {"cfg": [{"token": "a"}]},
        {"cfg": [{"token": "b"}]},
        after_sensitive={"cfg": [{"token": True}]},
    )
    [change] = parse_drift(plan)[0].changes
    assert change.before == "(oculto)"
    assert change.after == "(oculto)"


def test_unchanged_attributes_are_skipped():
    plan = plan_with({"a": 1, "b": 2}, {"a": 1, "b": 3})
    changes = parse_drift(plan)[0].changes
    assert [c.attribute for c in changes] == ["b"]


def test_deleted_resource_is_reported():
    [item] = parse_drift(load("plan_deleted.json"))
    assert item.action == "delete"
    assert item.changes == []
    assert item.resource_id == "sg-0abc123def4567890"  # from change.before


def test_resource_id_comes_from_the_plan():
    [item] = parse_drift(load("plan_ssh_drift.json"))
    assert item.resource_id == "sg-0abc123def4567890"
    assert drift_item_to_dict(item)["resource_id"] == "sg-0abc123def4567890"


def test_resource_id_falls_back_to_after():
    [item] = parse_drift(plan_with({"a": 1}, {"a": 2, "id": "db-123"}))
    assert item.resource_id == "db-123"


def test_missing_resource_id_is_none():
    [item] = parse_drift(plan_with({"a": 1}, {"a": 2}))
    assert item.resource_id is None
    assert drift_item_to_dict(item)["resource_id"] is None


class FakeRunner:
    """Records commands and answers from a script keyed by terraform subcommand."""

    def __init__(self, plan_code: int = 0,
        plan_stderr: str = "",
        show_stdout: str = "{}",
        init_code: int = 0,
        init_stderr: str = "",
    ):
        self.init_code = init_code
        self.init_stderr = init_stderr
        self.calls: list[tuple[list[str], Path, dict[str, str]]] = []
        self.plan_code = plan_code
        self.plan_stderr = plan_stderr
        self.show_stdout = show_stdout

    def __call__(self, cmd, cwd, env):
        self.calls.append((list(cmd), cwd, dict(env)))
        if "init" in cmd:
            return self.init_code, "", self.init_stderr
        if "plan" in cmd:
            return self.plan_code, "", self.plan_stderr
        if "show" in cmd:
            return 0, self.show_stdout, ""
        return 0, "", ""


def make_settings(**kwargs) -> Settings:
    return Settings(anthropic_api_key=None, github_token=None, infra_dir=Path("C:/infra"), **kwargs)


def test_no_drift_exit_code_0_returns_empty():
    runner = FakeRunner(plan_code=0)
    assert run_drift_check(make_settings(), runner) == []
    assert not any("show" in call[0] for call in runner.calls)


def test_runs_pull_init_plan_show_with_readonly_profile():
    runner = FakeRunner(plan_code=2, show_stdout=json.dumps(load("plan_ssh_drift.json")))
    items = run_drift_check(make_settings(), runner)
    assert len(items) == 1
    cmds = [c[0] for c in runner.calls]
    assert len(cmds) == 4
    infra = str(Path("C:/infra"))
    assert cmds[0] == ["git", "-C", infra, "pull", "--ff-only"]
    assert cmds[1] == ["terraform", "-chdir=envs/demo", "init", "-input=false"]
    assert cmds[2][:3] == ["terraform", "-chdir=envs/demo", "plan"]
    assert cmds[2][3:7] == ["-refresh-only", "-lock=false", "-input=false", "-detailed-exitcode"]
    plan_out = cmds[2][7]
    assert plan_out.startswith("-out=") and plan_out.endswith("drift.tfplan")
    assert cmds[3] == ["terraform", "-chdir=envs/demo", "show", "-json", plan_out[len("-out="):]]
    for _, cwd, env in runner.calls:
        assert cwd == Path("C:/infra")
        assert env["AWS_PROFILE"] == "sextant-readonly"
        assert env["AWS_REGION"] == "eu-south-2"


def test_auth_failure_is_spanish_and_names_profile():
    runner = FakeRunner(plan_code=1, plan_stderr="Error: AccessDenied: not authorized")
    with pytest.raises(DriftCheckError) as exc:
        run_drift_check(make_settings(), runner)
    assert "sextant-readonly" in str(exc.value)
    assert "caducado" in str(exc.value)


def test_other_plan_failure_shows_last_stderr_lines():
    stderr = "\n".join(f"line {i}" for i in range(1, 9))
    runner = FakeRunner(plan_code=1, plan_stderr=stderr)
    with pytest.raises(DriftCheckError) as exc:
        run_drift_check(make_settings(), runner)
    message = str(exc.value)
    assert message.startswith("terraform plan ha fallado:")
    assert "line 8" in message and "line 4" in message
    assert "line 3" not in message


def test_missing_infra_dir():
    settings = Settings(anthropic_api_key=None, github_token=None)
    with pytest.raises(DriftCheckError, match="INFRA_DIR"):
        run_drift_check(settings, FakeRunner())


def test_auth_failure_at_init_names_profile():
    runner = FakeRunner(init_code=1, init_stderr="Error: ExpiredToken: token expired")
    with pytest.raises(DriftCheckError) as exc:
        run_drift_check(make_settings(), runner)
    assert "sextant-readonly" in str(exc.value)


def test_non_auth_failure_at_init_names_step():
    runner = FakeRunner(init_code=1, init_stderr="backend exploded")
    with pytest.raises(DriftCheckError, match="terraform init ha fallado: backend exploded"):
        run_drift_check(make_settings(), runner)


def test_invalid_show_json_is_spanish_error():
    runner = FakeRunner(plan_code=2, show_stdout="")
    with pytest.raises(DriftCheckError, match="JSON válido"):
        run_drift_check(make_settings(), runner)
