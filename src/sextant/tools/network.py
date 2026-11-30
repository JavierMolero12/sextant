"""Tool: what a security group is attached to, and how exposed that makes it."""

from typing import Any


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
    raise NotImplementedError("Tarea 8: la escribe Javier")
