from __future__ import annotations

import json
import time

import pytest

from rawfeed import WebhookMessage, WebhookVerificationError, webhooks

# The Standard Webhooks spec's test vector.
SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
MSG_ID = "msg_p5jXN8AQM9LWM0D4loKWxJek"
TIMESTAMP = 1614265330
BODY = b'{"test": 2432232314}'
SIGNATURE = "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


def headers(signature: str = SIGNATURE, ts: int = TIMESTAMP, msg_id: str = MSG_ID):
    return {"webhook-id": msg_id, "webhook-timestamp": str(ts), "webhook-signature": signature}


@pytest.fixture
def at_vector_time(monkeypatch):
    monkeypatch.setattr(webhooks.time, "time", lambda: TIMESTAMP + 10)


def test_sign_matches_vector():
    assert webhooks.sign(SECRET, MSG_ID, TIMESTAMP, BODY) == SIGNATURE


def test_verify_vector(at_vector_time):
    assert webhooks.verify(SECRET, headers(), BODY) == {"test": 2432232314}


def test_verify_str_body_and_secret_without_prefix(at_vector_time):
    assert webhooks.verify(SECRET[len("whsec_"):], headers(), BODY.decode()) == {"test": 2432232314}


def test_header_names_case_insensitive_and_pairs(at_vector_time):
    h = [("Webhook-Id", MSG_ID), ("WEBHOOK-TIMESTAMP", str(TIMESTAMP)), ("Webhook-Signature", SIGNATURE)]
    assert webhooks.verify(SECRET, h, BODY) == {"test": 2432232314}


def test_multiple_signatures(at_vector_time):
    sigs = f"v1,Zm9vYmFy v2,abc {SIGNATURE}"
    assert webhooks.verify(SECRET, headers(sigs), BODY)


def test_only_v1_accepted(at_vector_time):
    with pytest.raises(WebhookVerificationError):
        webhooks.verify(SECRET, headers("v2," + SIGNATURE[3:]), BODY)


@pytest.mark.parametrize(
    "change",
    [
        lambda: (SECRET, headers(), BODY + b" "),
        lambda: (SECRET, headers(msg_id="msg_other"), BODY),
        lambda: (SECRET, headers("v1,Zm9vYmFy"), BODY),
        lambda: ("whsec_" + "A" * 32, headers(), BODY),
    ],
)
def test_tampering_rejected(at_vector_time, change):
    with pytest.raises(WebhookVerificationError):
        webhooks.verify(*change())


def test_missing_headers(at_vector_time):
    for name in ("webhook-id", "webhook-timestamp", "webhook-signature"):
        h = headers()
        del h[name]
        with pytest.raises(WebhookVerificationError):
            webhooks.verify(SECRET, h, BODY)


def test_timestamp_tolerance(monkeypatch):
    with pytest.raises(WebhookVerificationError, match="too old"):
        webhooks.verify(SECRET, headers(), BODY)  # the vector is from 2021
    monkeypatch.setattr(webhooks.time, "time", lambda: TIMESTAMP - 301)
    with pytest.raises(WebhookVerificationError, match="too new"):
        webhooks.verify(SECRET, headers(), BODY)
    monkeypatch.setattr(webhooks.time, "time", lambda: TIMESTAMP + 299)
    assert webhooks.verify(SECRET, headers(), BODY)
    monkeypatch.setattr(webhooks.time, "time", lambda: TIMESTAMP + 10_000)
    assert webhooks.verify(SECRET, headers(), BODY, tolerance=None)
    assert webhooks.verify(SECRET, headers(), BODY, tolerance=20_000)


def test_bad_timestamp_and_secret(at_vector_time):
    with pytest.raises(WebhookVerificationError):
        webhooks.verify(SECRET, headers(ts="soon"), BODY)  # type: ignore[arg-type]
    with pytest.raises(WebhookVerificationError):
        webhooks.verify("whsec_not base64!", headers(), BODY)


def test_round_trip_and_message_parsing():
    body = json.dumps(
        {
            "type": "news.published",
            "timestamp": "2026-11-28T02:33:00Z",
            "data": {
                "webhook": {"id": "wh_1", "name": "Insider trades"},
                "articles": [
                    {
                        "source": {"id": "sec-insider", "name": "SEC insider filings"},
                        "author": "HANDLER RICHARD B",
                        "title": "Jefferies Financial Group Inc.: insider transaction (Form 4)",
                        "description": None,
                        "url": "https://www.sec.gov/x",
                        "image_url": None,
                        "published_at": "2026-11-28T02:32:43Z",
                    }
                ],
                "more": 3,
            },
        }
    ).encode()
    now = int(time.time())
    sig = webhooks.sign(SECRET, "msg_1", now, body)
    payload = webhooks.verify(SECRET, headers(sig, now, "msg_1"), body)
    msg = WebhookMessage.from_dict(payload)
    assert msg.type == "news.published"
    assert msg.webhook.id == "wh_1" and msg.webhook.name == "Insider trades"
    assert msg.more == 3
    assert msg.timestamp is not None and msg.timestamp.year == 2026
    assert msg.articles[0].source.id == "sec-insider"
    assert msg.articles[0].content is None
