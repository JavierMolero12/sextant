"""Tools over sextant-infra: read Terraform files, propose a fix and open the PR."""

import difflib
import re
import secrets
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime

import yaml

from sextant.config import WRITABLE_PREFIXES
from sextant.display import ACCOUNT_ID
from sextant.github import GitHubClient, GitHubError

MAX_TITLE = 100
GUARDRAIL_KIND = "deny_security_group_ingress"
GUARDRAIL_FIELDS = ("id", "kind", "ports", "cidrs", "message")
MAX_PORT = 65535
# The message of a stale proposal must say "Vuelve a escanear": the web maps it to a 409.
FILE_CHANGED = "El fichero ha cambiado en main desde la propuesta. Vuelve a escanear."
FILE_EXISTS = "El fichero ya existe en main desde la propuesta. Vuelve a escanear."
PR_FOOTER = (
    "\n\n---\n*Abierto por sextant después de que una persona pulsara «Abrir Pull Request». "
    "No se aplica nada hasta que alguien revise y fusione este PR; "
    "después, la CI ejecuta terraform apply.*"
)


def read_terraform_file(path: str, github: GitHubClient) -> dict:
    """A file of sextant-infra. A file that is not there yet is a normal answer (the agent often
    checks whether a guardrail exists before proposing it), not an error."""
    found = github.get_file_or_none(path)
    if found is None:
        # A 404 for the whole repository (bad token, wrong name) must stay an error.
        github.branch_head("main")
        return {
            "path": path,
            "exists": False,
            "content": None,
            "summary": f"El fichero aún no existe: {path}",
        }
    content, _ = found
    lines = len(content.splitlines())
    return {
        "path": path,
        "exists": True,
        "content": content,
        "summary": f"Leído {path} ({lines} líneas)",
    }


def list_recent_commits(path: str, github: GitHubClient, limit: int = 5) -> dict:
    commits = github.list_commits(path, limit=limit)
    if commits:
        last = commits[0]
        summary = f"Último cambio: {last['short_sha']} «{last['message']}»"
    else:
        summary = f"Sin commits en {path}"
    return {"path": path, "commits": commits, "summary": summary}


# -- the fix: propose (no side effects) and open the PR (the only write) ---------------------


WRITABLE_FILE = re.compile(r"^(envs/demo/[^/]+\.tf|guardrails/[^/]+\.ya?ml)$")


def ensure_writable(path: str) -> str:
    """Return the path in POSIX form if it is an allowed file, else refuse.

    Allowed: envs/demo/<name>.tf and guardrails/<name>.yaml|.yml, with no subfolders. Never
    tfvars, lock files or scripts: a confused or prompt-injected model must not reach them.
    """
    clean = path.replace("\\", "/")
    parts = clean.split("/")
    refused = (
        clean.startswith("/")
        or re.match(r"^[A-Za-z]:", clean)
        or any(part in ("", ".", "..") for part in parts)
        or not clean.startswith(WRITABLE_PREFIXES)
        or not WRITABLE_FILE.fullmatch(clean)
    )
    if refused:
        raise ValueError(
            "Solo puedo proponer cambios en envs/demo/*.tf o en guardrails/*.yaml "
            f"(ruta recibida: {path})"
        )
    return clean


# -- redaction: the PR text goes to a public repo ---------------------------------------------

_ARN = re.compile(r"arn:aws:(?:sts|iam)::[\w+=,.@/:-]*[\w+=@/-]")
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
_PREFIX = re.compile(r"/(\d{1,2})(?!\d)")
_OPEN_WORLD = "0.0.0.0"


def redact(text: str, keep_cidrs: bool = False) -> str:
    """Hide ARNs, 12-digit account ids and IPv4 addresses.

    0.0.0.0 stays (it is the open-to-the-world rule, not a person's address). With keep_cidrs,
    a network block (10.0.0.0/16) stays too: in Terraform code that is config. A /32 is one
    host, usually a person's address, so it is hidden.
    """

    def ip(match: re.Match[str]) -> str:
        if match.group(0) == _OPEN_WORLD:
            return match.group(0)
        prefix = _PREFIX.match(text, match.end())
        if keep_cidrs and prefix and int(prefix.group(1)) < 32:
            return match.group(0)
        return "<ip>"

    text = _ARN.sub("<arn>", text)
    text = ACCOUNT_ID.sub("<account_id>", text)
    return _IPV4.sub(ip, text)


def _redact_new_lines(new_content: str, current: str) -> str:
    """Redact only the lines that are not already in the file: those are public on main already,
    and rewriting them (a bucket name with the account id, say) would change the infrastructure.
    """
    public = {line.strip() for line in current.splitlines()}
    lines = new_content.splitlines(keepends=True)
    return "".join(
        line if line.strip() in public else redact(line, keep_cidrs=True) for line in lines
    )


def _check_text(title: str, explanation: str) -> tuple[str, str]:
    title, explanation = title.strip(), explanation.strip()
    if not title or len(title) > MAX_TITLE:
        raise ValueError(f"El título del arreglo debe tener entre 1 y {MAX_TITLE} caracteres.")
    if not explanation:
        raise ValueError("Falta la explicación del arreglo.")
    return title, explanation


