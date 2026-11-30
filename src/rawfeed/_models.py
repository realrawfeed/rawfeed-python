from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Generic, List, Mapping, Optional, TypeVar

__all__ = ["ArticleSource", "Article", "PageMeta", "Page", "Source", "parse_datetime"]

T = TypeVar("T")


def parse_datetime(value: Any) -> Optional[datetime]:
    """Parse an ISO 8601 time from the API (e.g. ``2026-11-27T22:27:09Z``)."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    # Python < 3.11 accepts only 0, 3 or 6 fraction digits.
    if "." in text:
        head, _, rest = text.partition(".")
        digits = ""
        i = 0
        while i < len(rest) and rest[i].isdigit():
            digits += rest[i]
            i += 1
        text = head + "." + (digits + "000000")[:6] + rest[i:]
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _str_or_none(value: Any) -> Optional[str]:
    return None if value is None else str(value)


@dataclass(frozen=True)
class ArticleSource:
    id: str
    name: str

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "ArticleSource":
        return cls(id=str(d.get("id", "")), name=str(d.get("name", "")))


@dataclass(frozen=True)
class Article:
    """An article or a filing.

    ``raw`` holds the JSON object as received, including any fields added
    to the API after this version of the library.
    """

    source: ArticleSource
    title: str
    url: str
    published_at: Optional[datetime]
    author: Optional[str] = None
    description: Optional[str] = None
    image_url: Optional[str] = None
    content: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Article":
        return cls(
            source=ArticleSource.from_dict(d.get("source") or {}),
            title=str(d.get("title", "")),
            url=str(d.get("url", "")),
            published_at=parse_datetime(d.get("published_at")),
            author=_str_or_none(d.get("author")),
            description=_str_or_none(d.get("description")),
            image_url=_str_or_none(d.get("image_url")),
            content=_str_or_none(d.get("content")),
            raw=dict(d),
        )


@dataclass(frozen=True)
class PageMeta:
    """``total`` counts matching articles up to 10,000."""

    total: int
    page: int
    per_page: int

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "PageMeta":
        return cls(
            total=int(d.get("total", 0)),
            page=int(d.get("page", 1)),
            per_page=int(d.get("per_page", 0)),
        )


@dataclass(frozen=True)
class Page(Generic[T]):
    """One page of results: the items in ``data``, paging in ``meta``."""

    data: List[T]
    meta: PageMeta

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self.data)

    def __len__(self) -> int:
        return len(self.data)


@dataclass(frozen=True)
class Source:
    """A source you can query; use ``id`` in the ``sources`` parameter."""

    id: str
    name: str
    description: str
    url: str
    category: Optional[str] = None
    language: Optional[str] = None
    country: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Source":
        return cls(
            id=str(d.get("id", "")),
            name=str(d.get("name", "")),
            description=str(d.get("description") or ""),
            url=str(d.get("url", "")),
            category=_str_or_none(d.get("category")),
            language=_str_or_none(d.get("language")),
            country=_str_or_none(d.get("country")),
            raw=dict(d),
        )


def article_page(body: Mapping[str, Any]) -> Page[Article]:
    return Page(
        data=[Article.from_dict(a) for a in body.get("data") or []],
        meta=PageMeta.from_dict(body.get("meta") or {}),
    )
