import re
import subprocess
from datetime import UTC, datetime

import pytest
from github_fakes import REPO, FakeGitHub, git_blob_sha

from sextant.github import GitHubClient, GitHubError
from sextant.tools import infra
from sextant.tools.infra import (
    FILE_CHANGED,
    FILE_EXISTS,
    PR_FOOTER,
    ensure_writable,
    list_recent_commits,
    open_pull_request,
    propose_fix,
    read_terraform_file,
    terraform_fmt,
)

TF_PATH = "envs/demo/main.tf"
TF_CURRENT = 'resource "aws_security_group" "web" {\n  name = "web"\n}\n'
TF_FIXED = TF_CURRENT.replace('"web"\n', '"web-fixed"\n')
GUARDRAIL_PATH = "guardrails/no-ssh.yaml"
GUARDRAIL = (
    "id: no-ssh-from-internet\n"
    "kind: deny_security_group_ingress\n"
    "ports: [22]\n"
    "cidrs: [0.0.0.0/0]\n"
    "message: SSH no debe estar abierto a Internet.\n"
)
TITLE = "Cerrar SSH al mundo"
WHY = "El puerto 22 estaba abierto a 0.0.0.0/0."


def fixed_clock() -> datetime:
    return datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)


def fixed_token() -> str:
    return "abc123"


def no_fmt(text: str) -> str:
    return text


def setup() -> tuple[FakeGitHub, GitHubClient]:
    fake = FakeGitHub({TF_PATH: TF_CURRENT, "envs/prod/main.tf": "x\n"})
    return fake, GitHubClient(REPO, "token", transport=fake.transport())


def propose(path, content, github, address="aws_security_group.web", fmt=no_fmt):
    return propose_fix(address, path, content, TITLE, WHY, github, fmt)


@pytest.mark.parametrize(
    "path",
    [
        "envs/prod/main.tf",
        "bootstrap/main.tf",
        "../envs/demo/main.tf",
        "/envs/demo/x.tf",
        "C:/envs/demo/x.tf",
        "envs/demo/../../x",
        "ci/check_guardrails.py",
        "envs/demo/terraform.tfvars",
        "envs/demo/x.auto.tfvars",
        "envs/demo/.terraform.lock.hcl",
        "guardrails/x.py",
        "envs/demo/sub/x.tf",
        "guardrails/sub/x.yaml",
    ],
)
def test_ensure_writable_refuses(path):
    with pytest.raises(ValueError, match="Solo puedo proponer cambios en"):
        ensure_writable(path)


def test_ensure_writable_accepts():
    assert ensure_writable("envs/demo/main.tf") == "envs/demo/main.tf"
    assert ensure_writable("guardrails\\no-ssh.yaml") == "guardrails/no-ssh.yaml"


def test_ensure_writable_accepts_yml_too():
    assert ensure_writable("guardrails/no-ssh.yml") == "guardrails/no-ssh.yml"


def test_read_terraform_file_and_commits():
    fake, github = setup()
    fake.add_commit("a1b2c3d" + "0" * 33, "feat: demo", {TF_PATH: "+x"}, "2026-11-30T10:00:00Z")
    read = read_terraform_file(TF_PATH, github)
    assert read["content"] == TF_CURRENT
    assert read["path"] == TF_PATH
    commits = list_recent_commits("envs/demo", github)
    assert commits["commits"][0]["short_sha"] == "a1b2c3d"
    assert "a1b2c3d" in commits["summary"]


def test_reading_a_file_that_does_not_exist_yet_is_a_normal_result():
    # The agent checks whether the guardrail is already there: a 404 is an answer, not a failure.
    _, github = setup()
    read = read_terraform_file(GUARDRAIL_PATH, github)
    assert read == {
        "path": GUARDRAIL_PATH,
        "exists": False,
        "content": None,
        "summary": f"El fichero aún no existe: {GUARDRAIL_PATH}",
    }


def test_reading_an_existing_file_says_it_exists():
    _, github = setup()
    assert read_terraform_file(TF_PATH, github)["exists"] is True


def test_reading_from_an_unreachable_repo_is_still_an_error():
    # A 404 for the whole repo (bad token, wrong name) must not look like a missing file.
    fake, github = setup()
    fake.fail_with = (404, "Not Found")
    with pytest.raises(GitHubError, match="404"):
        read_terraform_file(GUARDRAIL_PATH, github)


