"""AWS clients (read-only profile) and a guard that turns AWS failures into Spanish errors."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    NoCredentialsError,
    ProfileNotFound,
)

from sextant.config import Settings



@dataclass(frozen=True)
class AwsClients:
    ec2: Any
    cloudtrail: Any


class AwsUnavailable(Exception):
    """AWS could not be queried; the message is in Spanish and meant for the user."""


def aws_clients(settings: Settings) -> AwsClients:
    """Build the boto3 clients for the configured (read-only) profile and region."""
    session = boto3.Session(profile_name=settings.aws_profile, region_name=settings.aws_region)
    return AwsClients(ec2=session.client("ec2"), cloudtrail=session.client("cloudtrail"))


def guard_aws[T](call: Callable[[], T]) -> T:
    """Run `call`, converting botocore failures into AwsUnavailable (Spanish message)."""
    try:
        return call()
    except ProfileNotFound as exc:
        profile = getattr(exc, "kwargs", {}).get("profile")
        name = f" «{profile}»" if profile else ""
        raise AwsUnavailable(
            f"No encuentro el perfil de AWS{name}: revisa ~/.aws/config"
        ) from exc
    except NoCredentialsError as exc:
        raise AwsUnavailable(
            "No hay credenciales de AWS: revisa el perfil en ~/.aws y que la sesión no haya caducado"
        ) from exc
    except EndpointConnectionError as exc:
        raise AwsUnavailable("No puedo conectar con AWS: revisa tu conexión a internet") from exc
    except ClientError as exc:
        action = exc.operation_name or "desconocida"
        code = exc.response.get("Error", {}).get("Code", "error desconocido")
        raise AwsUnavailable(
            f"AWS ha rechazado la acción {action} ({code}): "
            "revisa los permisos del perfil y que la sesión no haya caducado"
        ) from exc
