# rawfeed

The official Python client for the [Rawfeed API](https://rawfeed.dev/):
market news and SEC EDGAR filings, with search, paging, live streams and
webhook verification.

- Sync `Client` and async `AsyncClient`, built on [httpx](https://www.python-httpx.org/)
- Typed results (dataclasses) and a `py.typed` marker
- Retries with backoff on rate limits (honouring `Retry-After`), server errors and connection errors
- Auto-paging iterators
- Server-sent event streams that reconnect and resume
- Webhook signature verification (Standard Webhooks)

Python 3.10 or later.

## Install

```sh
pip install rawfeed
```

## Quick start

Create a key in the app under **API keys**, then:

```sh
export RAWFEED_API_KEY=nk_...
```

```python
from rawfeed import Client

client = Client()  # reads RAWFEED_API_KEY; or Client("nk_...")

page = client.headlines(country="us", category="business", per_page=5)
for article in page.data:
    print(article.published_at, article.source.name, article.title)

print(page.meta.total, page.meta.page, page.meta.per_page)
```

Every method takes keyword arguments named after the API's parameters.
Lists are joined with commas for you, `None` values aren't sent, and `from`
is spelled `from_` because `from` is a Python keyword. `from_` and `to`
take a string, a `date` or a `datetime` (naive datetimes are treated as UTC).

```python
from datetime import date

page = client.news(
    q="(merger OR acquisition) AND bank",
    search_in=["title", "description"],
    sources=["cnbc", "market-watch"],
    language="en",
    from_=date(2026, 11, 21),
    to="2026-11-28",
    sort="relevance",
    per_page=20,
)
```

| Method | Endpoint | Parameters |
| --- | --- | --- |
| `news(...)` | `GET /v1/news` | `q`, `search_in`, `sources`, `domains`, `exclude_domains`, `language`, `category`, `country`, `from_`, `to`, `sort`, `page`, `per_page` |
| `headlines(...)` | `GET /v1/news/headlines` | as `news`, without `from_`, `to` and `sort` |
| `filings(...)` | `GET /v1/news/filings` | as `news`, without `category` |
| `sources(...)` | `GET /v1/news/sources` | `category`, `country`, `language` |
| `stream(...)` | `GET /v1/news/stream` | the filters: `q`, `search_in`, `sources`, `domains`, `exclude_domains`, `language`, `category`, `country` |

`news`, `headlines` and `filings` return a `Page` with `data` (a list of
`Article`) and `meta` (`total`, `page`, `per_page`). `sources` returns a list
of `Source`. Each `Article` has `source` (`id`, `name`), `author`, `title`,
`description`, `url`, `image_url`, `published_at` (a timezone-aware
`datetime`) and `content`; `raw` holds the JSON object as received.

The base URL defaults to `https://api.rawfeed.io`; change it with
`base_url=` or the `RAWFEED_BASE_URL` environment variable. Use the client as a
context manager, or call `close()`, to release its connections.

## SEC filings

Filings arrive as articles from the sources `sec-edgar` (company reports,
offerings, stakes, mergers, proxies) and `sec-insider` (Forms 3, 4, 5 and
144). Titles name the form, so filter by form with `q`:

```python
# 8-K current reports
for f in client.filings(q='"8-K"', per_page=5).data:
    print(f.published_at, f.author, f.title)
    print("  ", f.url)  # the filing's index page on sec.gov

# Insider trades (Form 4) at one company
page = client.news(sources=["sec-insider"], q='"form 4" jefferies', per_page=1)
```

## Paging

`iter_news(...)` and `iter_filings(...)` take the same parameters as `news`
and `filings` and yield every matching article, fetching pages as they go:

```python
for article in client.iter_filings(q='"8-K"', from_="2026-11-01"):
    print(article.title)
```

They stop after the last page, or before `page × per_page` would pass the
API's limit of 10,000 results. To go further back, narrow the search with
`from_` and `to`. Each page is one request against your plan.

## Streaming

`stream(...)` yields `(event_id, article)` for new articles as they're added:

```python
def on_gap(code, message):
    # Some events since the resume point are no longer available.
    print("missed events:", message)  # backfill with client.news(from_=...)

for event_id, article in client.stream(category="filings", on_gap=on_gap):
    print(event_id, article.title)
```

If the connection drops, or the server closes the stream with a code that
allows reconnecting (for example `slow_consumer`, or `service_unavailable`
during a restart), it reconnects after the delay the server asks for and
resumes after the last event it yielded, sending `Last-Event-ID`. Pass
`last_event_id=` to resume from an id you saved earlier. If the server
closes the stream for a reason reconnecting can't fix, such as
`api_key_disabled`, `stream()` raises `StreamClosedError`. Connection
attempts that fail in a row count against `max_retries`; a successful
connection resets the count.

The server sends a comment every 15 seconds, so a stream with no new
articles stays open; `read_timeout` (default 60 seconds) is how long
`stream()` waits for anything before reconnecting. With the default
`max_retries=2`, a stream gives up after three failed connection attempts in
a row (a few seconds); for a long-running consumer that should ride out a
server restart, pass a larger value, e.g. `stream(max_retries=20)`.

Each open stream uses one of your plan's stream slots until it's closed:
leaving a `for` loop over `stream()` closes it.

## Async

`AsyncClient` has the same methods; `iter_news`, `iter_filings` and `stream`
are async iterators, and `on_gap` may be a coroutine function. Leaving an
`async for` loop early doesn't close an async generator straight away, so
close the stream yourself to free its slot:

```python
stream = client.stream(sources=["sec-insider"])
try:
    async for event_id, article in stream:
        if article.author == "HANDLER RICHARD B":
            break
finally:
    await stream.aclose()
```

```python
import asyncio
from rawfeed import AsyncClient

async def main():
    async with AsyncClient() as client:
        page = await client.filings(q='"8-K"', per_page=1)
        print(page.data[0].title)

        async for event_id, article in client.stream(sources=["sec-insider"]):
            print(event_id, article.title)

asyncio.run(main())
```

## Webhooks

Webhooks sent to your own HTTPS endpoint are signed to the
[Standard Webhooks](https://www.standardwebhooks.com) spec with the
`whsec_...` secret shown when you create the webhook. Verify each request
with the raw body, exactly as received:

```python
from rawfeed import webhooks
from rawfeed.webhooks import WebhookMessage, WebhookVerificationError

# Flask
@app.post("/hooks/rawfeed")
def receive():
    try:
        payload = webhooks.verify(WEBHOOK_SECRET, request.headers, request.get_data())
    except WebhookVerificationError:
        return "", 400
    message = WebhookMessage.from_dict(payload)
    if message.type == "news.published":
        for article in message.articles:
            print(article.title, article.url)
    return "", 204
```

`verify(secret, headers, body, tolerance=300)` checks the `webhook-id`,
`webhook-timestamp` and `webhook-signature` headers, rejects timestamps more
than `tolerance` seconds from now, compares every `v1` signature in constant
time, and returns the decoded JSON. It raises `WebhookVerificationError`
otherwise. `webhook-id` is the same when a batch is retried, so you can use
it to drop duplicates. `webhooks.sign(secret, msg_id, timestamp, body)`
computes a signature, for testing your endpoint.

A `WebhookMessage` has `type` (`news.published`, or `webhook.test` from the
app's "Send test" button), `timestamp`, `webhook` (`id`, `name`), `articles`
(the newest matching articles, up to 10; webhook articles have no `content`)
and `more` (matching articles since the last message that aren't in this one).

## Errors

Every error is a `RawfeedError` with `status` (the HTTP status, or
`None`), `code` (the API's stable error code) and `message`:

| Exception | When |
| --- | --- |
| `InvalidRequestError` | 400, e.g. `invalid_parameter` |
| `AuthenticationError` | 401: `missing_api_key`, `invalid_api_key`, `api_key_disabled` |
| `PermissionDeniedError` | 403, e.g. a plan without stream slots |
| `RateLimitError` | 429: `rate_limited`, `daily_quota_exceeded`, `too_many_streams`; `retry_after` holds Retry-After in seconds |
| `APIError` | 5xx: `internal_error`, `service_unavailable` |
| `APIConnectionError` | no response: a network error or a timeout |
| `StreamClosedError` | a stream closed for a reason reconnecting can't fix |
| `WebhookVerificationError` | a webhook request failed verification |

```python
from rawfeed import Client, InvalidRequestError, RateLimitError

client = Client(max_retries=3, timeout=10)
try:
    page = client.news(q="tesla earnings", per_page=20)
except InvalidRequestError as e:
    print("bad request:", e.message)
except RateLimitError as e:
    if e.code == "daily_quota_exceeded":
        print("daily quota used up; it resets at 00:00 UTC")
    else:
        print("slow down; retry after", e.retry_after)
```

### Retries

With `max_retries` (default 2), a request is retried when it gets 429
`rate_limited`, a 5xx or a connection error. It waits for `Retry-After` when
the server sends one (and raises instead if that's over 60 seconds), and
otherwise backs off exponentially from half a second. `daily_quota_exceeded`,
`too_many_streams` and every 4xx are raised straight away. Set
`max_retries=0` to turn retries off.

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'
pytest
```

The integration tests in `tests/test_integration.py` talk to a real server
and run only when `RAWFEED_API_KEY` and `RAWFEED_BASE_URL` are set:

```sh
RAWFEED_API_KEY=nk_... RAWFEED_BASE_URL=https://api.rawfeed.io pytest tests/test_integration.py
```

## Licence

MIT. See [LICENSE](LICENSE).
