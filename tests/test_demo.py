import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import boto3
import demo
import pytest
from botocore.stub import ANY, Stubber

from sextant.aws import AwsUnavailable
from sextant.config import Settings

SG = "sg-0123456789abcdef0"
T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
INFRA = Path("C:/infra")


class Clock:
    def __init__(self):
        self.t = T0
        self.sleeps: list[int] = []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += timedelta(seconds=seconds)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def ec2():
    return boto3.client(
        "ec2", region_name="eu-north-1", aws_access_key_id="x", aws_secret_access_key="x"
    )


@pytest.fixture
def cloudtrail():
    return boto3.client(
        "cloudtrail", region_name="eu-north-1", aws_access_key_id="x", aws_secret_access_key="x"
    )


def _ssh_params():
    return {
        "GroupId": SG,
        "IpPermissions": [
            {
                "IpProtocol": "tcp",
                "FromPort": 22,
                "ToPort": 22,
                "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": ANY}],
            }
        ],
    }


def _event(event_id, when, name="AuthorizeSecurityGroupIngress"):
    return {
        "EventId": event_id,
        "EventName": name,
        "ReadOnly": "false",
        "EventTime": when,
        "CloudTrailEvent": json.dumps({}),
    }


def _lookup(stubber, events):
    stubber.add_response(
        "lookup_events",
        {"Events": events},
        {
            "LookupAttributes": [{"AttributeKey": "ResourceName", "AttributeValue": SG}],
            "StartTime": ANY,
            "EndTime": ANY,
            "MaxResults": ANY,
        },
    )


def test_break_waits_until_event_visible(ec2, cloudtrail, clock, capsys):
    old = _event("old", T0 - timedelta(hours=1))
    new = _event("evt-1", T0 + timedelta(seconds=30))
    with Stubber(ec2) as s_ec2, Stubber(cloudtrail) as s_ct:
        s_ec2.add_response("authorize_security_group_ingress", {}, _ssh_params())
        _lookup(s_ct, [])
        _lookup(s_ct, [old])
        _lookup(s_ct, [new, old])
        event_id = demo.break_ssh(ec2, cloudtrail, SG, clock.now, clock.sleep)
        s_ec2.assert_no_pending_responses()
        s_ct.assert_no_pending_responses()
    assert event_id == "evt-1"
    assert clock.sleeps == [20, 20]
    assert "Listo: CloudTrail ya muestra el cambio (tardó" in capsys.readouterr().out


def test_break_ignores_other_event_names(ec2, cloudtrail, clock):
    other = _event("rev-1", T0 + timedelta(seconds=5), name="RevokeSecurityGroupIngress")
    new = _event("evt-2", T0 + timedelta(seconds=25))
    with Stubber(ec2) as s_ec2, Stubber(cloudtrail) as s_ct:
        s_ec2.add_response("authorize_security_group_ingress", {}, _ssh_params())
        _lookup(s_ct, [other])
        _lookup(s_ct, [new, other])
        assert demo.break_ssh(ec2, cloudtrail, SG, clock.now, clock.sleep) == "evt-2"


def test_break_duplicate_rule_still_waits(ec2, cloudtrail, clock, capsys):
    new = _event("evt-3", T0 + timedelta(seconds=10))
    with Stubber(ec2) as s_ec2, Stubber(cloudtrail) as s_ct:
        s_ec2.add_client_error(
            "authorize_security_group_ingress",
            service_error_code="InvalidPermission.Duplicate",
            service_message="already exists",
        )
        _lookup(s_ct, [])
        _lookup(s_ct, [new])
        event_id = demo.break_ssh(ec2, cloudtrail, SG, clock.now, clock.sleep)
        s_ct.assert_no_pending_responses()
    out = capsys.readouterr().out
    assert event_id == "evt-3"
    assert "ya existía" in out
    assert "Listo" in out


def test_break_other_aws_error_propagates(ec2, cloudtrail, clock):
    with Stubber(ec2) as s_ec2:
        s_ec2.add_client_error(
            "authorize_security_group_ingress", service_error_code="UnauthorizedOperation"
        )
        with pytest.raises(Exception, match="UnauthorizedOperation"):
            demo.break_ssh(ec2, cloudtrail, SG, clock.now, clock.sleep)


def test_break_timeout_message(ec2, cloudtrail, clock, capsys):
    with Stubber(ec2) as s_ec2, Stubber(cloudtrail) as s_ct:
        s_ec2.add_response("authorize_security_group_ingress", {}, _ssh_params())
        for _ in range(4):
            _lookup(s_ct, [])
        event_id = demo.break_ssh(ec2, cloudtrail, SG, clock.now, clock.sleep, timeout_seconds=60)
    assert event_id == ""
    assert "CloudTrail aún no lo muestra; espera un poco antes de escanear" in (
        capsys.readouterr().out
    )
    assert sum(clock.sleeps) >= 60


