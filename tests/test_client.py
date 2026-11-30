from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

import rawfeed
from rawfeed import (
    APIConnectionError,
    APIError,
    Article,
    AuthenticationError,
    InvalidRequestError,
    PermissionDeniedError,
    RateLimitError,
    RawfeedError,
    Source,
)

from .conftest import ARTICLE, article, error, json_response, page_body


def ok(request: httpx.Request) -> httpx.Response:
    return json_response(page_body([ARTICLE], total=1, page=1, per_page=1))


# -- configuration ---------------------------------------------------------


def test_api_key_from_env(monkeypatch):
    monkeypatch.setenv("RAWFEED_API_KEY", "nk_env")
    client = rawfeed.Client()
    assert client.api_key == "nk_env"
    assert client.base_url == "https://api.rawfeed.io"
    client.close()


def test_base_url_from_env_and_argument(monkeypatch):
    monkeypatch.setenv("RAWFEED_BASE_URL", "http://127.0.0.1:1/")
    assert rawfeed.Client("k").base_url == "http://127.0.0.1:1"
    assert rawfeed.Client("k", base_url="https://x.test/").base_url == "https://x.test"


def test_missing_api_key():
    with pytest.raises(AuthenticationError) as e:
        rawfeed.Client()
    assert e.value.code == "missing_api_key"


def test_headers_and_url(make_client):
    client, rec = make_client(ok)
    client.news()
    req = rec.requests[0]
    assert req.method == "GET"
    assert str(req.url) == "https://api.test/v1/news"
    assert req.headers["X-Api-Key"] == "nk_test"
    assert req.headers["User-Agent"].startswith("rawfeed-python/")


# -- parameters --------------------------------------------------------------


def test_news_params_exact(make_client):
    client, rec = make_client(ok)
    client.news(
        q='"form 4" jefferies',
        search_in=["title", "description"],
        sources=["sec-insider", "sec-edgar"],
        domains=("reuters.com", "bbc.co.uk"),
        exclude_domains="example.com",
        language="en",
        category="business",
        country="us",
        from_="2026-11-21",
        to=date(2026, 11, 28),
        sort="relevance",
        page=2,
        per_page=5,
    )
    assert rec.params() == {
        "q": '"form 4" jefferies',
        "search_in": "title,description",
        "sources": "sec-insider,sec-edgar",
        "domains": "reuters.com,bbc.co.uk",
        "exclude_domains": "example.com",
        "language": "en",
        "category": "business",
        "country": "us",
        "from": "2026-11-21",
        "to": "2026-11-28",
        "sort": "relevance",
        "page": "2",
        "per_page": "5",
    }


def test_none_values_not_sent(make_client):
    client, rec = make_client(ok)
    client.news(q=None, sources=None, per_page=1)
    assert rec.params() == {"per_page": "1"}
    assert "?" not in str(rec.requests[0].url).replace("?per_page=1", "")


def test_datetime_formatting(make_client):
    client, rec = make_client(ok)
    client.news(
        from_=datetime(2026, 11, 21, 12, 0, 0),  # naive: UTC
        to=datetime(2026, 11, 21, 14, 30, 0, 250000, tzinfo=timezone(timedelta(hours=2))),
    )
    assert rec.params()["from"] == "2026-11-21T12:00:00Z"
    assert rec.params()["to"] == "2026-11-21T12:30:00.250000Z"


def test_endpoint_paths_and_params(make_client):
    client, rec = make_client(ok)
    client.headlines(country="us", category="business", per_page=5)
    assert rec.requests[-1].url.path == "/v1/news/headlines"
    assert rec.params() == {"country": "us", "category": "business", "per_page": "5"}

    client.filings(q='"8-K"', sources=["sec-edgar"], per_page=1)
    assert rec.requests[-1].url.path == "/v1/news/filings"
    assert rec.params() == {"q": '"8-K"', "sources": "sec-edgar", "per_page": "1"}


def test_signatures_match_endpoints():
    import inspect

    sig = lambda f: set(inspect.signature(f).parameters) - {"self"}  # noqa: E731
    filters = {"q", "search_in", "sources", "domains", "exclude_domains", "language", "country"}
    assert sig(rawfeed.Client.news) == filters | {"category", "from_", "to", "sort", "page", "per_page"}
    assert sig(rawfeed.Client.headlines) == filters | {"category", "page", "per_page"}
    assert sig(rawfeed.Client.filings) == filters | {"from_", "to", "sort", "page", "per_page"}
    assert sig(rawfeed.Client.sources) == {"category", "country", "language"}
    for name in ("news", "headlines", "filings", "sources", "iter_news", "iter_filings", "stream"):
        assert sig(getattr(rawfeed.Client, name)) == sig(getattr(rawfeed.AsyncClient, name))


