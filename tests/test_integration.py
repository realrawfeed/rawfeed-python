"""Tests against a real server. They run only when RAWFEED_API_KEY and RAWFEED_BASE_URL are set."""

from __future__ import annotations

import asyncio
import itertools
import os
from datetime import date, datetime, timedelta, timezone

import pytest

import rawfeed
from rawfeed import AuthenticationError, InvalidRequestError

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (os.environ.get("RAWFEED_API_KEY") and os.environ.get("RAWFEED_BASE_URL")),
        reason="set RAWFEED_API_KEY and RAWFEED_BASE_URL to run the integration tests",
    ),
]


class GapSeen(Exception):
    pass


@pytest.fixture
def client():
    with rawfeed.Client(timeout=30) as c:
        yield c


def test_news_insider_form_4(client):
    page = client.news(sources=["sec-insider"], q='"form 4" jefferies', per_page=1)
    assert page.meta.per_page == 1 and page.meta.page == 1
    assert page.meta.total >= 1
    assert len(page.data) == 1
    a = page.data[0]
    assert a.source.id == "sec-insider"
    assert "Jefferies" in a.title and "Form 4" in a.title
    assert a.url.startswith("https://www.sec.gov/")
    assert a.published_at is not None and a.published_at.tzinfo is not None


def test_filings_8k(client):
    page = client.filings(q='"8-K"', per_page=1)
    assert page.meta.total >= 1
    a = page.data[0]
    assert a.source.id in ("sec-edgar", "sec-insider")
    assert "8-K" in a.title


def test_news_with_dates_and_lists(client):
    now = datetime.now(timezone.utc)
    page = client.news(
        sources=["sec-edgar", "sec-insider"],
        search_in=["title", "description"],
        q="filed",
        from_=now - timedelta(days=30),
        to=date.today() + timedelta(days=1),
        sort="published_at",
        per_page=3,
    )
    assert page.meta.per_page == 3
    for a in page.data:
        assert a.source.id in ("sec-edgar", "sec-insider")


def test_headlines(client):
    page = client.headlines(category="filings", per_page=5)
    assert page.meta.per_page == 5
    assert len(page.data) <= 5


def test_sources(client):
    ids = {s.id for s in client.sources(category="filings")}
    assert {"sec-edgar", "sec-insider"} <= ids
    assert len(client.sources()) >= len(ids)


def test_iter_filings_crosses_pages(client):
    articles = list(itertools.islice(client.iter_filings(q='"8-K"', per_page=2), 5))
    assert len(articles) == 5
    assert len({a.url for a in articles}) == 5


def test_invalid_parameter(client):
    with pytest.raises(InvalidRequestError) as e:
        client.news(sort="sideways")
    assert e.value.status == 400 and e.value.code == "invalid_parameter"


def test_bad_key():
    with rawfeed.Client("nk_not_a_real_key") as c:
        with pytest.raises(AuthenticationError) as e:
            c.news(per_page=1)
    assert e.value.status == 401 and e.value.code == "invalid_api_key"


def test_stream_resume_reports_gap(client):
    # Resuming from an id older than the server keeps gives a gap event.
    def on_gap(code, message):
        raise GapSeen(code)

    with pytest.raises(GapSeen) as e:
        for _ in client.stream(category="filings", last_event_id="0-0", on_gap=on_gap):
            pass
    assert str(e.value) == "events_missed"


def test_stream_bad_key():
    with rawfeed.Client("nk_not_a_real_key") as c:
        with pytest.raises(AuthenticationError):
            next(c.stream(category="filings"))


def test_async_client():
    async def main():
        async with rawfeed.AsyncClient() as c:
            page = await c.filings(q='"8-K"', per_page=1)
            articles = []
            async for a in c.iter_news(sources="sec-insider", q='"form 4"', per_page=2):
                articles.append(a)
                if len(articles) == 3:
                    break
            gap = None

            async def on_gap(code, message):
                raise GapSeen(code)

            try:
                async for _ in c.stream(sources=["sec-edgar"], last_event_id="0-0", on_gap=on_gap):
                    pass
            except GapSeen as exc:
                gap = str(exc)
            return page, articles, gap

    page, articles, gap = asyncio.run(main())
    assert "8-K" in page.data[0].title
    assert len(articles) >= 1 and all(a.source.id == "sec-insider" for a in articles)
    assert gap == "events_missed"
