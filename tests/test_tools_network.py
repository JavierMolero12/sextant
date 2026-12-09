import boto3
import pytest
from botocore.stub import Stubber

from sextant.tools.network import get_security_group_usage

SG = "sg-0123456789abcdef0"


@pytest.fixture
def ec2():
    return boto3.client(
        "ec2", region_name="eu-north-1", aws_access_key_id="x", aws_secret_access_key="x"
    )


def _eni(eni_id, description=None, public_ip=None, association=None):
    eni = {"NetworkInterfaceId": eni_id}
    if description is not None:
        eni["Description"] = description
    if public_ip is not None:
        eni["Association"] = {"PublicIp": public_ip}
    elif association is not None:
        eni["Association"] = association
    return eni


def _params(**extra):
    return {"Filters": [{"Name": "group-id", "Values": [SG]}], **extra}


def _exists(stubber, group_id=SG):
    stubber.add_response(
        "describe_security_groups",
        {"SecurityGroups": [{"GroupId": group_id}]},
        {"GroupIds": [group_id]},
    )


def _run(ec2, responses, group_id=SG):
    with Stubber(ec2) as stubber:
        _exists(stubber, group_id)
        for expected, response in responses:
            stubber.add_response("describe_network_interfaces", response, expected)
        result = get_security_group_usage(group_id, ec2)
        stubber.assert_no_pending_responses()
    return result


def test_unattached_is_latent(ec2):
    result = _run(ec2, [(_params(), {"NetworkInterfaces": []})])

    assert result["group_id"] == SG
    assert result["interfaces"] == []
    assert result["exposure"] == "latente"
    assert result["summary"] == "No está conectado a nada: riesgo latente"


def test_public_ip_is_immediate(ec2):
    private = _eni("eni-0aaa1111", "Interfaz interna")
    public = _eni("eni-0bbb2222", "Servidor web", public_ip="203.0.113.10")
    result = _run(ec2, [(_params(), {"NetworkInterfaces": [private, public]})])

    assert result["exposure"] == "inmediata"
    assert result["interfaces"] == [
        {"id": "eni-0aaa1111", "description": "Interfaz interna", "public_ip": None},
        {"id": "eni-0bbb2222", "description": "Servidor web", "public_ip": "203.0.113.10"},
    ]
    assert result["summary"] == ("Conectado a 2 interfaces, 1 con IP pública: exposición inmediata")


def test_private_only_is_internal(ec2):
    first = _eni("eni-0aaa1111", "Base de datos")
    second = _eni("eni-0bbb2222")
    result = _run(ec2, [(_params(), {"NetworkInterfaces": [first, second]})])

    assert result["exposure"] == "interna"
    assert result["interfaces"] == [
        {"id": "eni-0aaa1111", "description": "Base de datos", "public_ip": None},
        {"id": "eni-0bbb2222", "description": None, "public_ip": None},
    ]
    assert result["summary"] == "Conectado a 2 interfaces sin IP pública"


def test_association_without_public_ip_is_not_public(ec2):
    # Real AWS can return an Association with no PublicIp, e.g. {"IpOwnerId": "amazon"}.
    amazon = _eni("eni-0aaa1111", "NAT", association={"IpOwnerId": "amazon"})
    result = _run(ec2, [(_params(), {"NetworkInterfaces": [amazon]})])

    assert result["interfaces"] == [{"id": "eni-0aaa1111", "description": "NAT", "public_ip": None}]
    assert result["exposure"] == "interna"
    assert result["summary"] == "Conectado a 1 interfaz sin IP pública"


def test_counts_all_and_public_interfaces(ec2):
    interfaces = [
        _eni("eni-0aaa1111", "Web 1", public_ip="203.0.113.10"),
        _eni("eni-0bbb2222", "Interna", association={"IpOwnerId": "amazon"}),
        _eni("eni-0ccc3333", "Web 2", public_ip="203.0.113.11"),
    ]
    result = _run(ec2, [(_params(), {"NetworkInterfaces": interfaces})])

    assert result["exposure"] == "inmediata"
    assert [i["public_ip"] for i in result["interfaces"]] == [
        "203.0.113.10",
        None,
        "203.0.113.11",
    ]
    assert result["summary"] == ("Conectado a 3 interfaces, 2 con IP pública: exposición inmediata")


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "sg-",
        "sg-123",  # fewer than 8 hex digits
        "sg-0123456789abcdef01",  # 18 hex digits, one too many
        "sg-0123456789ABCDEF0",  # uppercase is not valid
        "sg-0123456789abcdeg0",  # non-hex character
        "SG-0123456789abcdef0",
        "vpc-0123456789abcdef0",
        " sg-0123456789abcdef0",
        "sg-0123456789abcdef0\n",  # a trailing newline must not slip past the regex
    ],
)
def test_invalid_group_id_is_refused(ec2, bad):
    with Stubber(ec2) as stubber:
        with pytest.raises(ValueError) as exc:
            get_security_group_usage(bad, ec2)
        # Validation happens before any AWS call.
        stubber.assert_no_pending_responses()
    assert str(exc.value) == f"«{bad}» no es un id de grupo de seguridad (sg-…)"


def test_paginates(ec2):
    first = _eni("eni-0aaa1111", "Interna")
    second = _eni("eni-0bbb2222", "Pública", public_ip="198.51.100.7")
    result = _run(
        ec2,
        [
            (_params(), {"NetworkInterfaces": [first], "NextToken": "tok"}),
            (_params(NextToken="tok"), {"NetworkInterfaces": [second]}),
        ],
    )

    assert [i["id"] for i in result["interfaces"]] == ["eni-0aaa1111", "eni-0bbb2222"]
    assert result["interfaces"][1]["public_ip"] == "198.51.100.7"
    assert result["exposure"] == "inmediata"
    assert result["summary"] == ("Conectado a 2 interfaces, 1 con IP pública: exposición inmediata")


def test_a_group_that_does_not_exist_is_an_error_not_latent(ec2):
    # describe_network_interfaces with an unknown id returns an empty list, which would read as
    # "attached to nothing": a false conclusion that looks like evidence.
    with Stubber(ec2) as stubber:
        stubber.add_client_error(
            "describe_security_groups",
            service_error_code="InvalidGroup.NotFound",
            service_message=f"The security group '{SG}' does not exist",
            expected_params={"GroupIds": [SG]},
        )
        with pytest.raises(ValueError) as exc:
            get_security_group_usage(SG, ec2)
        stubber.assert_no_pending_responses()
    assert str(exc.value) == f"El grupo de seguridad {SG} no existe en eu-north-1"
