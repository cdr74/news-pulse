"""GitHub Releases REST API collector with optional token and prerelease filtering."""

from __future__ import annotations

from datetime import datetime

import httpx

from pulse.core.models import RawNewsItem, SourceConfig
from pulse.ingestion.base import (
    CollectorError,
    parse_feed_datetime,
    request_with_retry,
    strip_html_to_text,
)


def _format_release_title(source_name: str, release_name: str, tag_name: str) -> str:
    label = release_name.strip() or tag_name.strip()
    if not label:
        return source_name
    base_name = source_name.removesuffix(" Releases").strip().lower()
    if base_name and base_name in label.lower():
        return label
    return f"{source_name}: {label}"


class GitHubReleasesCollector:
    """Async collector querying the GitHub Releases REST API."""

    def __init__(
        self,
        *,
        github_token: str | None = None,
        max_retries: int = 2,
        backoff_seconds: float = 0.5,
    ) -> None:
        self._github_token = github_token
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
        per_page_raw = source.query_params.get("per_page", 20)
        per_page = int(per_page_raw) if isinstance(per_page_raw, int | float) else 20
        per_page = max(1, min(per_page, 100))

        include_prereleases = bool(source.query_params.get("include_prereleases", False))

        headers: dict[str, str] = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._github_token:
            headers["Authorization"] = f"Bearer {self._github_token}"

        response = await request_with_retry(
            client,
            source.url,
            params={"per_page": per_page},
            headers=headers,
            max_retries=self._max_retries,
            base_backoff_seconds=self._backoff_seconds,
        )

        if (
            response.status_code in {403, 429}
            and response.headers.get("X-RateLimit-Remaining") == "0"
        ):
            raise CollectorError(
                f"GitHub API rate limit exceeded for {source.id!r}. "
                "Set GITHUB_TOKEN in .env to raise hourly limits."
            )
        if response.status_code >= 400:
            raise CollectorError(
                f"GitHub Releases source {source.id!r} returned HTTP {response.status_code}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise CollectorError(
                f"Malformed JSON from GitHub Releases source {source.id!r}: {exc}"
            ) from exc

        if not isinstance(payload, list):
            raise CollectorError(
                f"Expected JSON list from GitHub Releases source {source.id!r}, "
                f"got {type(payload).__name__}"
            )

        items: list[RawNewsItem] = []
        seen_ids: set[str] = set()
        for entry in payload:
            if not isinstance(entry, dict):
                continue
            if entry.get("draft"):
                continue
            if entry.get("prerelease") and not include_prereleases:
                continue

            html_url = str(entry.get("html_url") or "").strip()
            if not html_url:
                continue

            published_at = (
                parse_feed_datetime(str(entry.get("published_at") or ""))
                or parse_feed_datetime(str(entry.get("created_at") or ""))
                or now
            )
            if published_at < since:
                continue

            release_name = str(entry.get("name") or "")
            tag_name = str(entry.get("tag_name") or "")
            title = _format_release_title(source.name, release_name, tag_name)
            body = strip_html_to_text(str(entry.get("body") or ""))

            item = RawNewsItem(
                profile_id=profile_id,
                source_id=source.id,
                source_name=source.name,
                source_channel=source.channel,
                is_official_vendor=source.is_official_vendor,
                authority_weight=source.authority_weight,
                canonical_url=html_url,
                raw_url=html_url,
                title=title,
                content_excerpt=body,
                published_at=published_at,
                fetched_at=now,
            )
            if item.id not in seen_ids:
                seen_ids.add(item.id)
                items.append(item)

        return items