def test_propose_new_guardrail_file():
    fake, github = setup()
    result = propose(GUARDRAIL_PATH, GUARDRAIL, github, address="guardrails.no-ssh")
    assert fake.writes() == []
    assert all(r.method == "GET" for r in fake.requests)
    assert result["base_blob_sha"] is None
    assert result["is_new_file"] is True
    assert result["address"] == "guardrails.no-ssh"
    assert "+id: no-ssh-from-internet" in result["diff"]
    assert result["diff"].startswith(f"--- /dev/null\n+++ b/{GUARDRAIL_PATH}\n")


def test_propose_existing_file_has_blob_sha_and_diff():
    fake, github = setup()
    result = propose(TF_PATH, TF_FIXED, github)
    assert fake.writes() == []
    assert result["is_new_file"] is False
    assert result["base_blob_sha"] == git_blob_sha(TF_CURRENT)
    assert '-  name = "web"' in result["diff"]
    assert '+  name = "web-fixed"' in result["diff"]
    assert result["summary"] == f"Propuesta: cambiar {TF_PATH}"
    assert set(result) == {
        "address",
        "file_path",
        "new_content",
        "title",
        "explanation",
        "diff",
        "base_blob_sha",
        "is_new_file",
        "summary",
    }


@pytest.mark.parametrize(
    "missing",
    ["ports", "cidrs", "message", "id", "kind"],
)
def test_propose_invalid_guardrail_is_refused(missing):
    _, github = setup()
    lines = [line for line in GUARDRAIL.splitlines() if not line.startswith(f"{missing}:")]
    with pytest.raises(ValueError, match=missing):
        propose(GUARDRAIL_PATH, "\n".join(lines) + "\n", github)


def test_propose_guardrail_wrong_kind_is_refused():
    _, github = setup()
    with pytest.raises(ValueError, match="kind"):
        propose(GUARDRAIL_PATH, GUARDRAIL.replace("deny_security_group_ingress", "other"), github)


def test_propose_broken_yaml_is_refused():
    _, github = setup()
    with pytest.raises(ValueError, match="no es YAML válido"):
        propose(GUARDRAIL_PATH, "id: [unclosed\n", github)


def test_propose_tf_is_formatted():
    _, github = setup()
    result = propose(TF_PATH, TF_FIXED, github, fmt=lambda text: text + "# formatted\n")
    assert "# formatted" in result["new_content"]
    assert "+# formatted" in result["diff"]


def test_propose_tf_fmt_failure_is_a_value_error():
    _, github = setup()

    def broken(text: str) -> str:
        raise ValueError("terraform fmt falló: Argument or block definition required")

    with pytest.raises(ValueError, match="terraform fmt falló"):
        propose(TF_PATH, TF_FIXED, github, fmt=broken)


def test_propose_no_change_is_refused():
    _, github = setup()
    with pytest.raises(ValueError, match="La propuesta no cambia nada"):
        propose(TF_PATH, TF_CURRENT, github)


def test_propose_refuses_unwritable_path_without_requests():
    fake, github = setup()
    with pytest.raises(ValueError):
        propose("envs/prod/main.tf", "x: 2\n", github)
    assert fake.requests == []


def test_open_pr_creates_new_file():
    fake, github = setup()
    result = open_pull_request(
        GUARDRAIL_PATH, GUARDRAIL, TITLE, WHY, None, github, now=fixed_clock, token=fixed_token
    )
    branch = "sextant/fix-20261130-120000-abc123"
    puts = [r for r in fake.writes() if r.method == "PUT"]
    assert len(puts) == 1
    assert fake.body(puts[0])["branch"] == branch
    assert "sha" not in fake.body(puts[0])
    pulls = [r for r in fake.writes() if r.url.path.endswith("/pulls")]
    pr_body = fake.body(pulls[0])
    assert pr_body["base"] == "main"
    assert pr_body["head"] == branch
    assert pr_body["body"] == WHY + PR_FOOTER
    assert pr_body["body"].endswith("después, la CI ejecuta terraform apply.*")
    assert GUARDRAIL_PATH not in fake.branches["main"]
    assert fake.branches[branch][GUARDRAIL_PATH] == GUARDRAIL
    assert result == {
        "number": 7,
        "url": f"https://github.com/{REPO}/pull/7",
        "branch": branch,
        "summary": "PR #7 abierto en sextant-infra",
    }


