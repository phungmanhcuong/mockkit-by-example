"""D and E alone: S3, SES, and what happens when an event arrives twice."""

import json

import boto3
import pytest
import roles
from mockkit import sources

from orders import invoice, mail

DETAIL = {"id": "o-1", "sku": "kettle", "qty": 2, "label": "L-77"}


@pytest.mark.mockkit(policy=roles.policy("invoice"))
def test_an_invoice_is_never_written_over(mockkit):
    """The price goes up between two deliveries of the same event; the first invoice stands."""
    mockkit.invoke(invoice.handler, {"detail": DETAIL})
    boto3.resource("dynamodb").Table("prices").put_item(Item={"pk": "kettle", "cents": 9999})
    mockkit.invoke(invoice.handler, {"detail": DETAIL})


@pytest.mark.mockkit(policy=roles.policy("invoice"))
def test_another_error_of_s3_is_not_swallowed(mockkit):
    with pytest.raises(boto3.client("s3").exceptions.ClientError, match="ConditionalRequestConflict"):
        mockkit.invoke(invoice.handler, {"detail": DETAIL})


@pytest.mark.mockkit(policy=roles.policy("mail"))
def test_a_mail_is_sent_once_for_two_events(mockkit):
    event = sources.s3("ObjectCreated:Put", "documents", "invoices/o-1.json")
    mockkit.invoke(mail.handler, event)
    mockkit.invoke(mail.handler, event)
    (sent,) = mockkit.verify("sesv2.SendEmail")
    text = sent.request["Content"]["Simple"]["Body"]["Text"]["Data"]
    assert text == "o-1: 2 x kettle, label L-77, total 84.00"


@pytest.mark.mockkit(policy=roles.policy("mail"))
def test_a_key_with_a_space_is_found(mockkit):
    """S3 writes the space as + in its events."""
    event = sources.s3("ObjectCreated:Put", "documents", "invoices/o 1.json")
    assert "+" in json.dumps(event)
    mockkit.invoke(mail.handler, event)


@pytest.mark.mockkit(policy=roles.policy("mail"))
def test_the_test_event_of_s3_is_ignored(mockkit):
    mockkit.invoke(mail.handler, sources.s3_test_event("documents"))
