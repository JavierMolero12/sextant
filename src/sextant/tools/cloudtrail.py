"""Tool: who changed a resource recently, from CloudTrail management events."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sextant.aws import guard_aws
from sextant.display import describe_identity, plural

MAX_EVENTS = 50


def _parse_event(event: dict) -> dict:
    detail = json.loads(event.get("CloudTrailEvent") or "{}")
    identity = detail.get("userIdentity") or {}
    from_console = (
        detail.get("sessionCredentialFromConsole") == "true"
        or "console" in (detail.get("userAgent") or "").lower()
    )
    return {
        "event_id": event["EventId"],
        "event_name": event["EventName"],
        "time": event["EventTime"].isoformat(),
        "user": event.get("Username") or identity.get("arn"),
        # The same person, readable: a role and a short session id rather than a bare UUID.
        "who": describe_identity(event.get("Username"), identity.get("arn")),
        "source": "consola" if from_console else "cli/sdk",
        "source_ip": detail.get("sourceIPAddress"),
        "_when": event["EventTime"],
    }


def _lookup(cloudtrail: Any, resource_id: str, start: datetime, end: datetime) -> list[dict]:
    """Fetch raw events for the resource, following NextToken up to MAX_EVENTS."""
    raw: list[dict] = []
    token: str | None = None
    while len(raw) < MAX_EVENTS:
        params: dict[str, Any] = {
            "LookupAttributes": [{"AttributeKey": "ResourceName", "AttributeValue": resource_id}],
            "StartTime": start,
            "EndTime": end,
            "MaxResults": MAX_EVENTS,
        }
        if token:
            params["NextToken"] = token
        page = guard_aws(lambda p=params: cloudtrail.lookup_events(**p))
        raw.extend(page.get("Events", []))
        token = page.get("NextToken")
        if not token:
            break
    return raw[:MAX_EVENTS]


def get_resource_events(
    resource_id: str,
    cloudtrail: Any,
    hours: int,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict:
    """Write events (not reads) that touched `resource_id` in the last `hours`, newest first."""
    end = now()
    raw = _lookup(cloudtrail, resource_id, end - timedelta(hours=hours), end)
    parsed = [_parse_event(e) for e in raw if e.get("ReadOnly") != "true"]
    parsed.sort(key=lambda e: e["_when"], reverse=True)
    latest = parsed[0] if parsed else None
    events = [{k: v for k, v in e.items() if k != "_when"} for e in parsed]

    if latest is None:
        summary = (
            f"Sin cambios registrados en las últimas {hours} h. "
            "CloudTrail tarda unos 5 minutos en mostrar un cambio reciente."
        )
    else:
        summary = (
            f"{plural(len(events), 'cambio', 'cambios')}; el último: {latest['event_name']} por {latest['who']['label']} "
            f"({latest['source']}) a las {latest['_when'].strftime('%H:%M')}"
        )
    return {"resource_id": resource_id, "events": events, "summary": summary}