def test_open_pr_updates_existing_file():
    fake, github = setup()
    open_pull_request(
        TF_PATH,
        TF_FIXED,
        TITLE,
        WHY,
        git_blob_sha(TF_CURRENT),
        github,
        now=fixed_clock,
        token=fixed_token,
    )
    assert fake.branches["sextant/fix-20261130-120000-abc123"][TF_PATH] == TF_FIXED
    assert fake.branches["main"][TF_PATH] == TF_CURRENT


def test_open_pr_refuses_if_file_changed():
    fake, github = setup()
    stale = git_blob_sha(TF_CURRENT)
    fake.branches["main"][TF_PATH] = TF_CURRENT + "# someone else\n"
    with pytest.raises(ValueError, match="ha cambiado en main"):
        open_pull_request(
            TF_PATH, TF_FIXED, TITLE, WHY, stale, github, now=fixed_clock, token=fixed_token
        )
    assert fake.writes() == []


def test_open_pr_refuses_if_new_file_now_exists():
    fake, github = setup()
    fake.branches["main"][GUARDRAIL_PATH] = GUARDRAIL
    with pytest.raises(
        ValueError,
        match="El fichero ya existe en main desde la propuesta. Vuelve a escanear.",
    ):
        open_pull_request(
            GUARDRAIL_PATH, GUARDRAIL, TITLE, WHY, None, github, now=fixed_clock, token=fixed_token
        )
    assert fake.writes() == []


def test_open_pr_refuses_if_existing_file_was_deleted():
    fake, github = setup()
    stale = git_blob_sha(TF_CURRENT)
    del fake.branches["main"][TF_PATH]
    with pytest.raises(ValueError, match="ha cambiado en main"):
        open_pull_request(
            TF_PATH, TF_FIXED, TITLE, WHY, stale, github, now=fixed_clock, token=fixed_token
        )
    assert fake.writes() == []


def test_open_pr_rejects_paths_outside_whitelist_before_any_request():
    fake, github = setup()
    with pytest.raises(ValueError):
        open_pull_request("envs/prod/main.tf", "x: 2\n", TITLE, WHY, "sha", github)
    assert fake.requests == []


def test_terraform_fmt_pipes_text_through_terraform(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["input"] = kwargs["input"]
        return subprocess.CompletedProcess(cmd, 0, stdout="formatted\n", stderr="")

    monkeypatch.setattr(infra.subprocess, "run", fake_run)
    assert terraform_fmt("raw") == "formatted\n"
    assert seen["cmd"] == ["terraform", "fmt", "-"]
    assert seen["input"] == "raw"


def test_terraform_fmt_failure_raises_value_error(monkeypatch):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 2, stdout="", stderr="Error: bad block")

    monkeypatch.setattr(infra.subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="Error: bad block"):
        terraform_fmt("raw")


def test_terraform_fmt_missing_binary_raises_value_error(monkeypatch):
    def fake_run(cmd, **kwargs):
        raise FileNotFoundError("terraform")

    monkeypatch.setattr(infra.subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="terraform"):
        terraform_fmt("raw")


def test_open_pr_branches_from_main_head_and_checks_file_at_that_ref():
    fake, github = setup()
    fake.heads["main"] = "e" * 40
    open_pull_request(
        TF_PATH,
        TF_FIXED,
        TITLE,
        WHY,
        git_blob_sha(TF_CURRENT),
        github,
        now=fixed_clock,
        token=fixed_token,
    )
    refs = [r for r in fake.writes() if r.url.path.endswith("/git/refs")]
    assert fake.body(refs[0])["sha"] == "e" * 40
    reads = [r for r in fake.requests if "/contents/" in r.url.path and r.method == "GET"]
    assert reads[0].url.params["ref"] == "e" * 40


def test_open_pr_deletes_branch_when_put_file_fails():
    fake, github = setup()
    fake.fail_on[("PUT", "/contents/")] = (500, "boom")
    with pytest.raises(ValueError, match="abrir el PR"):
        open_pull_request(
            TF_PATH,
            TF_FIXED,
            TITLE,
            WHY,
            git_blob_sha(TF_CURRENT),
            github,
            now=fixed_clock,
            token=fixed_token,
        )
    assert "sextant/fix-20261130-120000-abc123" not in fake.heads
    assert any(r.method == "DELETE" for r in fake.requests)


