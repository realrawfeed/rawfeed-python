"""Code shared by the sync and async clients: configuration, parameters,
error mapping, the retry policy and stream event handling."""

from __future__ import annotations

import json
import os
import random
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple, Union

import httpx

from ._exceptions import (
    APIConnectionError,
    APIError,
    AuthenticationError,
    InvalidRequestError,
    PermissionDeniedError,
    RateLimitError,
    RawfeedError,
    StreamClosedError,
)
from ._models import Article
from ._sse import ServerSentEvent
from ._version import __version__

DEFAULT_BASE_URL = "https://api.rawfeed.io"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_STREAM_READ_TIMEOUT = 60.0
# A Retry-After longer than this isn't waited for; the error is raised.
MAX_RETRY_WAIT = 60.0
# page x per_page can't pass this.
RESULT_WINDOW = 10_000

StrList = Union[str, Iterable[str]]
DateLike = Union[str, date, datetime]
GapHandler = Callable[[str, str], Any]

# Close codes after which reconnecting can't succeed.
FATAL_CLOSE_CODES = frozenset({"missing_api_key", "invalid_api_key", "api_key_disabled"})

_PARAM_NAMES = {"from_": "from"}


def _join(value: StrList) -> str:
    if isinstance(value, str):
        return value
    return ",".join(str(v) for v in value)


def _format_time(value: DateLike) -> str:
    # datetime before date: datetime is a subclass of date.
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        text = value.astimezone(timezone.utc).isoformat()
        return text.replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


_LIST_PARAMS = frozenset({"search_in", "sources", "domains", "exclude_domains"})
_TIME_PARAMS = frozenset({"from_", "to"})


def build_params(**kwargs: Any) -> Dict[str, str]:
    """Turn keyword arguments into query parameters: drop ``None``, join
    lists with commas, format dates, and rename ``from_`` to ``from``."""
    params: Dict[str, str] = {}
    for key, value in kwargs.items():
        if value is None:
            continue
        if key in _LIST_PARAMS:
            text = _join(value)
        elif key in _TIME_PARAMS:
            text = _format_time(value)
        elif isinstance(value, bool):
            text = "true" if value else "false"
        else:
            text = str(value)
        params[_PARAM_NAMES.get(key, key)] = text
    return params


def _retry_after(headers: Mapping[str, str]) -> Optional[float]:
    value = headers.get("retry-after")
    if value is None:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when is None:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    if seconds != seconds:  # NaN
        return None
    return max(0.0, seconds)


def _error_detail(response: httpx.Response) -> Tuple[Optional[str], str, Any]:
    try:
        body = response.json()
    except (ValueError, UnicodeDecodeError):
        body = None
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        err = body["error"]
        code = err.get("code")
        message = err.get("message") or response.reason_phrase
        return (str(code) if code is not None else None), str(message), body
    text = ""
    try:
        text = response.text.strip()
    except Exception:  # pragma: no cover - undecodable body
        pass
    return None, (text[:200] or response.reason_phrase or f"HTTP {response.status_code}"), body


def error_from_response(response: httpx.Response) -> RawfeedError:
    code, message, body = _error_detail(response)
    status = response.status_code
    kwargs: Dict[str, Any] = dict(status=status, code=code, headers=response.headers, body=body)
    if status == 400:
        return InvalidRequestError(message, **kwargs)
    if status == 401:
        return AuthenticationError(message, **kwargs)
    if status == 403:
        return PermissionDeniedError(message, **kwargs)
    if status == 429:
        return RateLimitError(message, retry_after=_retry_after(response.headers), **kwargs)
    if status >= 500:
        return APIError(message, **kwargs)
    return RawfeedError(message, **kwargs)


def backoff(attempt: int) -> float:
    """Seconds to wait before retry number ``attempt`` (0-based), with jitter."""
    return min(8.0, 0.5 * (2**attempt)) * random.uniform(0.75, 1.0)


def retry_wait(error: RawfeedError, attempt: int, *, reconnecting: bool = False) -> Optional[float]:
    """How long to wait before retrying after ``error``, or ``None`` if it
    shouldn't be retried. ``reconnecting`` is true for a stream that was
    open a moment ago, whose slot the server may not have freed yet."""
    if isinstance(error, APIConnectionError):
        return backoff(attempt)
    if isinstance(error, RateLimitError):
        if error.code == "rate_limited" or (reconnecting and error.code == "too_many_streams"):
            wait = error.retry_after if error.retry_after is not None else backoff(attempt)
            return wait if wait <= MAX_RETRY_WAIT else None
        return None
    if isinstance(error, APIError):
        wait = _retry_after(error.headers)
        if wait is None:
            return backoff(attempt)
        return wait if wait <= MAX_RETRY_WAIT else None
    return None


def resolve_api_key(api_key: Optional[str]) -> str:
    key = api_key if api_key is not None else os.environ.get("RAWFEED_API_KEY")
    if not key:
        raise AuthenticationError(
            "No API key: pass api_key=... or set the RAWFEED_API_KEY environment variable.",
            code="missing_api_key",
        )
    return key


def resolve_base_url(base_url: Optional[str]) -> str:
    url = base_url or os.environ.get("RAWFEED_BASE_URL") or DEFAULT_BASE_URL
    return url.rstrip("/")


def default_headers(api_key: str) -> Dict[str, str]:
    return {
        "X-Api-Key": api_key,
        "Accept": "application/json",
        "User-Agent": f"rawfeed-python/{__version__}",
    }


def stream_timeout(timeout: Union[float, httpx.Timeout, None], read: Optional[float]) -> httpx.Timeout:
    base = timeout if isinstance(timeout, httpx.Timeout) else httpx.Timeout(timeout)
    return httpx.Timeout(
        connect=base.connect, read=read, write=base.write, pool=base.pool
    )


class _Reconnect:
    """Returned by handle_event for a ``close`` that reconnecting can fix."""


RECONNECT = _Reconnect()


def handle_event(sse: ServerSentEvent) -> Union[Tuple[str, Article], _Reconnect, None]:
    """Interpret one ``article`` or ``close`` event.

    Returns ``(event_id, Article)`` for an article and ``RECONNECT`` for a
    ``close`` that reconnecting can fix; raises :class:`StreamClosedError`
    for one it can't. Returns ``None`` for anything else. ``gap`` events are
    handled by the caller.
    """
    if sse.event == "article":
        try:
            data = json.loads(sse.data)
        except ValueError:
            return None
        return (sse.id or "", Article.from_dict(data))
    if sse.event == "close":
        code, message = detail(sse.data)
        if code in FATAL_CLOSE_CODES:
            raise StreamClosedError(message, code=code)
        return RECONNECT
    return None


def detail(data: str) -> Tuple[str, str]:
    try:
        d = json.loads(data)
    except ValueError:
        return "", data
    if not isinstance(d, dict):
        return "", data
    return str(d.get("code") or ""), str(d.get("message") or "")