def _check_yaml(path: str, content: str) -> None:
    if not path.endswith((".yaml", ".yml")):
        return
    try:
        docs = list(yaml.safe_load_all(content))
    except yaml.YAMLError as exc:
        raise ValueError(f"El contenido propuesto no es YAML válido: {exc}") from exc
    if not path.startswith("guardrails/"):
        return
    if len(docs) != 1 or not isinstance(docs[0], dict):
        raise ValueError("Un guardrail debe ser un único documento YAML con campos.")
    guardrail = docs[0]
    missing = [f for f in GUARDRAIL_FIELDS if not guardrail.get(f)]
    if missing:
        raise ValueError(f"Al guardrail le faltan campos: {', '.join(missing)}.")
    if guardrail["kind"] != GUARDRAIL_KIND:
        raise ValueError(f"El campo kind del guardrail debe ser {GUARDRAIL_KIND}.")
    ports, cidrs = guardrail["ports"], guardrail["cidrs"]
    if not isinstance(ports, list) or not all(
        isinstance(p, int) and not isinstance(p, bool) and 0 <= p <= MAX_PORT for p in ports
    ):
        raise ValueError(
            f"El campo ports del guardrail debe ser una lista de números enteros entre 0 y {MAX_PORT}."
        )
    if not isinstance(cidrs, list) or not all(isinstance(c, str) and c.strip() for c in cidrs):
        raise ValueError("El campo cidrs del guardrail debe ser una lista de textos (CIDR).")


def _github_problem(exc: GitHubError, doing: str) -> ValueError:
    """Turn a GitHub failure into a clear Spanish ValueError."""
    if exc.status in (401, 403):
        return ValueError(
            f"No puedo {doing}: problema con el token o sus permisos de GitHub. {exc}"
        )
    return ValueError(f"No puedo {doing}: {exc}")


def terraform_fmt(text: str) -> str:
    """Format Terraform text with `terraform fmt -` (stdin in, formatted text out)."""
    try:
        result = subprocess.run(
            ["terraform", "fmt", "-"],
            check=False,
            input=text,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    except OSError as exc:
        raise ValueError(f"No puedo ejecutar terraform fmt: {exc}") from exc
    if result.returncode != 0:
        raise ValueError(f"terraform fmt falló: {result.stderr.strip()}")
    return result.stdout


def propose_fix(
    address: str,
    file_path: str,
    new_content: str,
    title: str,
    explanation: str,
    github: GitHubClient,
    fmt: Callable[[str], str],
    base: str = "main",
) -> dict:
    """Prepare a fix and its diff. Writes nothing: a person decides whether to open the PR.

    Only the format is checked here; the CI runs the full Terraform validation.
    """
    path = ensure_writable(file_path)
    title, explanation = _check_text(title, explanation)
    # Before the diff, so a person reviews exactly the text that will be posted publicly.
    title, explanation = redact(title), redact(explanation)
    try:
        # Check the repo is reachable first: a 404 from a bad token must not look like a new file.
        github.branch_head(base)
        existing = github.get_file_or_none(path)
    except GitHubError as exc:
        raise _github_problem(exc, f"leer {path} en {base}") from exc
    new_content = _redact_new_lines(new_content, existing[0] if existing else "")
    if path.endswith(".tf"):
        new_content = fmt(new_content)
    _check_yaml(path, new_content)

    if existing is None:
        current, blob_sha = "", None
        fromfile = "/dev/null"
    else:
        current, blob_sha = existing
        fromfile = f"a/{path}"
        if current.endswith("\n") and not new_content.endswith("\n"):
            new_content += "\n"
        if new_content == current:
            raise ValueError(f"La propuesta no cambia nada: el contenido es igual al de {base}.")
    diff = "".join(
        difflib.unified_diff(
            current.splitlines(keepends=True),
            new_content.splitlines(keepends=True),
            fromfile=fromfile,
            tofile=f"b/{path}",
        )
    )
    return {
        "address": address,
        "file_path": path,
        "new_content": new_content,
        "title": title,
        "explanation": explanation,
        "diff": diff,
        "base_blob_sha": blob_sha,
        "is_new_file": existing is None,
        "summary": f"Propuesta: {'crear' if existing is None else 'cambiar'} {path}",
    }


def open_pull_request(
    file_path: str,
    new_content: str,
    title: str,
    explanation: str,
    base_blob_sha: str | None,
    github: GitHubClient,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    base: str = "main",
    token: Callable[[], str] = lambda: secrets.token_hex(3),
) -> dict:
    """Open a PR with exactly the proposed change: new branch, one commit, PR against main."""
    path = ensure_writable(file_path)
    title, explanation = _check_text(title, explanation)
    _check_yaml(path, new_content)

    try:
        head = github.branch_head(base)
        existing = github.get_file_or_none(path, ref=head)
    except GitHubError as exc:
        raise _github_problem(exc, f"leer {path} en {base}") from exc
    if base_blob_sha is None:
        if existing is not None:
            raise ValueError(FILE_EXISTS)
    elif existing is None or existing[1] != base_blob_sha:
        raise ValueError(FILE_CHANGED)

    branch = f"sextant/fix-{now():%Y%m%d-%H%M%S}-{token()}"
    try:
        github.create_branch(branch, head)
    except GitHubError as exc:
        raise _github_problem(exc, "crear la rama del PR") from exc
    try:
        github.put_file(path, new_content, title, branch, base_blob_sha)
        pr = github.create_pull_request(title, explanation + PR_FOOTER, head=branch, base=base)
    except GitHubError as exc:
        try:  # do not leave an orphan branch behind; the original error matters more
            github.delete_branch(branch)
        except GitHubError:
            pass
        raise _github_problem(exc, "abrir el PR") from exc
    return {
        "number": pr["number"],
        "url": pr["url"],
        "branch": branch,
        "summary": f"PR #{pr['number']} abierto en sextant-infra",
    }