def test_open_pr_deletes_branch_when_pull_request_fails():
    fake, github = setup()
    fake.fail_on[("POST", "/pulls")] = (422, "nope")
    with pytest.raises(ValueError, match="422"):
        open_pull_request(
            TF_PATH,
            TF_FIXED,
            TITLE,
            WHY,
            git_blob_sha(TF_CURRENT),
            github,
            now=fixed_clock,
            token=fixed_token,
        )
    assert "sextant/fix-20261130-120000-abc123" not in fake.heads


def test_open_pr_surfaces_original_error_if_cleanup_fails():
    fake, github = setup()
    fake.fail_on[("PUT", "/contents/")] = (500, "boom")
    fake.fail_on[("DELETE", "/git/refs/")] = (500, "cleanup boom")
    with pytest.raises(ValueError, match="boom") as err:
        open_pull_request(
            TF_PATH,
            TF_FIXED,
            TITLE,
            WHY,
            git_blob_sha(TF_CURRENT),
            github,
            now=fixed_clock,
            token=fixed_token,
        )
    assert "cleanup" not in str(err.value)


def test_open_pr_wraps_auth_errors_as_token_problem():
    fake, github = setup()
    fake.fail_with = (401, "Bad credentials")
    with pytest.raises(ValueError, match="token o sus permisos"):
        open_pull_request(
            TF_PATH,
            TF_FIXED,
            TITLE,
            WHY,
            git_blob_sha(TF_CURRENT),
            github,
            now=fixed_clock,
            token=fixed_token,
        )
    assert fake.writes() == []


def test_propose_repo_404_is_an_error_not_a_new_file():
    fake, github = setup()
    fake.fail_with = (404, "Not Found")
    with pytest.raises(ValueError, match="404"):
        propose(GUARDRAIL_PATH, GUARDRAIL, github)


# -- redaction of what goes into the public PR (M1) -------------------------------------------


def test_propose_redacts_account_ids_ips_and_arns():
    _, github = setup()
    arn = "arn:aws:sts::123456789012:assumed-role/AccountFullAccessRole/javi@example.com"
    iam = "arn:aws:iam::123456789012:user/javi"
    result = propose_fix(
        "aws_security_group.web",
        TF_PATH,
        TF_FIXED + f"# changed by {arn} from 203.0.113.7\n# also {iam}.\n",
        "Cierra SSH (cuenta 123456789012, IP 198.51.100.4)",
        f"Lo abrió {arn} desde 203.0.113.7 en la cuenta 123456789012 ({iam}).",
        github,
        no_fmt,
    )
    for text in (result["title"], result["explanation"], result["new_content"], result["diff"]):
        assert "123456789012" not in text
        assert "203.0.113.7" not in text
        assert "198.51.100.4" not in text
        assert "AccountFullAccessRole" not in text
        assert "javi" not in text
    assert "<account_id>" in result["title"] and "<ip>" in result["title"]
    assert "<arn>" in result["explanation"] and "<ip>" in result["explanation"]
    assert "# changed by <arn> from <ip>" in result["new_content"]
    assert "# also <arn>." in result["new_content"]


def test_redaction_keeps_longer_digit_runs_and_open_cidr():
    _, github = setup()
    content = TF_FIXED + "# 1234567890123 and 12345678901 stay; cidr 0.0.0.0/0 stays\n"
    result = propose(TF_PATH, content, github)
    assert result["new_content"] == content


def test_redaction_keeps_cidr_blocks_in_content_but_not_free_ips():
    _, github = setup()
    content = TF_FIXED + '# cidr_blocks = ["10.0.0.0/16"]\n# seen from 203.0.113.7\n'
    result = propose(TF_PATH, content, github)
    assert '["10.0.0.0/16"]' in result["new_content"]
    assert "203.0.113.7" not in result["new_content"]
    assert "seen from <ip>" in result["new_content"]


def test_redaction_leaves_ids_glued_to_letters_alone():
    _, github = setup()
    content = TF_FIXED + 'ami = "ami-012345678901abcde"\n'
    result = propose(TF_PATH, content, github)
    assert result["new_content"] == content


def test_redaction_skips_lines_already_public_in_the_file():
    fake, github = setup()
    fake.branches["main"][TF_PATH] = TF_CURRENT + 'bucket = "datos-123456789012"\n'
    content = TF_FIXED + 'bucket = "datos-123456789012"\n# new: 123456789012\n'
    result = propose(TF_PATH, content, github)
    assert 'bucket = "datos-123456789012"' in result["new_content"]
    assert "# new: <account_id>" in result["new_content"]