# -- results ---------------------------------------------------------------


def test_page_parsing(make_client):
    client, _ = make_client(lambda r: json_response(page_body([ARTICLE], total=8, page=1, per_page=1)))
    page = client.news(per_page=1)
    assert page.meta.total == 8 and page.meta.page == 1 and page.meta.per_page == 1
    a = page.data[0]
    assert isinstance(a, Article)
    assert a.source.id == "sec-insider" and a.source.name == "SEC insider filings"
    assert a.author == "HANDLER RICHARD B"
    assert a.image_url is None and a.content is None
    assert a.published_at == datetime(2026, 11, 28, 2, 32, 43, tzinfo=timezone.utc)
    assert a.raw == ARTICLE
    assert list(page) == page.data and len(page) == 1


def test_unknown_fields_kept_in_raw(make_client):
    extra = dict(ARTICLE, new_field=1)
    client, _ = make_client(lambda r: json_response(page_body([extra], 1, 1, 1)))
    assert client.news().data[0].raw["new_field"] == 1


def test_sources(make_client):
    body = {
        "data": [
            {
                "id": "sec-edgar",
                "name": "SEC EDGAR filings",
                "description": "Company filings.",
                "url": "https://www.sec.gov/edgar/search/",
                "category": "filings",
                "language": "en",
                "country": None,
            }
        ]
    }
    client, rec = make_client(lambda r: json_response(body))
    sources = client.sources(category="filings")
    assert rec.requests[0].url.path == "/v1/news/sources"
    assert rec.params() == {"category": "filings"}
    assert sources == [
        Source(
            id="sec-edgar",
            name="SEC EDGAR filings",
            description="Company filings.",
            url="https://www.sec.gov/edgar/search/",
            category="filings",
            language="en",
            country=None,
        )
    ]


# -- errors ----------------------------------------------------------------


@pytest.mark.parametrize(
    "status,code,cls",
    [
        (400, "invalid_parameter", InvalidRequestError),
        (401, "invalid_api_key", AuthenticationError),
        (403, "forbidden", PermissionDeniedError),
        (404, "not_found", RawfeedError),
        (429, "daily_quota_exceeded", RateLimitError),
        (500, "internal_error", APIError),
        (503, "service_unavailable", APIError),
    ],
)
def test_error_mapping(make_client, status, code, cls):
    client, _ = make_client(lambda r: error(status, code, "the message"), max_retries=0)
    with pytest.raises(cls) as e:
        client.news()
    assert type(e.value) is cls
    assert e.value.status == status
    assert e.value.code == code
    assert e.value.message == "the message"
    assert str(e.value) == f"{status} {code}: the message"


def test_error_without_json_body(make_client):
    client, _ = make_client(lambda r: httpx.Response(502, text="Bad Gateway"), max_retries=0)
    with pytest.raises(APIError) as e:
        client.news()
    assert e.value.status == 502 and e.value.code is None and "Bad Gateway" in e.value.message


# -- retries ---------------------------------------------------------------


def sequence(*responses):
    items = list(responses)

    def handler(request):
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return handler


def test_retry_honours_retry_after(make_client):
    client, rec = make_client(
        sequence(error(429, "rate_limited", headers={"Retry-After": "7"}), ok(None))
    )
    assert client.news().meta.total == 1
    assert len(rec.requests) == 2
    assert rec.sleeps == [7.0]


def test_rate_limited_gives_up_after_max_retries(make_client):
    client, rec = make_client(lambda r: error(429, "rate_limited", headers={"Retry-After": "1"}))
    with pytest.raises(RateLimitError) as e:
        client.news()
    assert e.value.retry_after == 1.0
    assert len(rec.requests) == 3  # 1 + max_retries (2)
    assert rec.sleeps == [1.0, 1.0]


def test_no_retry_on_daily_quota(make_client):
    client, rec = make_client(lambda r: error(429, "daily_quota_exceeded", headers={"Retry-After": "3600"}))
    with pytest.raises(RateLimitError) as e:
        client.news()
    assert e.value.code == "daily_quota_exceeded"
    assert e.value.retry_after == 3600.0
    assert len(rec.requests) == 1 and rec.sleeps == []


def test_no_retry_on_too_many_streams_or_400(make_client):
    for resp in (error(429, "too_many_streams"), error(400, "invalid_parameter")):
        client, rec = make_client(lambda r, resp=resp: resp)
        with pytest.raises(RawfeedError):
            client.news()
        assert len(rec.requests) == 1


def test_no_retry_when_retry_after_too_long(make_client):
    client, rec = make_client(lambda r: error(429, "rate_limited", headers={"Retry-After": "600"}))
    with pytest.raises(RateLimitError):
        client.news()
    assert len(rec.requests) == 1


