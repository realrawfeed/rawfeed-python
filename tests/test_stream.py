from __future__ import annotations

import asyncio
import json
from typing import Iterator, List, Union

import httpx
import pytest

from rawfeed import (
    APIConnectionError,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
    StreamClosedError,
)
from rawfeed._sse import SSEDecoder

from .conftest import article, error

SSE_HEADERS = {"Content-Type": "text/event-stream"}


def art(event_id: str, n: int) -> str:
    return f"id: {event_id}\nevent: article\ndata: {json.dumps(article(n))}\n\n"


def close(code: str) -> str:
    return f"event: close\ndata: {json.dumps({'code': code, 'message': 'bye'})}\n\n"


GAP = 'event: gap\ndata: {"code":"events_missed","message":"Backfill with /v1/news."}\n\n'
HELLO = "retry: 5000\n: connected\n\n"


class Drop(Exception):
    pass


def sse(*chunks: Union[str, Exception]) -> httpx.Response:
    def body() -> Iterator[bytes]:
        for c in chunks:
            if isinstance(c, Exception):
                raise c
            yield c.encode()

    return httpx.Response(200, headers=SSE_HEADERS, content=body())


def asse(*chunks: Union[str, Exception]) -> httpx.Response:
    async def body():
        for c in chunks:
            if isinstance(c, Exception):
                raise c
            yield c.encode()

    return httpx.Response(200, headers=SSE_HEADERS, content=body())


def sequence(*responses):
    items = list(responses)

    def handler(request):
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return handler


# -- the decoder -------------------------------------------------------------


def feed_all(text: str, decoder: SSEDecoder) -> List:
    out = []
    for line in text.split("\n"):
        ev = decoder.feed(line)
        if ev is not None:
            out.append(ev)
    return out


def test_decoder_fields():
    d = SSEDecoder()
    events = feed_all(HELLO + "id: 1-0\nevent: article\ndata: {\"a\":\ndata: 1}\n\n: ping\n\n", d)
    assert len(events) == 1
    assert events[0].event == "article"
    assert events[0].id == "1-0"
    assert events[0].data == '{"a":\n1}'
    assert d.retry == 5000


def test_decoder_id_persists_and_no_space():
    d = SSEDecoder("0-0")
    events = feed_all("event:gap\ndata:x\n\nid: 2-0\n\nevent: close\ndata: y\n\n", d)
    assert [(e.event, e.id, e.data) for e in events] == [("gap", "0-0", "x"), ("close", "2-0", "y")]


def test_decoder_default_event_and_empty_block():
    d = SSEDecoder()
    assert feed_all("data: hi\n\nevent: article\n\n", d)[0].event == "message"
    assert feed_all("event: article\n\n", d) == []


# -- the stream ----------------------------------------------------------------


def test_stream_yields_articles_and_resumes(make_client):
    gaps = []
    client, rec = make_client(
        sequence(
            sse(HELLO, art("1-0", 1), ": ping\n\n", GAP, art("2-0", 2)),  # then ends
            sse(art("3-0", 3), close("api_key_disabled")),
        )
    )
    got = []
    with pytest.raises(StreamClosedError) as e:
        for event_id, a in client.stream(sources=["sec-insider", "sec-edgar"], q="form 4", on_gap=lambda c, m: gaps.append(c)):
            got.append((event_id, a.title))
    assert got == [("1-0", "Article 1"), ("2-0", "Article 2"), ("3-0", "Article 3")]
    assert gaps == ["events_missed"]
    assert e.value.code == "api_key_disabled"

    first, second = rec.requests
    assert first.url.path == "/v1/news/stream"
    assert dict(first.url.params) == {"sources": "sec-insider,sec-edgar", "q": "form 4"}
    assert first.headers["Accept"] == "text/event-stream"
    assert "Last-Event-ID" not in first.headers
    assert second.headers["Last-Event-ID"] == "2-0"
    assert rec.sleeps == [5.0]  # the server's retry: 5000


