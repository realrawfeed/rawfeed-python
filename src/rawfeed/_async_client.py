from __future__ import annotations

import asyncio
import inspect
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple, Union

import httpx

from ._base import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_STREAM_READ_TIMEOUT,
    DEFAULT_TIMEOUT,
    RECONNECT,
    RESULT_WINDOW,
    DateLike,
    GapHandler,
    StrList,
    build_params,
    default_headers,
    detail,
    error_from_response,
    handle_event,
    resolve_api_key,
    resolve_base_url,
    retry_wait,
    stream_timeout,
)
from ._exceptions import APIConnectionError, APIError, RawfeedError
from ._models import Article, Page, Source, article_page
from ._sse import SSEDecoder

__all__ = ["AsyncClient"]


class AsyncClient:
    """An asynchronous client for the Rawfeed API.

    ``api_key`` defaults to the ``RAWFEED_API_KEY`` environment variable and
    ``base_url`` to ``RAWFEED_BASE_URL``, then ``https://api.rawfeed.io``.
    Requests that fail with 429 ``rate_limited``, a 5xx or a connection
    error are retried up to ``max_retries`` times, waiting for Retry-After
    when the server sends it. Pass ``http_client`` to use your own
    ``httpx.AsyncClient`` (it isn't closed by :meth:`aclose`).
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout: Union[float, httpx.Timeout, None] = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.api_key = resolve_api_key(api_key)
        self.base_url = resolve_base_url(base_url)
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self._headers = default_headers(self.api_key)
        self._owns_http = http_client is None
        self._http = http_client if http_client is not None else httpx.AsyncClient(timeout=timeout)
        self._sleep = asyncio.sleep

    # -- lifecycle -------------------------------------------------------

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> "AsyncClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    def __repr__(self) -> str:
        return f"AsyncClient(base_url={self.base_url!r})"

    # -- transport -------------------------------------------------------

    async def _get(self, path: str, params: Dict[str, str]) -> Any:
        url = self.base_url + path
        attempt = 0
        while True:
            error: RawfeedError
            try:
                response = await self._http.get(url, params=params, headers=self._headers, timeout=self.timeout)
            except httpx.TransportError as exc:
                error = APIConnectionError(str(exc) or type(exc).__name__)
                cause: Optional[BaseException] = exc
            else:
                if response.is_success:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise APIError(
                            "The response wasn't valid JSON.", status=response.status_code
                        ) from exc
                error = error_from_response(response)
                cause = None
            wait = retry_wait(error, attempt) if attempt < self.max_retries else None
            if wait is None:
                raise error from cause
            await self._sleep(wait)
            attempt += 1

    async def _page(self, path: str, params: Dict[str, str]) -> Page[Article]:
        return article_page(await self._get(path, params))

    async def _iter(self, path: str, params: Dict[str, str]) -> AsyncIterator[Article]:
        page = int(params.get("page", 1))
        while True:
            result = await self._page(path, {**params, "page": str(page)})
            for article in result.data:
                yield article
            per_page = result.meta.per_page or len(result.data)
            if not result.data or page * per_page >= result.meta.total:
                return
            if (page + 1) * per_page > RESULT_WINDOW:
                return
            page += 1

    # -- endpoints -------------------------------------------------------

    async def news(
        self,
        *,
        q: Optional[str] = None,
        search_in: Optional[StrList] = None,
        sources: Optional[StrList] = None,
        domains: Optional[StrList] = None,
        exclude_domains: Optional[StrList] = None,
        language: Optional[str] = None,
        category: Optional[str] = None,
        country: Optional[str] = None,
        from_: Optional[DateLike] = None,
        to: Optional[DateLike] = None,
        sort: Optional[str] = None,
        page: Optional[int] = None,
        per_page: Optional[int] = None,
    ) -> Page[Article]:
        """Search every article and filing in your plan's history (``GET /v1/news``)."""
        return await self._page(
            "/v1/news",
            build_params(
                q=q, search_in=search_in, sources=sources, domains=domains,
                exclude_domains=exclude_domains, language=language, category=category,
                country=country, from_=from_, to=to, sort=sort, page=page, per_page=per_page,
            ),
        )

    async def headlines(
        self,
        *,
        q: Optional[str] = None,
        search_in: Optional[StrList] = None,
        sources: Optional[StrList] = None,
        domains: Optional[StrList] = None,
        exclude_domains: Optional[StrList] = None,
        language: Optional[str] = None,
        category: Optional[str] = None,
        country: Optional[str] = None,
        page: Optional[int] = None,
        per_page: Optional[int] = None,
    ) -> Page[Article]:
        """The latest articles from the last 48 hours (``GET /v1/news/headlines``)."""
        return await self._page(
            "/v1/news/headlines",
            build_params(
                q=q, search_in=search_in, sources=sources, domains=domains,
                exclude_domains=exclude_domains, language=language, category=category,
                country=country, page=page, per_page=per_page,
            ),
        )

    async def filings(
        self,
        *,
        q: Optional[str] = None,
        search_in: Optional[StrList] = None,
        sources: Optional[StrList] = None,
        domains: Optional[StrList] = None,
        exclude_domains: Optional[StrList] = None,
        language: Optional[str] = None,
        country: Optional[str] = None,
        from_: Optional[DateLike] = None,
        to: Optional[DateLike] = None,
        sort: Optional[str] = None,
        page: Optional[int] = None,
        per_page: Optional[int] = None,
    ) -> Page[Article]:
        """Search SEC filings only (``GET /v1/news/filings``)."""
        return await self._page(
            "/v1/news/filings",
            build_params(
                q=q, search_in=search_in, sources=sources, domains=domains,
                exclude_domains=exclude_domains, language=language, country=country,
                from_=from_, to=to, sort=sort, page=page, per_page=per_page,
            ),
        )

    async def sources(
        self,
        *,
        category: Optional[str] = None,
        country: Optional[str] = None,
        language: Optional[str] = None,
    ) -> List[Source]:
        """Every source you can query (``GET /v1/news/sources``)."""
        body = await self._get(
            "/v1/news/sources", build_params(category=category, country=country, language=language)
        )
        return [Source.from_dict(s) for s in body.get("data") or []]

    # -- paging ----------------------------------------------------------

    def iter_news(
        self,
        *,
        q: Optional[str] = None,
        search_in: Optional[StrList] = None,
        sources: Optional[StrList] = None,
        domains: Optional[StrList] = None,
        exclude_domains: Optional[StrList] = None,
        language: Optional[str] = None,
        category: Optional[str] = None,
        country: Optional[str] = None,
        from_: Optional[DateLike] = None,
        to: Optional[DateLike] = None,
        sort: Optional[str] = None,
        page: Optional[int] = None,
        per_page: Optional[int] = None,
    ) -> AsyncIterator[Article]:
        """Every article matching a search, fetching pages as needed.

        Stops after the last page, or before ``page × per_page`` would pass
        10,000; narrow with ``from_`` and ``to`` to reach further back.
        """
        return self._iter(
            "/v1/news",
            build_params(
                q=q, search_in=search_in, sources=sources, domains=domains,
                exclude_domains=exclude_domains, language=language, category=category,
                country=country, from_=from_, to=to, sort=sort, page=page, per_page=per_page,
            ),
        )

    def iter_filings(
        self,
        *,
        q: Optional[str] = None,
        search_in: Optional[StrList] = None,
        sources: Optional[StrList] = None,
        domains: Optional[StrList] = None,
        exclude_domains: Optional[StrList] = None,
        language: Optional[str] = None,
        country: Optional[str] = None,
        from_: Optional[DateLike] = None,
        to: Optional[DateLike] = None,
        sort: Optional[str] = None,
        page: Optional[int] = None,
        per_page: Optional[int] = None,
    ) -> AsyncIterator[Article]:
        """Every filing matching a search, fetching pages as needed (see :meth:`iter_news`)."""
        return self._iter(
            "/v1/news/filings",
            build_params(
                q=q, search_in=search_in, sources=sources, domains=domains,
                exclude_domains=exclude_domains, language=language, country=country,
                from_=from_, to=to, sort=sort, page=page, per_page=per_page,
            ),
        )

    # -- streaming -------------------------------------------------------

    async def stream(
        self,
        *,
        q: Optional[str] = None,
        search_in: Optional[StrList] = None,
        sources: Optional[StrList] = None,
        domains: Optional[StrList] = None,
        exclude_domains: Optional[StrList] = None,
        language: Optional[str] = None,
        category: Optional[str] = None,
        country: Optional[str] = None,
        last_event_id: Optional[str] = None,
        on_gap: Optional[GapHandler] = None,
        read_timeout: Optional[float] = DEFAULT_STREAM_READ_TIMEOUT,
        max_retries: Optional[int] = None,
    ) -> AsyncIterator[Tuple[str, Article]]:
        """New articles as they're added (``GET /v1/news/stream``).

        Yields ``(event_id, article)``. When the connection drops, or the
        server closes the stream with a code that allows it, it reconnects
        and resumes after the last event id it yielded (or ``last_event_id``).
        ``on_gap(code, message)`` is called (and awaited if it returns an awaitable) when the server can't replay
        everything since that id; backfill with :meth:`news`.

        Raises :class:`StreamClosedError` if the server closes the stream
        for a reason reconnecting can't fix (e.g. ``api_key_disabled``), and
        the usual errors if connecting fails. Failed connection attempts in
        a row count against ``max_retries`` (default: the client's); a
        successful connection resets the count.
        """
        params = build_params(
            q=q, search_in=search_in, sources=sources, domains=domains,
            exclude_domains=exclude_domains, language=language, category=category,
            country=country,
        )
        url = self.base_url + "/v1/news/stream"
        timeout = stream_timeout(self.timeout, read_timeout)
        retries = self.max_retries if max_retries is None else max(0, int(max_retries))
        last_id = last_event_id
        failures = 0
        ever_opened = False
        delay_ms: Optional[int] = None

        while True:
            headers = dict(self._headers, Accept="text/event-stream")
            if last_id:
                headers["Last-Event-ID"] = last_id
            opened = False
            error: Optional[RawfeedError] = None
            cause: Optional[BaseException] = None
            try:
                async with self._http.stream("GET", url, params=params, headers=headers, timeout=timeout) as response:
                    if not response.is_success:
                        await response.aread()
                        error = error_from_response(response)
                    else:
                        opened = ever_opened = True
                        failures = 0
                        decoder = SSEDecoder(last_id)
                        async for line in response.aiter_lines():
                            sse = decoder.feed(line)
                            if decoder.retry is not None:
                                delay_ms = decoder.retry
                            if sse is None:
                                continue
                            if sse.id:
                                last_id = sse.id
                            if sse.event == "gap":
                                if on_gap is not None:
                                    ret = on_gap(*detail(sse.data))
                                    if inspect.isawaitable(ret):
                                        await ret
                                continue
                            result = handle_event(sse)
                            if result is RECONNECT:
                                break
                            if isinstance(result, tuple):
                                yield result
            except httpx.TransportError as exc:
                if not opened:
                    error = APIConnectionError(str(exc) or type(exc).__name__)
                    cause = exc

            if error is not None:
                wait = retry_wait(error, failures, reconnecting=ever_opened) if failures < retries else None
                if wait is None:
                    raise error from cause
                failures += 1
                await self._sleep(wait)
                continue
            # The stream ended, dropped or was closed: reconnect after the
            # delay the server asked for.
            await self._sleep((delay_ms if delay_ms is not None else 1000) / 1000.0)