class FakeRunner:
    def __init__(self, changes=True, pr_url="https://github.com/o/r/pull/7\n"):
        self.calls: list[list[str]] = []
        self.cwds: list[Path] = []
        self.changes = changes
        self.pr_url = pr_url
        self.fail_on: str | None = None

    def __call__(self, cmd, cwd, env):
        self.calls.append(cmd)
        self.cwds.append(cwd)
        if self.fail_on and cmd[:2] == self.fail_on.split():
            return 1, "", "boom"
        if cmd[:3] == ["git", "diff", "--cached"]:
            return (1 if self.changes else 0), "", ""
        if cmd[:3] == ["gh", "pr", "create"]:
            return 0, self.pr_url, ""
        return 0, "", ""


NOW = lambda: datetime(2026, 11, 30, 13, 5, 9, tzinfo=UTC)


def test_restore_opens_pr_when_files_differ():
    runner = FakeRunner(changes=True)
    result = demo.restore(INFRA, runner, now=NOW)
    assert result == "https://github.com/o/r/pull/7"
    cmds = runner.calls
    assert cmds[0] == ["git", "fetch"]
    assert cmds[1] == ["git", "switch", "-c", "sextant/restore-20261130-130509", "origin/main"]
    assert cmds[2] == [
        "git",
        "restore",
        "--source=demo-baseline",
        "--staged",
        "--worktree",
        "envs/demo",
        "guardrails",
    ]
    assert ["git", "commit", "-m", "chore: restore demo baseline"] in cmds
    assert ["git", "push", "-u", "origin", "HEAD"] in cmds
    assert any(c[:3] == ["gh", "pr", "create"] for c in cmds)
    assert not any(c[:3] == ["gh", "workflow", "run"] for c in cmds)
    assert set(runner.cwds) == {INFRA}


def test_restore_dispatches_apply_when_no_diff():
    runner = FakeRunner(changes=False)
    result = demo.restore(INFRA, runner, now=NOW)
    assert result == "apply lanzado"
    assert ["gh", "workflow", "run", "apply.yml", "--ref", "main"] in runner.calls
    assert not any(c[:2] == ["git", "commit"] for c in runner.calls)
    assert not any(c[:2] == ["git", "push"] for c in runner.calls)


@pytest.mark.parametrize("changes", [True, False])
def test_restore_always_returns_to_main(changes):
    runner = FakeRunner(changes=changes)
    demo.restore(INFRA, runner, now=NOW)
    assert ["git", "switch", "main"] in runner.calls


def test_restore_returns_to_main_even_on_failure():
    runner = FakeRunner(changes=True)
    runner.fail_on = "git push"
    with pytest.raises(demo.DemoError):
        demo.restore(INFRA, runner, now=NOW)
    assert runner.calls[-1] == ["git", "switch", "main"]


def test_break_event_before_local_start_still_counts(ec2, cloudtrail, clock):
    skewed = _event("evt-skew", T0 - timedelta(seconds=30))
    with Stubber(ec2) as s_ec2, Stubber(cloudtrail) as s_ct:
        s_ec2.add_response("authorize_security_group_ingress", {}, _ssh_params())
        _lookup(s_ct, [skewed])
        assert demo.break_ssh(ec2, cloudtrail, SG, clock.now, clock.sleep) == "evt-skew"


def test_break_cloudtrail_failure_says_rule_is_open(ec2, cloudtrail, clock):
    with Stubber(ec2) as s_ec2, Stubber(cloudtrail) as s_ct:
        s_ec2.add_response("authorize_security_group_ingress", {}, _ssh_params())
        s_ct.add_client_error("lookup_events", service_error_code="AccessDenied")
        with pytest.raises(AwsUnavailable, match="La regla SSH ya está abierta"):
            demo.break_ssh(ec2, cloudtrail, SG, clock.now, clock.sleep)


def test_restore_warns_when_cannot_return_to_main(capsys):
    class Failing(FakeRunner):
        def __call__(self, cmd, cwd, env):
            if cmd == ["git", "switch", "main"]:
                self.calls.append(cmd)
                return 1, "", "error"
            return super().__call__(cmd, cwd, env)

    demo.restore(INFRA, Failing(changes=True), now=NOW)
    err = capsys.readouterr().err
    assert "sextant/restore-20261130-130509" in err
    assert "no he podido volver a main" in err


def test_main_reports_missing_program(monkeypatch, capsys):
    settings = Settings(anthropic_api_key=None, github_token=None, infra_dir=INFRA)

    def missing(cmd, cwd, env):
        raise FileNotFoundError(2, "No such file", "terraform")

    monkeypatch.setattr(demo, "load_settings", lambda: settings)
    monkeypatch.setattr(demo, "subprocess_runner", missing)
    assert demo.main(["break", "ssh"]) == 1
    captured = capsys.readouterr()
    assert "terraform" in captured.err
    assert "Traceback" not in captured.err
