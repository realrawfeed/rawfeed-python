"""Verify webhook requests sent to your own endpoint.

Rawfeed signs webhook requests to the Standard Webhooks spec
(https://www.standardwebhooks.com), version 1:

- ``webhook-id``: the message id (the same when a batch is retried)
- ``webhook-timestamp``: Unix time the request was sent
- ``webhook-signature``: space-separated ``v1,<base64 HMAC-SHA256>`` entries,
  each over ``<id>.<timestamp>.<body>``, keyed with the base64-decoded part
  of your ``whsec_...`` secret

Example::

    from rawfeed import webhooks

    payload = webhooks.verify(secret, request.headers, request.body)
    message = webhooks.WebhookMessage.from_dict(payload)
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple, Union

from ._exceptions import RawfeedError
from ._models import Article, parse_datetime

__all__ = [
    "WebhookVerificationError",
    "WebhookInfo",
    "WebhookMessage",
    "verify",
    "sign",
    "DEFAULT_TOLERANCE",
]

DEFAULT_TOLERANCE = 300

Headers = Union[Mapping[str, str], Iterable[Tuple[str, str]]]
Body = Union[bytes, bytearray, memoryview, str]


class WebhookVerificationError(RawfeedError):
    """The request is missing a header, too old or new, or its signature doesn't match."""


def _secret_key(secret: str) -> bytes:
    if not isinstance(secret, str) or not secret:
        raise WebhookVerificationError("The webhook secret is empty.")
    raw = secret[len("whsec_"):] if secret.startswith("whsec_") else secret
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WebhookVerificationError("The webhook secret isn't valid base64 after whsec_.") from exc


def _lower_headers(headers: Headers) -> Dict[str, str]:
    items = headers.items() if isinstance(headers, Mapping) else headers
    out: Dict[str, str] = {}
    for key, value in items:
        if isinstance(key, bytes):
            key = key.decode("latin-1")
        if isinstance(value, bytes):
            value = value.decode("latin-1")
        out[str(key).lower()] = str(value)
    return out


def _body_bytes(body: Body) -> bytes:
    if isinstance(body, str):
        return body.encode("utf-8")
    return bytes(body)


def sign(secret: str, msg_id: str, timestamp: Union[int, str], body: Body) -> str:
    """The ``webhook-signature`` value for a message: ``v1,<base64>``.

    Useful for testing your endpoint with requests you make yourself.
    """
    key = _secret_key(secret)
    to_sign = f"{msg_id}.{timestamp}.".encode("utf-8") + _body_bytes(body)
    digest = hmac.new(key, to_sign, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode("ascii")


def verify(
    secret: str,
    headers: Headers,
    body: Body,
    tolerance: Optional[int] = DEFAULT_TOLERANCE,
) -> Any:
    """Check a webhook request and return its JSON payload.

    ``headers`` is the request's headers (any mapping, or a list of pairs;
    names are matched case-insensitively) and ``body`` the raw request body,
    exactly as received. ``tolerance`` is how many seconds the
    ``webhook-timestamp`` may differ from now; ``None`` turns the check off.

    Raises :class:`WebhookVerificationError` if a header is missing, the
    timestamp is outside the tolerance, or no ``v1`` signature matches.
    """
    h = _lower_headers(headers)
    msg_id = h.get("webhook-id")
    timestamp = h.get("webhook-timestamp")
    signatures = h.get("webhook-signature")
    if not msg_id or not timestamp or not signatures:
        raise WebhookVerificationError("Missing webhook-id, webhook-timestamp or webhook-signature header.")

    try:
        ts = int(timestamp.strip())
    except ValueError as exc:
        raise WebhookVerificationError("The webhook-timestamp header isn't a Unix time.") from exc
    if tolerance is not None:
        now = time.time()
        if ts < now - tolerance:
            raise WebhookVerificationError("The message timestamp is too old.")
        if ts > now + tolerance:
            raise WebhookVerificationError("The message timestamp is too new.")

    raw = _body_bytes(body)
    expected = sign(secret, msg_id, timestamp.strip(), raw).split(",", 1)[1].encode("ascii")
    matched = False
    for entry in signatures.split(" "):
        version, sep, value = entry.partition(",")
        if not sep or version != "v1":
            continue
        # Compare every candidate, without stopping early.
        if hmac.compare_digest(value.encode("utf-8"), expected):
            matched = True
    if not matched:
        raise WebhookVerificationError("No matching webhook signature.")

    try:
        return json.loads(raw)
    except ValueError as exc:
        raise WebhookVerificationError("The webhook body isn't valid JSON.") from exc


@dataclass(frozen=True)
class WebhookInfo:
    id: str
    name: str


@dataclass(frozen=True)
class WebhookMessage:
    """The body of a webhook request.

    ``type`` is ``news.published``, or ``webhook.test`` for the app's
    "Send test" button. ``articles`` holds the newest matching articles (up
    to 10) and ``more`` counts matching articles since the last message
    that aren't in this one. Webhook articles have no ``content``.
    """

    type: str
    timestamp: Optional[datetime]
    webhook: WebhookInfo
    articles: List[Article]
    more: int
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "WebhookMessage":
        data = d.get("data") or {}
        hook = data.get("webhook") or {}
        return cls(
            type=str(d.get("type", "")),
            timestamp=parse_datetime(d.get("timestamp")),
            webhook=WebhookInfo(id=str(hook.get("id", "")), name=str(hook.get("name", ""))),
            articles=[Article.from_dict(a) for a in data.get("articles") or []],
            more=int(data.get("more") or 0),
            raw=dict(d),
        )
