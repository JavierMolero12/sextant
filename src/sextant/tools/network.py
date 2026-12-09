"""Tool: what a security group is attached to, and how exposed that makes it."""

import re
from typing import Any

from botocore.exceptions import ClientError

from sextant.aws import AwsUnavailable, guard_aws
from sextant.display import plural

# fullmatch, not match with $: "$" would also accept a trailing newline.
GROUP_ID = re.compile(r"sg-[0-9a-f]{8,17}")


def _interface(eni: dict) -> dict:
    # An Association can exist without a public IP (e.g. {"IpOwnerId": "amazon"}).
    association = eni.get("Association") or {}
    return {
        "id": eni["NetworkInterfaceId"],
        "description": eni.get("Description"),
        "public_ip": association.get("PublicIp"),
    }


def _interfaces(group_id: str, ec2: Any) -> list[dict]:
    """Every network interface that uses the group, following NextToken."""
    found: list[dict] = []
    token: str | None = None
    while True:
        params: dict[str, Any] = {"Filters": [{"Name": "group-id", "Values": [group_id]}]}
        if token:
            params["NextToken"] = token
        page = guard_aws(lambda p=params: ec2.describe_network_interfaces(**p))
        found.extend(_interface(eni) for eni in page.get("NetworkInterfaces", []))
        token = page.get("NextToken")
        if not token:
            return found


def _ensure_exists(group_id: str, ec2: Any) -> None:
    """Refuse a group that does not exist. Without this, an unknown id gives no interfaces and
    reads as "attached to nothing": a false conclusion with the look of evidence."""
    try:
        guard_aws(lambda: ec2.describe_security_groups(GroupIds=[group_id]))
    except AwsUnavailable as exc:
        cause = exc.__cause__
        if isinstance(cause, ClientError) and _code(cause) == "InvalidGroup.NotFound":
            region = ec2.meta.region_name
            raise ValueError(f"El grupo de seguridad {group_id} no existe en {region}") from cause
        raise  # any other AWS failure keeps the usual Spanish message


def _code(error: ClientError) -> str | None:
    return error.response.get("Error", {}).get("Code")


def get_security_group_usage(group_id: str, ec2: Any) -> dict:
    """Describe which network interfaces use `group_id` and how exposed the group is.

    Inputs:
        group_id: must match ``^sg-[0-9a-f]{8,17}$``; otherwise raise
            ``ValueError("«<valor>» no es un id de grupo de seguridad (sg-…)")``
            with the offending value in place of ``<valor>``.
        ec2: a boto3 EC2 client (read-only).

    First checks that the group exists (``describe_security_groups``): an unknown id raises
    ``ValueError("El grupo de seguridad <id> no existe en <región>")`` instead of reading as
    "attached to nothing".

    Queries ``describe_network_interfaces`` with
    ``Filters=[{"Name": "group-id", "Values": [group_id]}]``, following
    ``NextToken`` until there are no more pages. Wrap each AWS call in
    ``guard_aws`` like ``tools/cloudtrail.py`` does.

    Returns a dict with these keys:
        group_id: the id that was asked about.
        interfaces: one ``{"id", "description", "public_ip"}`` per interface,
            in the order AWS returned them. ``id`` is ``NetworkInterfaceId``,
            ``description`` is ``Description`` and ``public_ip`` is
            ``Association.PublicIp``; ``description`` and ``public_ip`` are
            None when AWS does not report them.
        exposure: ``"latente"`` if there are no interfaces, ``"inmediata"`` if
            at least one has a public IP, ``"interna"`` if there are
            interfaces but none has a public IP.
        summary: Spanish text, one of
            ``"No está conectado a nada: riesgo latente"``,
            ``"Conectado a <n> interfaces, <m> con IP pública: exposición inmediata"``,
            ``"Conectado a <n> interfaces sin IP pública"``
            («1 interfaz» when there is only one)
            (``<n>`` = all interfaces, ``<m>`` = those with a public IP).
    """
    if not GROUP_ID.fullmatch(group_id):
        raise ValueError(f"«{group_id}» no es un id de grupo de seguridad (sg-…)")

    _ensure_exists(group_id, ec2)
    interfaces = _interfaces(group_id, ec2)
    total = len(interfaces)
    public = sum(1 for i in interfaces if i["public_ip"])
    if total == 0:
        exposure, summary = "latente", "No está conectado a nada: riesgo latente"
    elif public:
        exposure = "inmediata"
        interfaces_text = plural(total, "interfaz", "interfaces")
        summary = f"Conectado a {interfaces_text}, {public} con IP pública: exposición inmediata"
    else:
        exposure = "interna"
        summary = f"Conectado a {plural(total, 'interfaz', 'interfaces')} sin IP pública"
    return {
        "group_id": group_id,
        "interfaces": interfaces,
        "exposure": exposure,
        "summary": summary,
    }
