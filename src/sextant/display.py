"""How values are shown to a person: the page, the step summaries and the PR text."""

import re
from typing import Any

# A 12-digit AWS account id. Letters count as part of the token, so ids like
# ami-012345678901abcde are left alone.
ACCOUNT_ID = re.compile(r"(?<![0-9A-Za-z])\d{12}(?![0-9A-Za-z])")


def mask_account_ids(value: Any) -> Any:
    """Every account id in `value` (a string, or strings inside lists and dicts) shown as
    «…» plus its last 4 digits. The page never shows an account id in full."""
    if isinstance(value, str):
        return ACCOUNT_ID.sub(lambda m: f"…{m.group(0)[-4:]}", value)
    if isinstance(value, dict):
        return {key: mask_account_ids(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mask_account_ids(item) for item in value]
    return value


def plural(n: int, singular: str, plural_form: str) -> str:
    """«1 recurso distinto», «2 recursos distintos»: the noun agrees with the number."""
    return f"{n} {singular if n == 1 else plural_form}"


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_ASSUMED_ROLE = re.compile(r"arn:aws:sts::\d{12}:assumed-role/([^/]+)/(.+)")
_IAM_USER = re.compile(r"arn:aws:iam::\d{12}:user/(?:.+/)?([^/]+)")
_ROOT = re.compile(r"arn:aws:iam::\d{12}:root")
SESSION_NOTE = (
    "Es el id de una sesión (así registra AWS los inicios con aws login), "
    "no el nombre de una persona."
)


def _short_session(session: str) -> tuple[str, str | None]:
    """A UUID session name is shortened (first 8 and last 4) and explained; others stay."""
    if _UUID.fullmatch(session):
        return f"sesión {session[:8]}…{session[-4:]}", SESSION_NOTE
    return f"sesión {session}", None


def describe_identity(username: str | None, arn: str | None) -> dict:
    """Who made a change, as a person can read it: a label for the page and a note when the
    label needs one. The label never carries the account id."""
    who = {"kind": "desconocido", "label": "identidad desconocida", "role": None}
    who |= {"session": None, "note": None}
    if arn and (match := _ASSUMED_ROLE.fullmatch(arn)):
        role, session = match.groups()
        short, note = _short_session(session)
        return who | {
            "kind": "rol",
            "label": f"rol {role} · {short}",
            "role": role,
            "session": session,
            "note": note,
        }
    if arn and _ROOT.fullmatch(arn):
        return who | {"kind": "raiz", "label": "la cuenta raíz (root)"}
    if arn and (match := _IAM_USER.fullmatch(arn)):
        return who | {"kind": "usuario", "label": match.group(1)}
    if username and _UUID.fullmatch(username):
        short, note = _short_session(username)
        return who | {"kind": "sesion", "label": short, "session": username, "note": note}
    if username:
        return who | {"kind": "usuario", "label": username}
    if arn:  # another kind of ARN: shown without the account id
        return who | {"kind": "otro", "label": mask_account_ids(arn)}
    return who
