import pytest

from sextant.display import describe_identity, mask_account_ids, plural


@pytest.mark.parametrize(
    ("n", "expected"),
    [(0, "0 recursos distintos"), (1, "1 recurso distinto"), (2, "2 recursos distintos")],
)
def test_plural_agrees_with_the_number(n, expected):
    assert plural(n, "recurso distinto", "recursos distintos") == expected


def test_mask_account_ids_keeps_the_last_four_digits():
    text = "arn:aws:iam::123456789012:user/ana en ami-012345678901abcde"
    assert mask_account_ids(text) == "arn:aws:iam::…9012:user/ana en ami-012345678901abcde"


def test_mask_account_ids_walks_lists_and_dicts():
    data = {"a": ["cuenta 123456789012"], "b": 123456789012, "c": None}
    assert mask_account_ids(data) == {"a": ["cuenta …9012"], "b": 123456789012, "c": None}


UUID = "04581448-a041-7078-6aca-533fc73c74ff"
SESSION_NOTE = (
    "Es el id de una sesión (así registra AWS los inicios con aws login), "
    "no el nombre de una persona."
)


def test_an_aws_login_session_is_shortened_and_explained():
    assert describe_identity(UUID, None) == {
        "kind": "sesion",
        "label": "sesión 04581448…74ff",
        "role": None,
        "session": UUID,
        "note": SESSION_NOTE,
    }


def test_an_assumed_role_shows_the_role_and_the_short_session():
    arn = f"arn:aws:sts::123456789012:assumed-role/AccountFullAccessRole/{UUID}"
    assert describe_identity(UUID, arn) == {
        "kind": "rol",
        "label": "rol AccountFullAccessRole · sesión 04581448…74ff",
        "role": "AccountFullAccessRole",
        "session": UUID,
        "note": SESSION_NOTE,
    }


def test_an_assumed_role_with_a_readable_session_keeps_it():
    arn = "arn:aws:sts::123456789012:assumed-role/sextant-readonly/javi@example.com"
    who = describe_identity(None, arn)
    assert who["label"] == "rol sextant-readonly · sesión javi@example.com"
    assert who["note"] is None


def test_an_iam_user_is_its_name():
    who = describe_identity("ana", "arn:aws:iam::123456789012:user/ana")
    assert (who["kind"], who["label"], who["note"]) == ("usuario", "ana", None)


def test_root_is_said_plainly():
    who = describe_identity("root", "arn:aws:iam::123456789012:root")
    assert (who["kind"], who["label"]) == ("raiz", "la cuenta raíz (root)")


def test_nobody_known():
    who = describe_identity(None, None)
    assert (who["kind"], who["label"]) == ("desconocido", "identidad desconocida")


def test_no_label_carries_the_account_id():
    arn = "arn:aws:sts::123456789012:federated-user/ana"
    assert "123456789012" not in describe_identity(None, arn)["label"]