def test_retry_on_5xx_with_backoff(make_client):
    client, rec = make_client(sequence(error(503, "service_unavailable"), error(500, "internal_error"), ok(None)))
    client.news()
    assert len(rec.requests) == 3
    assert len(rec.sleeps) == 2
    assert 0.375 <= rec.sleeps[0] <= 0.5 and 0.75 <= rec.sleeps[1] <= 1.0


def test_retry_on_connection_error(make_client):
    client, rec = make_client(sequence(httpx.ConnectError("refused"), httpx.ReadTimeout("slow"), ok(None)))
    client.news()
    assert len(rec.requests) == 3


def test_connection_error_raised(make_client):
    client, rec = make_client(lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused")), max_retries=1)
    with pytest.raises(APIConnectionError) as e:
        client.news()
    assert e.value.status is None
    assert isinstance(e.value.__cause__, httpx.ConnectError)
    assert len(rec.requests) == 2


def test_max_retries_zero(make_client):
    client, rec = make_client(lambda r: error(503, "service_unavailable"), max_retries=0)
    with pytest.raises(APIError):
        client.news()
    assert len(rec.requests) == 1


# -- paging ----------------------------------------------------------------


def paged(total: int, per_page: int):
    def handler(request):
        page = int(request.url.params.get("page", "1"))
        start = (page - 1) * per_page
        items = [article(i) for i in range(start, min(start + per_page, total))]
        return json_response(page_body(items, total, page, per_page))

    return handler


def test_iter_news_pages_until_done(make_client):
    client, rec = make_client(paged(total=7, per_page=3))
    titles = [a.title for a in client.iter_news(q="x", per_page=3)]
    assert titles == [f"Article {i}" for i in range(7)]
    assert [r.url.params["page"] for r in rec.requests] == ["1", "2", "3"]
    assert all(r.url.params["q"] == "x" and r.url.params["per_page"] == "3" for r in rec.requests)


def test_iter_uses_server_per_page_when_not_given(make_client):
    client, rec = make_client(paged(total=5, per_page=2))
    assert len(list(client.iter_filings())) == 5
    assert rec.requests[0].url.path == "/v1/news/filings"
    assert "per_page" not in rec.requests[0].url.params
    assert len(rec.requests) == 3


def test_iter_stops_at_result_window(make_client):
    client, rec = make_client(paged(total=10_000, per_page=100))
    count = sum(1 for _ in client.iter_news(per_page=100))
    assert count == 10_000
    assert len(rec.requests) == 100  # never asks for page 101


def test_iter_stops_before_window_with_odd_per_page(make_client):
    client, rec = make_client(paged(total=10_000, per_page=30))
    count = sum(1 for _ in client.iter_news(per_page=30))
    assert len(rec.requests) == 333  # 333 * 30 = 9990; page 334 would pass 10,000
    assert count == 9990


def test_iter_stops_on_empty_page(make_client):
    client, rec = make_client(lambda r: json_response(page_body([], 50, 1, 20)))
    assert list(client.iter_news()) == []
    assert len(rec.requests) == 1


def test_iter_starts_at_page(make_client):
    client, rec = make_client(paged(total=6, per_page=2))
    assert len(list(client.iter_news(page=2, per_page=2))) == 4
    assert [r.url.params["page"] for r in rec.requests] == ["2", "3"]


# -- async -----------------------------------------------------------------


def test_async_news_and_params(make_async_client):
    async def main():
        client, rec = make_async_client(ok)
        async with client:
            page = await client.news(sources=["a", "b"], from_=date(2026, 1, 2), per_page=1)
        return page, rec

    page, rec = asyncio.run(main())
    assert page.data[0].source.id == "sec-insider"
    assert rec.params() == {"sources": "a,b", "from": "2026-01-02", "per_page": "1"}


def test_async_retry_and_errors(make_async_client):
    async def main():
        client, rec = make_async_client(
            sequence(error(429, "rate_limited", headers={"Retry-After": "2"}), error(429, "daily_quota_exceeded"))
        )
        with pytest.raises(RateLimitError) as e:
            await client.headlines()
        return e.value, rec

    err, rec = asyncio.run(main())
    assert err.code == "daily_quota_exceeded"
    assert rec.sleeps == [2.0] and len(rec.requests) == 2


def test_async_paging_and_sources(make_async_client):
    async def main():
        client, rec = make_async_client(paged(total=5, per_page=2))
        titles = [a.title async for a in client.iter_news(per_page=2)]
        return titles, rec

    titles, rec = asyncio.run(main())
    assert titles == [f"Article {i}" for i in range(5)]
    assert len(rec.requests) == 3
