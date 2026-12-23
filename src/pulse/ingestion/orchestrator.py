"""Fault-isolated async ingestion orchestrator across all enabled Topic Profile sources."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime

import httpx

from pulse.core.models import (
    EngagementMetrics,
    RawNewsItem,
    SourceChannel,
    SourceConfig,
    SyncWatermark,
    TopicProfile,
)
from pulse.ingestion.base import (
    USER_AGENT,
    BaseCollector,
    CollectorOutcome,
    IngestionBatch,
)
from pulse.ingestion.community import CommunityCollector
from pulse.ingestion.github_releases import GitHubReleasesCollector
from pulse.ingestion.rss import RssAtomCollector


def _prefer_item(existing: RawNewsItem, candidate: RawNewsItem) -> RawNewsItem:
    """Merge duplicate items sharing a canonical URL across multiple channels."""
    merged_engagement = EngagementMetrics(
        points=max(existing.engagement.points, candidate.engagement.points),
        comments=max(existing.engagement.comments, candidate.engagement.comments),
    )
    preferred = existing
    if (candidate.is_official_vendor and not existing.is_official_vendor) or (
        candidate.is_official_vendor == existing.is_official_vendor
        and candidate.authority_weight > existing.authority_weight
    ):
        preferred = candidate

    best_excerpt = (
        candidate.content_excerpt
        if len(candidate.content_excerpt) > len(existing.content_excerpt)
        else existing.content_excerpt
    )
    return preferred.model_copy(
        update={
            "engagement": merged_engagement,
            "content_excerpt": best_excerpt,
        }
    )


class IngestionOrchestrator:
    """Coordinates bounded concurrent fetching across all sources in a Topic Profile."""

    def __init__(
        self,
        *,
        collectors: Mapping[SourceChannel, BaseCollector] | None = None,
        github_token: str | None = None,
        max_concurrency: int = 5,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        backoff_seconds: float = 0.5,
    ) -> None:
        self._collectors: dict[SourceChannel, BaseCollector] = (
            dict(collectors)
            if collectors is not None
            else {
                "rss": RssAtomCollector(max_retries=max_retries, backoff_seconds=backoff_seconds),
                "github_releases": GitHubReleasesCollector(
                    github_token=github_token,
                    max_retries=max_retries,
                    backoff_seconds=backoff_seconds,
                ),
                "community": CommunityCollector(
                    max_retries=max_retries, backoff_seconds=backoff_seconds
                ),
            }
        )
        self._max_concurrency = max(1, max_concurrency)
        self._timeout_seconds = timeout_seconds

    async def ingest_profile(
        self,
        profile: TopicProfile,
        since: datetime,
        *,
        now: datetime | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> IngestionBatch:
        """Ingest all enabled sources for ``profile`` with per-source error isolation."""
        run_now = (now or datetime.now(tz=UTC)).astimezone(UTC)
        since_utc = since.astimezone(UTC)
        enabled = profile.enabled_sources()
        semaphore = asyncio.Semaphore(self._max_concurrency)

        async def _fetch_one(
            source: SourceConfig, active_client: httpx.AsyncClient
        ) -> CollectorOutcome:
            collector = self._collectors.get(source.channel)
            if collector is None:
                return CollectorOutcome(
                    source_id=source.id,
                    items=[],
                    status="error",
                    error=f"No collector registered for channel {source.channel!r}",
                )
            async with semaphore:
                try:
                    fetched = await collector.fetch(
                        source=source,
                        profile_id=profile.id,
                        since=since_utc,
                        now=run_now,
                        client=active_client,
                    )
                except Exception as exc:
                    return CollectorOutcome(
                        source_id=source.id,
                        items=[],
                        status="error",
                        error=str(exc),
                    )
            latest_pub = max((item.published_at for item in fetched), default=None)
            return CollectorOutcome(
                source_id=source.id,
                items=fetched,
                status="ok",
                latest_published_at=latest_pub,
            )

        if client is not None:
            outcomes = list(await asyncio.gather(*(_fetch_one(src, client) for src in enabled)))
        else:
            async with httpx.AsyncClient(
                timeout=self._timeout_seconds,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            ) as managed_client:
                outcomes = list(
                    await asyncio.gather(*(_fetch_one(src, managed_client) for src in enabled))
                )

        deduped_items: dict[str, RawNewsItem] = {}
        watermarks: list[SyncWatermark] = []
        for outcome in outcomes:
            watermarks.append(
                SyncWatermark(
                    profile_id=profile.id,
                    source_id=outcome.source_id,
                    last_synced_at=run_now,
                    last_item_published_at=outcome.latest_published_at,
                    items_fetched=len(outcome.items),
                    last_status=outcome.status,
                    last_error=outcome.error,
                )
            )
            for item in outcome.items:
                existing = deduped_items.get(item.id)
                deduped_items[item.id] = item if existing is None else _prefer_item(existing, item)

        merged_items = sorted(
            deduped_items.values(),
            key=lambda item: (item.published_at, item.id),
            reverse=True,
        )
        return IngestionBatch(
            profile_id=profile.id,
            fetched_at=run_now,
            items=merged_items,
            outcomes=outcomes,
            watermarks=watermarks,
        )
