from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

import httpx
import pytest

import rawfeed

ARTICLE: Dict[str, Any] = {
    "source": {"id": "sec-insider", "name": "SEC insider filings"},
    "author": "HANDLER RICHARD B",
    "title": "Jefferies Financial Group Inc.: insider transaction by HANDLER RICHARD B (Form 4)",
    "description": "Form 4 (insider transaction) filed with the SEC on 2026-11-27.",
    "url": "https://www.sec.gov/Archives/edgar/data/96223/000121465926014836/0001214659-26-014836-index.htm",
    "image_url": None,
    "published_at": "2026-11-28T02:32:43Z",
    "content": None,
}


def article(n: int = 0) -> Dict[str, Any]:
    return dict(ARTICLE, title=f"Article {n}", url=f"https://example.com/{n}")


def page_body(items: List[Dict[str, Any]], total: int, page: int, per_page: int) -> Dict[str, Any]:
    return {"data": items, "meta": {"total": total, "page": page, "per_page": per_page}}


def error(status: int, code: str, message: str = "nope", headers: Optional[Dict[str, str]] = None) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}}, headers=headers)


class Recorder:
    """Records requests and answers them from a handler; also records sleeps."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.handler = handler
        self.requests: List[httpx.Request] = []
        self.sleeps: List[float] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    def params(self, i: int = -1) -> Dict[str, str]:
        return dict(self.requests[i].url.params)

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    async def asleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


@pytest.fixture(autouse=True)
def _no_env(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    if request.node.get_closest_marker("integration") is None:
        monkeypatch.delenv("RAWFEED_API_KEY", raising=False)
        monkeypatch.delenv("RAWFEED_BASE_URL", raising=False)


@pytest.fixture
def make_client() -> Callable[..., Any]:
    def make(handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any):
        rec = Recorder(handler)
        http = httpx.Client(transport=httpx.MockTransport(rec))
        client = rawfeed.Client("nk_test", base_url="https://api.test", http_client=http, **kwargs)
        client._sleep = rec.sleep  # type: ignore[assignment]
        return client, rec

    return make


@pytest.fixture
def make_async_client() -> Callable[..., Any]:
    def make(handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any):
        rec = Recorder(handler)
        http = httpx.AsyncClient(transport=httpx.MockTransport(rec))
        client = rawfeed.AsyncClient("nk_test", base_url="https://api.test", http_client=http, **kwargs)
        client._sleep = rec.asleep  # type: ignore[assignment]
        return client, rec

    return make


def json_response(body: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