def test_stream_sends_given_last_event_id(make_client):
    client, rec = make_client(sequence(sse(close("invalid_api_key"))))
    with pytest.raises(StreamClosedError):
        list(client.stream(last_event_id="1795301710740-0"))
    assert rec.requests[0].headers["Last-Event-ID"] == "1795301710740-0"
    assert "last_event_id" not in rec.requests[0].url.params


def test_stream_reconnects_after_drop_and_retryable_close(make_client):
    client, rec = make_client(
        sequence(
            sse(art("1-0", 1), "id: 9-9\nevent: article\n", httpx.ReadError("reset")),  # dropped mid-event
            httpx.ConnectError("refused"),
            sse(art("2-0", 2), close("slow_consumer")),
            sse(close("api_key_disabled")),
        )
    )
    got = []
    with pytest.raises(StreamClosedError):
        for event_id, _ in client.stream():
            got.append(event_id)
    assert got == ["1-0", "2-0"]
    ids = [r.headers.get("Last-Event-ID") for r in rec.requests]
    # The half-received event 9-9 isn't resumed from.
    assert ids == [None, "1-0", "1-0", "2-0"]


def test_stream_stop_by_breaking(make_client):
    client, rec = make_client(sequence(sse(art("1-0", 1), art("2-0", 2), art("3-0", 3))))
    for event_id, _ in client.stream():
        if event_id == "2-0":
            break
    assert len(rec.requests) == 1


def test_stream_connect_errors_not_retried(make_client):
    for resp, cls in [
        (error(401, "invalid_api_key"), AuthenticationError),
        (error(403, "forbidden"), PermissionDeniedError),
        (error(429, "too_many_streams"), RateLimitError),
    ]:
        client, rec = make_client(lambda r, resp=resp: resp)
        with pytest.raises(cls):
            next(client.stream())
        assert len(rec.requests) == 1


def test_stream_connect_failures_count_against_max_retries(make_client):
    client, rec = make_client(lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused")))
    with pytest.raises(APIConnectionError):
        next(client.stream(max_retries=3))
    assert len(rec.requests) == 4


def test_stream_too_many_streams_retried_on_reconnect(make_client):
    client, rec = make_client(
        sequence(
            sse(art("1-0", 1)),
            error(429, "too_many_streams", headers={"Retry-After": "2"}),
            sse(art("2-0", 2), close("api_key_disabled")),
        )
    )
    got = []
    with pytest.raises(StreamClosedError):
        for event_id, _ in client.stream():
            got.append(event_id)
    assert got == ["1-0", "2-0"]
    assert rec.sleeps == [1.0, 2.0]  # default reconnect delay, then Retry-After


def test_stream_on_gap_exception_propagates(make_client):
    client, _ = make_client(sequence(sse(GAP)))

    def on_gap(code, message):
        raise Drop(code)

    with pytest.raises(Drop):
        next(client.stream(on_gap=on_gap))


def test_async_stream(make_async_client):
    async def main():
        gaps = []

        async def on_gap(code, message):
            gaps.append(code)

        client, rec = make_async_client(
            sequence(
                asse(HELLO, GAP, art("1-0", 1), httpx.ReadError("reset")),
                asse(art("2-0", 2), close("api_key_disabled")),
            )
        )
        got = []
        with pytest.raises(StreamClosedError):
            async for event_id, a in client.stream(category="filings", on_gap=on_gap):
                got.append((event_id, a.title))
        return got, gaps, rec

    got, gaps, rec = asyncio.run(main())
    assert got == [("1-0", "Article 1"), ("2-0", "Article 2")]
    assert gaps == ["events_missed"]
    assert dict(rec.requests[0].url.params) == {"category": "filings"}
    assert rec.requests[1].headers["Last-Event-ID"] == "1-0"
    assert rec.sleeps == [5.0]
