import json
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from botocore.stub import ANY, Stubber

from sextant.aws import AwsUnavailable, guard_aws
from sextant.tools.cloudtrail import get_resource_events

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
SG = "sg-0123456789abcdef0"


@pytest.fixture
def cloudtrail():
    return boto3.client(
        "cloudtrail", region_name="eu-north-1", aws_access_key_id="x", aws_secret_access_key="x"
    )


def _event(event_id, name, when, user="demo-user", read_only="false", console=False, ip="1.2.3.4"):
    detail = {
        "userIdentity": {"arn": f"arn:aws:iam::123456789012:user/{user}"},
        "userAgent": "console.ec2.amazonaws.com" if console else "aws-cli/2.0",
        "sourceIPAddress": ip,
    }
    event = {
        "EventId": event_id,
        "EventName": name,
        "ReadOnly": read_only,
        "EventTime": when,
        "Resources": [{"ResourceName": SG}],
        "CloudTrailEvent": json.dumps(detail),
    }
    if user:
        event["Username"] = user
    return event


def _params(**extra):
    return {
        "LookupAttributes": [{"AttributeKey": "ResourceName", "AttributeValue": SG}],
        "StartTime": NOW - timedelta(hours=24),
        "EndTime": NOW,
        "MaxResults": ANY,
        **extra,
    }


def _run(cloudtrail, responses):
    with Stubber(cloudtrail) as stubber:
        for expected, response in responses:
            stubber.add_response("lookup_events", response, expected)
        result = get_resource_events(SG, cloudtrail, 24, now=lambda: NOW)
        stubber.assert_no_pending_responses()
    return result


def test_events_are_parsed_newest_first(cloudtrail):
    older = _event("e1", "CreateSecurityGroup", NOW - timedelta(hours=5), user="ana")
    newer = _event("e2", "AuthorizeSecurityGroupIngress", NOW - timedelta(minutes=30), console=True)
    result = _run(cloudtrail, [(_params(), {"Events": [older, newer]})])

    assert result["resource_id"] == SG
    assert [e["event_id"] for e in result["events"]] == ["e2", "e1"]
    first = result["events"][0]
    assert first["event_name"] == "AuthorizeSecurityGroupIngress"
    assert first["user"] == "demo-user"
    assert first["source"] == "consola"
    assert first["source_ip"] == "1.2.3.4"
    assert first["time"] == "2026-11-30T11:30:00+00:00"
    assert result["events"][1]["source"] == "cli/sdk"
    assert "demo-user" in result["summary"]
    assert result["summary"].startswith("2 cambios; el último: AuthorizeSecurityGroupIngress")
    assert "11:30" in result["summary"]


def test_one_event_agrees_in_number(cloudtrail):
    event = _event("e1", "AuthorizeSecurityGroupIngress", NOW - timedelta(minutes=30))
    result = _run(cloudtrail, [(_params(), {"Events": [event]})])
    assert result["summary"].startswith("1 cambio; el último: AuthorizeSecurityGroupIngress")


def test_user_falls_back_to_arn(cloudtrail):
    event = _event("e1", "DeleteSecurityGroup", NOW - timedelta(hours=1), user=None)
    result = _run(cloudtrail, [(_params(), {"Events": [event]})])
    assert result["events"][0]["user"] == "arn:aws:iam::123456789012:user/None"


def test_read_only_events_are_dropped(cloudtrail):
    reads = _event("r1", "DescribeSecurityGroups", NOW - timedelta(hours=1), read_only="true")
    write = _event("w1", "RevokeSecurityGroupIngress", NOW - timedelta(hours=2))
    result = _run(cloudtrail, [(_params(), {"Events": [reads, write]})])
    assert [e["event_id"] for e in result["events"]] == ["w1"]


def test_paginates_with_next_token(cloudtrail):
    first = _event("e1", "CreateSecurityGroup", NOW - timedelta(hours=3))
    second = _event("e2", "ModifySecurityGroupRules", NOW - timedelta(hours=1))
    result = _run(
        cloudtrail,
        [
            (_params(), {"Events": [first], "NextToken": "tok"}),
            (_params(NextToken="tok"), {"Events": [second]}),
        ],
    )
    assert [e["event_id"] for e in result["events"]] == ["e2", "e1"]


def test_stops_at_fifty_events(cloudtrail):
    events = [_event(f"e{i}", "CreateTags", NOW - timedelta(minutes=i)) for i in range(50)]
    result = _run(cloudtrail, [(_params(), {"Events": events, "NextToken": "more"})])
    assert len(result["events"]) == 50


def test_no_events_mentions_delay(cloudtrail):
    result = _run(cloudtrail, [(_params(), {"Events": []})])
    assert result["events"] == []
    assert "5 minutos" in result["summary"]
    assert "24 h" in result["summary"]


def test_access_denied_becomes_aws_unavailable(cloudtrail):
    with Stubber(cloudtrail) as stubber:
        stubber.add_client_error("lookup_events", service_error_code="AccessDenied")
        with pytest.raises(AwsUnavailable) as exc:
            get_resource_events(SG, cloudtrail, 24, now=lambda: NOW)
    message = str(exc.value)
    assert "LookupEvents" in message
    assert "AWS" in message


def test_guard_aws_passes_value_through():
    assert guard_aws(lambda: 42) == 42


def test_each_event_says_who_in_a_readable_way(cloudtrail):
    session = "04581448-a041-7078-6aca-533fc73c74ff"
    event = _event("e1", "AuthorizeSecurityGroupIngress", NOW - timedelta(minutes=5), user=session)
    detail = json.loads(event["CloudTrailEvent"])
    detail["userIdentity"]["arn"] = (
        f"arn:aws:sts::123456789012:assumed-role/AccountFullAccessRole/{session}"
    )
    event["CloudTrailEvent"] = json.dumps(detail)
    result = _run(cloudtrail, [(_params(), {"Events": [event]})])

    who = result["events"][0]["who"]
    assert who["label"] == "rol AccountFullAccessRole · sesión 04581448…74ff"
    assert who["note"].startswith("Es el id de una sesión")
    assert "por rol AccountFullAccessRole · sesión 04581448…74ff" in result["summary"]
    assert "123456789012" not in result["summary"]
