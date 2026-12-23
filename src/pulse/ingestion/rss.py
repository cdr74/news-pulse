"""Zero-dependency stdlib XML RSS 2.0 / RSS 1.0 / Atom 1.0 collector."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime

import httpx

from pulse.core.models import RawNewsItem, SourceConfig
from pulse.core.urls import canonicalize_url
from pulse.ingestion.base import (
    CollectorError,
    FeedParseError,
    parse_feed_datetime,
    request_with_retry,
    strip_html_to_text,
)

_ATOM_NS = "{http://www.w3.org/2005/Atom}"
_CONTENT_NS = "{http://purl.org/rss/1.0/modules/content/}"
_DC_NS = "{http://purl.org/dc/elements/1.1/}"
_RDF_RSS_NS = "{http://purl.org/rss/1.0/}"

_INVALID_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_BARE_AMPERSAND_RE = re.compile(r"&(?!#(?:\d+|x[0-9a-fA-F]+);|[a-zA-Z][a-zA-Z0-9]*;)")


def _sanitize_xml(raw_xml: str) -> str:
    cleaned = _INVALID_XML_CTRL_RE.sub("", raw_xml)
    return _BARE_AMPERSAND_RE.sub("&amp;", cleaned)


def _parse_xml_root(xml_text: str, source_url: str) -> ET.Element:
    try:
        return ET.fromstring(xml_text)
    except ET.ParseError:
        sanitized = _sanitize_xml(xml_text)
        try:
            return ET.fromstring(sanitized)
        except ET.ParseError as exc:
            raise FeedParseError(f"Malformed RSS/Atom XML from {source_url}: {exc}") from exc


def _first_text(node: ET.Element, tag_names: tuple[str, ...]) -> str:
    for tag in tag_names:
        child = node.find(tag)
        if child is not None and child.text and child.text.strip():
            return child.text.strip()
    return ""


def _extract_rss_url(item_node: ET.Element) -> str | None:
    for tag in ("link", f"{_RDF_RSS_NS}link", "guid"):
        child = item_node.find(tag)
        if child is not None and child.text and child.text.strip():
            candidate = child.text.strip()
            try:
                canonicalize_url(candidate)
                return candidate
            except ValueError:
                continue
    return None


def _extract_atom_url(entry_node: ET.Element) -> str | None:
    fallback_href: str | None = None
    for link_el in entry_node.findall(f"{_ATOM_NS}link"):
        href = (link_el.attrib.get("href") or "").strip()
        if not href:
            continue
        rel = (link_el.attrib.get("rel") or "alternate").strip().lower()
        if rel == "alternate":
            return href
        if fallback_href is None:
            fallback_href = href
    return fallback_href


class RssAtomCollector:
    """Async RSS/Atom collector built on Python stdlib ``xml.etree.ElementTree``."""

    def __init__(self, *, max_retries: int = 2, backoff_seconds: float = 0.5) -> None:
        self._max_retries = max_retries
        self._backoff_seconds = backoff_seconds

    async def fetch(
        self,
        source: SourceConfig,
        profile_id: str,
        since: datetime,
        now: datetime,
        client: httpx.AsyncClient,
    ) -> list[RawNewsItem]:
        response = await request_with_retry(
            client,
            source.url,
            max_retries=self._max_retries,
            base_backoff_seconds=self._backoff_seconds,
        )
        if response.status_code >= 400:
            raise CollectorError(
                f"RSS/Atom source {source.id!r} returned HTTP {response.status_code}"
            )

        root = _parse_xml_root(response.text, source.url)
        rss_items = root.findall(".//item") or root.findall(f".//{_RDF_RSS_NS}item")
        atom_entries = root.findall(f".//{_ATOM_NS}entry")

        results: list[RawNewsItem] = []
        seen_ids: set[str] = set()

        if rss_items:
            for node in rss_items:
                item = self._parse_rss_item(node, source, profile_id, since, now)
                if item is not None and item.id not in seen_ids:
                    seen_ids.add(item.id)
                    results.append(item)
        elif atom_entries:
            for node in atom_entries:
                item = self._parse_atom_entry(node, source, profile_id, since, now)
                if item is not None and item.id not in seen_ids:
                    seen_ids.add(item.id)
                    results.append(item)
        else:
            raise FeedParseError(
                f"Unrecognized XML feed format (root tag {root.tag!r}) from {source.url}"
            )

        return results

    def _parse_rss_item(
        self,
        node: ET.Element,
        source: SourceConfig,
        profile_id: str,
        since: datetime,
        now: datetime,
    ) -> RawNewsItem | None:
        title = strip_html_to_text(_first_text(node, ("title", f"{_RDF_RSS_NS}title")), 500)
        url = _extract_rss_url(node)
        if not title or url is None:
            return None

        raw_date = _first_text(
            node,
            ("pubDate", f"{_DC_NS}date", f"{_ATOM_NS}published", f"{_ATOM_NS}updated"),
        )
        published_at = parse_feed_datetime(raw_date) or now
        if published_at < since:
            return None

        raw_body = _first_text(
            node,
            (f"{_CONTENT_NS}encoded", "description", f"{_RDF_RSS_NS}description"),
        )
        return RawNewsItem(
            profile_id=profile_id,
            source_id=source.id,
            source_name=source.name,
            source_channel=source.channel,
            is_official_vendor=source.is_official_vendor,
            authority_weight=source.authority_weight,
            canonical_url=url,
            raw_url=url,
            title=title,
            content_excerpt=strip_html_to_text(raw_body),
            published_at=published_at,
            fetched_at=now,
        )

    def _parse_atom_entry(
        self,
        node: ET.Element,
        source: SourceConfig,
        profile_id: str,
        since: datetime,
        now: datetime,
    ) -> RawNewsItem | None:
        title = strip_html_to_text(_first_text(node, (f"{_ATOM_NS}title",)), 500)
        url = _extract_atom_url(node)
        if not title or url is None:
            return None

        raw_date = _first_text(
            node,
            (f"{_ATOM_NS}published", f"{_ATOM_NS}updated", f"{_DC_NS}date"),
        )
        published_at = parse_feed_datetime(raw_date) or now
        if published_at < since:
            return None

        raw_body = _first_text(node, (f"{_ATOM_NS}content", f"{_ATOM_NS}summary"))
        return RawNewsItem(
            profile_id=profile_id,
            source_id=source.id,
            source_name=source.name,
            source_channel=source.channel,
            is_official_vendor=source.is_official_vendor,
            authority_weight=source.authority_weight,
            canonical_url=url,
            raw_url=url,
            title=title,
            content_excerpt=strip_html_to_text(raw_body),
            published_at=published_at,
            fetched_at=now,
        )
