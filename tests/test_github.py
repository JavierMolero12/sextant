import httpx
import pytest
from github_fakes import REPO, FakeGitHub, git_blob_sha

from sextant.github import GitHubClient, GitHubError

MAIN_TF = 'resource "aws_s3_bucket" "demo" {}\n'


def client_for(fake: FakeGitHub, token: str | None = None) -> GitHubClient:
    return GitHubClient(REPO, token, transport=fake.transport())


def test_list_commits_shapes_response():
    fake = FakeGitHub()
    fake.add_commit(
        "3f1c2a5" + "0" * 33,
        "fix(demo): close ssh ingress\n\nlonger body",
        {"envs/demo/main.tf": "-old\n+new"},
        "2026-11-04T17:00:00Z",
    )
    commits = client_for(fake).list_commits("envs/demo", limit=5)
    assert commits == [
        {
            "sha": "3f1c2a5" + "0" * 33,
            "short_sha": "3f1c2a5",
            "message": "fix(demo): close ssh ingress",
            "author": "github-actions[bot]",
            "date": "2026-11-04T17:00:00Z",
        }
    ]
    assert fake.requests[0].url.params["per_page"] == "5"


def test_get_file_decodes_base64():
    fake = FakeGitHub({"envs/demo/main.tf": MAIN_TF})
    text, blob_sha = client_for(fake).get_file("envs/demo/main.tf")
    assert text == MAIN_TF
    assert blob_sha == git_blob_sha(MAIN_TF)


def test_http_error_becomes_github_error_in_spanish():
    with pytest.raises(GitHubError, match="404") as err:
        client_for(FakeGitHub()).get_file("envs/demo/missing.tf")
    assert "GitHub respondió 404" in str(err.value)


def test_bad_token_explains_what_to_check():
    fake = FakeGitHub()
    fake.fail_with = (401, "Bad credentials")
    with pytest.raises(GitHubError, match="revisa GITHUB_TOKEN"):
        client_for(fake, token="wrong").list_commits("envs/demo")


def test_token_is_sent_only_when_present():
    fake = FakeGitHub({"a.yaml": "x"})
    client_for(fake).get_file("a.yaml")
    client_for(fake, token="secret").get_file("a.yaml")
    assert "authorization" not in fake.requests[0].headers
    assert fake.requests[1].headers["authorization"] == "Bearer secret"
    assert fake.requests[1].headers["x-github-api-version"] == "2022-11-28"


def test_network_failure_is_reported_in_spanish():
    def offline(request):
        raise httpx.ConnectError("no route to host")

    client = GitHubClient(REPO, None, transport=httpx.MockTransport(offline))
    with pytest.raises(GitHubError, match="No puedo conectar con GitHub"):
        client.list_commits("envs/demo")


def test_get_file_or_none_404():
    fake = FakeGitHub({"envs/demo/main.tf": MAIN_TF})
    github = client_for(fake)
    assert github.get_file_or_none("envs/demo/nope.tf") is None
    assert github.get_file_or_none("envs/demo/main.tf") == (MAIN_TF, git_blob_sha(MAIN_TF))


def test_get_file_or_none_still_raises_other_errors():
    fake = FakeGitHub()
    fake.fail_with = (403, "rate limited")
    with pytest.raises(GitHubError, match="403"):
        client_for(fake).get_file_or_none("envs/demo/main.tf")


def _with_feature_branch() -> tuple[FakeGitHub, GitHubClient]:
    fake = FakeGitHub({"envs/demo/main.tf": MAIN_TF})
    fake.heads["feature"] = "b" * 40
    fake.branches["feature"] = dict(fake.branches["main"])
    return fake, client_for(fake)


def test_put_file_without_sha_creates():
    fake, github = _with_feature_branch()
    commit = github.put_file("guardrails/no-ssh.yaml", "id: x\n", "add", "feature", None)
    assert "sha" not in fake.body(fake.writes()[-1])
    assert fake.branches["feature"]["guardrails/no-ssh.yaml"] == "id: x\n"
    assert commit == fake.heads["feature"]


def test_put_file_with_sha_updates():
    fake, github = _with_feature_branch()
    github.put_file("envs/demo/main.tf", "new\n", "edit", "feature", git_blob_sha(MAIN_TF))
    assert fake.branches["feature"]["envs/demo/main.tf"] == "new\n"


def test_list_workflow_runs_by_sha():
    fake = FakeGitHub()
    sha = "c" * 40
    fake.add_workflow_run(11, "apply", sha, status="in_progress", conclusion=None)
    fake.add_workflow_run(12, "other", "d" * 40)
    fake.add_workflow_run(13, "pr-check", sha, event="pull_request")
    runs = client_for(fake).list_workflow_runs(sha)
    assert runs == [
        {
            "id": 11,
            "name": "apply",
            "status": "in_progress",
            "conclusion": None,
            "url": f"https://github.com/{REPO}/actions/runs/11",
        }
    ]
    params = fake.requests[0].url.params
    assert params["head_sha"] == sha
    assert params["event"] == "push"


def test_user_agent_is_sextant():
    fake = FakeGitHub({"a.tf": "x"})
    client_for(fake).get_file("a.tf")
    assert fake.requests[0].headers["user-agent"] == "sextant"


def test_get_file_on_a_directory_is_a_clear_error():
    fake = FakeGitHub({"envs/demo/main.tf": MAIN_TF})
    with pytest.raises(GitHubError, match="no es un fichero"):
        client_for(fake).get_file("envs/demo")


def test_delete_branch():
    fake, github = _with_feature_branch()
    github.delete_branch("feature")
    assert "feature" not in fake.heads
