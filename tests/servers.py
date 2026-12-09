"""The real MCP server, in memory, wired to fake AWS, fake GitHub and a fake Terraform runner."""

from datetime import UTC, datetime
from pathlib import Path

from github_fakes import REPO, FakeGitHub

from sextant.aws import AwsClients
from sextant.config import Settings
from sextant.github import GitHubClient
from sextant.mcp_server import build_server


class FakeCloudTrail:
    def __init__(self):
        self.calls: list[dict] = []

    def lookup_events(self, **params):
        self.calls.append(params)
        return {
            "Events": [
                {
                    "EventId": "e1",
                    "EventName": "AuthorizeSecurityGroupIngress",
                    "EventTime": datetime(2026, 11, 30, 10, 0, tzinfo=UTC),
                    "Username": "javi",
                    "ReadOnly": "false",
                    "CloudTrailEvent": "{}",
                }
            ]
        }


def server_with(
    aws_factory=None, github=None, token="t", runner=None, cloudtrail=None, lookback_hours=24
):
    settings = Settings(
        anthropic_api_key=None,
        github_token=token,
        infra_dir=Path("C:/infra"),
        lookback_hours=lookback_hours,
    )
    fake = github or FakeGitHub()
    cloud = cloudtrail or FakeCloudTrail()
    return build_server(
        settings,
        aws_factory=aws_factory or (lambda: AwsClients(ec2=None, cloudtrail=cloud)),
        github_factory=lambda: GitHubClient(REPO, token, transport=fake.transport()),
        runner=runner,
    )
