"""The nightly job: a schedule, a listing in pages, and an empty page in the middle."""

import json

import boto3
import pytest
import roles

from orders import report

pytestmark = pytest.mark.mockkit(policy=roles.policy("report"))


@pytest.mark.mockkit(weather="calm")  # it counts calls, and bad weather repeats some
def test_all_pages_are_counted(story, mockkit):
    """`strict_pages`: page 2 is answered only for the token of page 1. AWS may send an empty page."""
    story.on("schedule:nightly", "the orders are counted", report.handler)
    with story.when("it is one o'clock at night"):
        story.tick("nightly")
    with story.then("the report counts all three pages"):
        mockkit.verify("dynamodb.Scan", times=3)
        (saved,) = mockkit.verify("s3.PutObject")
        assert saved.request["Key"].startswith("reports/")


@pytest.mark.mockkit(weather=["throttle"], policy=roles.policy("report"))
def test_a_throttled_scan_is_tried_again(mockkit):
    """The weather refuses the first try of each call; boto3 tries again, and the report is complete."""
    counts = mockkit.invoke(report.handler, {"time": "2026-12-23T17:00:00Z"})
    assert counts == {"NEW": 1, "SHIPPED": 2}
    assert any("throttle" in str(what) for what in mockkit.weather.applied)
    body = boto3.client("s3").get_object(Bucket="documents", Key="reports/2026-12-23.json")["Body"].read()
    assert json.loads(body) == counts
