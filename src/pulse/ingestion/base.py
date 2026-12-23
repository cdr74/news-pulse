"""Shared collector protocols, polite HTTP retry helpers, and HTML/date normalization."""

from __future__ import annotations

import asyncio
import email.utils
import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Protocol

import httpx

from pulse.core.models import RawNewsItem, SourceConfig, SyncStatus, SyncWatermark

USER_AGENT = "news-pulse/0.1 (+https://github.com/cdr74/news-pulse)"
RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 502, 503, 504})
MAX_EXCERPT_CHARS: int = 2000
_WHITESPACE_RE = re.compile(r"\s+")


class CollectorError(Exception):
    """Raised when a collector fails to retrieve or decode a source."""


class FeedParseError(CollectorError):
    """Raised when an RSS/Atom XML payload cannot be parsed even after sanitization."""


@dataclass(frozen=True, slots=True)
class CollectorOutcome:
    """Result of executing a single source collector."""

    source_id: str
    items: list[RawNewsItem]
    status: SyncStatus
    error: str | None = None
    latest_published_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class IngestionBatch:
    """Aggregated result of ingesting all enabled sources in a Topic Profile."""

    profile_id: str
    fetched_at: datetime
    items: list[RawNewsItem]
    outcomes: list[CollectorOutcome]
    watermarks: list[SyncWatermark]


class BaseCollector(Protocol):
    """Async collector protocol implemented per source channel."""

    async def fetch(
        self,
        source: SourceConfig,
        profile_id: str,
        since: datetime,
        now: datetime,
        client: httpx.AsyncClient,
    ) -> list[RawNewsItem]:
        """Fetch and normalize items published on or after ``since``."""
        ...


class _PlainTextHTMLParser(HTMLParser):
    """Stdlib HTML-to-text stripper ignoring script/style subtrees."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._skip_depth: int = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        lowered = tag.lower()
        if lowered in {"script", "style"}:
            self._skip_depth += 1
        elif lowered in {"p", "br", "li", "div", "h1", "h2", "h3", "h4", "tr"}:
            self._chunks.append(" ")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"script", "style"} and self._skip_depth > 0:
            self._skip_depth -= 1
        elif lowered in {"p", "li", "div", "h1", "h2", "h3", "h4"}:
            self._chunks.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._chunks.append(data)

    def get_text(self) -> str:
        return "".join(self._chunks)


def strip_html_to_text(raw: str, max_chars: int = MAX_EXCERPT_CHARS) -> str:
    """Convert HTML or rich text to clean single-spaced plain text bounded to ``max_chars``."""
    if not raw:
        return ""
    parser = _PlainTextHTMLParser()
    parser.feed(raw)
    parser.close()
    text = html.unescape(parser.get_text())
    collapsed = _WHITESPACE_RE.sub(" ", text).strip()
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 1].rstrip() + "…"


def parse_feed_datetime(value: str | None) -> datetime | None:
    """Parse an ISO-8601 or RFC-2822 feed timestamp into a UTC-aware ``datetime``."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None

    # 1. Try ISO-8601 (Atom / dc:date / GitHub / HN)
    iso_candidate = f"{cleaned[:-1]}+00:00" if cleaned.endswith(("Z", "z")) else cleaned
    try:
        parsed_iso = datetime.fromisoformat(iso_candidate)
        if parsed_iso.tzinfo is None or parsed_iso.utcoffset() is None:
            return parsed_iso.replace(tzinfo=UTC)
        return parsed_iso.astimezone(UTC)
    except ValueError:
        pass

    # 2. Try RFC-2822 (RSS pubDate)
    try:
        parsed_rfc = email.utils.parsedate_to_datetime(cleaned)
        if parsed_rfc.tzinfo is None or parsed_rfc.utcoffset() is None:
            return parsed_rfc.replace(tzinfo=UTC)
        return parsed_rfc.astimezone(UTC)
    except (TypeError, ValueError):
        return None


def _retry_delay_seconds(
    response: httpx.Response | None, attempt: int, base_backoff: float
) -> float:
    if base_backoff <= 0.0:
        return 0.0
    if response is not None:
        retry_after = response.headers.get("Retry-After")
        if retry_after is not None:
            try:
                return min(float(retry_after), 5.0)
            except ValueError:
                pass
    return float(base_backoff * (2**attempt))


async def request_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, str | int] | None = None,
    headers: dict[str, str] | None = None,
    max_retries: int = 2,
    base_backoff_seconds: float = 0.5,
) -> httpx.Response:
    """Execute an HTTP GET with bounded retries on transient 429/5xx and transport errors."""
    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            response = await client.get(url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            last_error = exc
            if attempt >= max_retries:
                raise CollectorError(f"HTTP transport error fetching {url}: {exc}") from exc
            delay = _retry_delay_seconds(None, attempt, base_backoff_seconds)
            if delay > 0.0:
                await asyncio.sleep(delay)
            continue

        if response.status_code in RETRYABLE_STATUS_CODES and attempt < max_retries:
            delay = _retry_delay_seconds(response, attempt, base_backoff_seconds)
            if delay > 0.0:
                await asyncio.sleep(delay)
            continue

        return response

    raise CollectorError(f"Exhausted retries fetching {url}: {last_error}")
