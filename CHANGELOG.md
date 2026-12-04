# Changelog

## 0.1.0 (2026-12-04)

First release.

- `Client` and `AsyncClient` for `GET /v1/news`, `/v1/news/headlines`,
  `/v1/news/filings` and `/v1/news/sources`, with typed results (`Page`,
  `PageMeta`, `Article`, `ArticleSource`, `Source`).
- API key from the argument or `RAWFEED_API_KEY`; base URL from the argument,
  `RAWFEED_BASE_URL` or `https://api.rawfeed.io`.
- Retries on 429 `rate_limited`, 5xx and connection errors, honouring
  `Retry-After`.
- `iter_news` and `iter_filings` page through results up to the API's
  10,000-result limit.
- `stream` for the server-sent event stream, reconnecting and resuming with
  `Last-Event-ID`, with an `on_gap` callback and `StreamClosedError`.
- `rawfeed.webhooks`: `verify` and `sign` for Standard Webhooks v1
  signatures, and `WebhookMessage`.
- Exceptions: `RawfeedError`, `InvalidRequestError`,
  `AuthenticationError`, `PermissionDeniedError`, `RateLimitError`,
  `APIError`, `APIConnectionError`, `StreamClosedError`,
  `WebhookVerificationError`.