def test_redaction_hides_single_host_cidrs():
    _, github = setup()
    content = TF_FIXED + '# cidr_blocks = ["203.0.113.7/32", "10.0.0.0/16"]\n'
    result = propose(TF_PATH, content, github)
    assert "203.0.113.7" not in result["new_content"]
    assert '"<ip>/32", "10.0.0.0/16"' in result["new_content"]


def test_ensure_writable_refuses_trailing_newline():
    with pytest.raises(ValueError, match="Solo puedo proponer cambios en"):
        ensure_writable("envs/demo/x.tf\n")


def test_normal_tf_content_is_unchanged_by_redaction():
    _, github = setup()
    content = (
        'resource "aws_security_group" "web" {\n  name = "web-fixed"\n'
        '  cidr_blocks = ["0.0.0.0/0"]\n  from_port = 443\n}\n'
    )
    result = propose(TF_PATH, content, github)
    assert result["new_content"] == content
    assert result["title"] == TITLE and result["explanation"] == WHY


# -- the configured branch, unique PR branches, the "Vuelve a escanear" wording ----------------


def test_propose_uses_the_configured_base_branch():
    fake, github = setup()
    fake.branches["develop"] = {TF_PATH: TF_CURRENT}
    fake.heads["develop"] = "d" * 40
    result = propose_fix("a.b", TF_PATH, TF_FIXED, TITLE, WHY, github, no_fmt, base="develop")
    assert result["is_new_file"] is False
    refs = [r.url.path for r in fake.requests if "/git/ref/heads/" in r.url.path]
    assert refs == [f"/repos/{REPO}/git/ref/heads/develop"]


def test_propose_wraps_a_missing_base_branch_with_its_name():
    _, github = setup()
    with pytest.raises(ValueError, match="en nope"):
        propose_fix("a.b", TF_PATH, TF_FIXED, TITLE, WHY, github, no_fmt, base="nope")


def test_two_prs_in_the_same_second_get_different_branches():
    fake, github = setup()
    sha = git_blob_sha(TF_CURRENT)
    tokens = iter(["aaaaaa", "bbbbbb"])
    for _ in range(2):
        open_pull_request(
            TF_PATH, TF_FIXED, TITLE, WHY, sha, github, now=fixed_clock, token=lambda: next(tokens)
        )
    assert "sextant/fix-20261130-120000-aaaaaa" in fake.heads
    assert "sextant/fix-20261130-120000-bbbbbb" in fake.heads


def test_default_branch_suffix_is_random():
    _fake, github = setup()
    result = open_pull_request(
        TF_PATH, TF_FIXED, TITLE, WHY, git_blob_sha(TF_CURRENT), github, now=fixed_clock
    )
    assert re.fullmatch(r"sextant/fix-20261130-120000-[0-9a-f]{6}", result["branch"])


def test_stale_messages_say_vuelve_a_escanear():
    assert FILE_CHANGED.endswith("Vuelve a escanear.")
    assert FILE_EXISTS.endswith("Vuelve a escanear.")
    fake, github = setup()
    stale = git_blob_sha(TF_CURRENT)
    fake.branches["main"][TF_PATH] = TF_CURRENT + "# someone else\n"
    with pytest.raises(ValueError) as err:
        open_pull_request(TF_PATH, TF_FIXED, TITLE, WHY, stale, github, now=fixed_clock)
    assert str(err.value) == FILE_CHANGED


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ports", "[22, ssh]"),
        ("ports", "[22.5]"),
        ("ports", "[-1]"),
        ("ports", "[70000]"),
        ("ports", "22"),
        ("ports", "[true]"),
        ("cidrs", "[10]"),
        ("cidrs", "0.0.0.0/0"),
        ("cidrs", "[[a]]"),
    ],
)
def test_guardrail_ports_and_cidrs_are_validated(field, value):
    _, github = setup()
    lines = [
        f"{field}: {value}" if line.startswith(f"{field}:") else line
        for line in GUARDRAIL.splitlines()
    ]
    with pytest.raises(ValueError, match=field):
        propose(GUARDRAIL_PATH, "\n".join(lines) + "\n", github)


def test_guardrail_with_valid_ports_and_cidrs_passes():
    _, github = setup()
    content = GUARDRAIL.replace("[22]", "[0, 22, 65535]").replace(
        "[0.0.0.0/0]", '["0.0.0.0/0", "::/0"]'
    )
    assert propose(GUARDRAIL_PATH, content, github)["is_new_file"] is True
