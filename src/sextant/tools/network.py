"""Tool: what a security group is attached to, and how exposed that makes it."""

import re
from typing import Any

from sextant.aws import guard_aws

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


def get_security_group_usage(group_id: str, ec2: Any) -> dict:
    """Describe which network interfaces use `group_id` and how exposed the group is.

    Inputs:
        group_id: must match ``^sg-[0-9a-f]{8,17}$``; otherwise raise
            ``ValueError("«<valor>» no es un id de grupo de seguridad (sg-…)")``
            with the offending value in place of ``<valor>``.
        ec2: a boto3 EC2 client (read-only).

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
            (``<n>`` = all interfaces, ``<m>`` = those with a public IP).
    """
    if not GROUP_ID.fullmatch(group_id):
        raise ValueError(f"«{group_id}» no es un id de grupo de seguridad (sg-…)")

    interfaces = _interfaces(group_id, ec2)
    total = len(interfaces)
    public = sum(1 for i in interfaces if i["public_ip"])
    if total == 0:
        exposure, summary = "latente", "No está conectado a nada: riesgo latente"
    elif public:
        exposure = "inmediata"
        summary = f"Conectado a {total} interfaces, {public} con IP pública: exposición inmediata"
    else:
        exposure, summary = "interna", f"Conectado a {total} interfaces sin IP pública"
    return {
        "group_id": group_id,
        "interfaces": interfaces,
        "exposure": exposure,
        "summary": summary,
    }
