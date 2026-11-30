from __future__ import annotations

from typing import Any, Mapping, Optional

__all__ = [
    "RawfeedError",
    "InvalidRequestError",
    "AuthenticationError",
    "PermissionDeniedError",
    "RateLimitError",
    "APIError",
    "APIConnectionError",
    "StreamClosedError",
]


class RawfeedError(Exception):
    """Base class for every error raised by this library.

    ``status`` is the HTTP status (``None`` when there was no response),
    ``code`` the API's stable error code, e.g. ``invalid_parameter``, and
    ``message`` its readable explanation.
    """

    def __init__(
        self,
        message: str,
        *,
        status: Optional[int] = None,
        code: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.headers = dict(headers) if headers is not None else {}
        self.body = body

    def __str__(self) -> str:
        parts = []
        if self.status is not None:
            parts.append(str(self.status))
        if self.code:
            parts.append(self.code)
        prefix = " ".join(parts)
        return f"{prefix}: {self.message}" if prefix else self.message

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(status={self.status!r}, code={self.code!r}, "
            f"message={self.message!r})"
        )


class InvalidRequestError(RawfeedError):
    """400: a parameter is unknown or has a value the API doesn't accept."""


class AuthenticationError(RawfeedError):
    """401: the API key is missing, invalid or disabled."""


class PermissionDeniedError(RawfeedError):
    """403: the request isn't allowed, e.g. a plan without stream slots."""


class RateLimitError(RawfeedError):
    """429: over a per-minute limit, the daily quota, or the stream slots.

    ``retry_after`` is the server's Retry-After in seconds, if it sent one.
    Only ``code == "rate_limited"`` clears by waiting a short while;
    ``daily_quota_exceeded`` lasts until 00:00 UTC.
    """

    def __init__(
        self,
        message: str,
        *,
        status: Optional[int] = None,
        code: Optional[str] = None,
        headers: Optional[Mapping[str, str]] = None,
        body: Any = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message, status=status, code=code, headers=headers, body=body)
        self.retry_after = retry_after


class APIError(RawfeedError):
    """5xx: something failed on the server, or a search took too long."""


class APIConnectionError(RawfeedError):
    """The request didn't get a response: a network error or a timeout."""


class StreamClosedError(RawfeedError):
    """A stream was closed by the server with a code that reconnecting won't fix."""
