"""HackerNews Algolia community collector with multi-query fan-out and deduplication."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from pulse.core.models import EngagementMetrics, RawNewsItem, SourceConfig
from pulse.ingestion.base import (
    CollectorError,
    parse_feed_datetime,
    request_with_retry,
    strip_html_to_text,
)


def _extract_queries(source: SourceConfig) -> list[str]:
    raw_queries = source.query_params.get("queries")
    if isinstance(raw_queries, list):
        cleaned = [q.strip() for q in raw_queries if isinstance(q, str) and q.strip()]
        if cleaned:
            return cleaned
    single = source.query_params.get("query")
    if isinstance(single, str) and single.strip():
        return [single.strip()]
    return [""]


def _parse_hn_timestamp(hit: dict[str, object], fallback: datetime) -> datetime:
    created_at_raw = hit.get("created_at")
    if isinstance(created_at_raw, str):
        parsed = parse_feed_datetime(created_at_raw)
        if parsed is not None:
            return parsed
    created_at_i = hit.get("created_at_i")
    if isinstance(created_at_i, int | float):
        return datetime.fromtimestamp(float(created_at_i), tz=UTC)
    return fallback


class CommunityCollector:
    """Async HackerNews Algolia collector supporting multi-query fan-out."""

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
        queries = _extract_queries(source)
        tags = str(source.query_params.get("tags", "story"))
        min_points_raw = source.query_params.get("min_points", 0)
        min_points = int(min_points_raw) if isinstance(min_points_raw, int | float) else 0
        hits_per_page_raw = source.query_params.get("hits_per_page", 30)
        hits_per_page = int(hits_per_page_raw) if isinstance(hits_per_page_raw, int | float) else 30
        hits_per_page = max(1, min(hits_per_page, 100))

        since_ts = int(since.timestamp())
        numeric_filters = f"created_at_i>{since_ts}"
        if min_points > 0:
            numeric_filters = f"{numeric_filters},points>={min_points}"

        merged_by_id: dict[str, RawNewsItem] = {}

        for query in queries:
            params: dict[str, str | int] = {
                "query": query,
                "tags": tags,
                "numericFilters": numeric_filters,
                "hitsPerPage": hits_per_page,
                "restrictSearchableAttributes": "title,url",
                "typoTolerance": "false",
            }
            response = await request_with_retry(
                client,
                source.url,
                params=params,
                max_retries=self._max_retries,
                base_backoff_seconds=self._backoff_seconds,
            )
            if response.status_code >= 400:
                raise CollectorError(
                    f"Community source {source.id!r} returned HTTP {response.status_code} "
                    f"for query {query!r}"
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise CollectorError(
                    f"Malformed JSON from community source {source.id!r}: {exc}"
                ) from exc

            hits = payload.get("hits", []) if isinstance(payload, dict) else []
            if not isinstance(hits, list):
                continue

            for hit in hits:
                if not isinstance(hit, dict):
                    continue
                item = self._hit_to_raw_item(hit, source, profile_id, since, now, min_points)
                if item is None:
                    continue
                existing = merged_by_id.get(item.id)
                if existing is None:
                    merged_by_id[item.id] = item
                else:
                    merged_by_id[item.id] = existing.model_copy(
                        update={
                            "engagement": EngagementMetrics(
                                points=max(existing.engagement.points, item.engagement.points),
                                comments=max(
                                    existing.engagement.comments, item.engagement.comments
                                ),
                            )
                        }
                    )

        return list(merged_by_id.values())

    @staticmethod
    def _hit_to_raw_item(
        hit: dict[str, object],
        source: SourceConfig,
        profile_id: str,
        since: datetime,
        now: datetime,
        min_points: int,
    ) -> RawNewsItem | None:
        title = str(hit.get("title") or "").strip()
        object_id = str(hit.get("objectID") or "").strip()
        if not title or not object_id:
            return None

        points_raw = hit.get("points")
        comments_raw = hit.get("num_comments")
        points = int(points_raw) if isinstance(points_raw, int | float) and points_raw > 0 else 0
        comments = (
            int(comments_raw) if isinstance(comments_raw, int | float) and comments_raw > 0 else 0
        )
        if min_points > 0 and points < min_points:
            return None

        published_at = _parse_hn_timestamp(hit, now)
        if published_at < since:
            return None

        hn_permalink = f"https://news.ycombinator.com/item?id={object_id}"
        external_url = str(hit.get("url") or "").strip()
        target_url = external_url or hn_permalink

        story_text = strip_html_to_text(str(hit.get("story_text") or ""))
        if not story_text and external_url:
            story_text = (
                f"HackerNews discussion ({points} points, {comments} comments): {hn_permalink}"
            )

        return RawNewsItem(
            profile_id=profile_id,
            source_id=source.id,
            source_name=source.name,
            source_channel=source.channel,
            is_official_vendor=source.is_official_vendor,
            authority_weight=source.authority_weight,
            canonical_url=target_url,
            raw_url=target_url,
            title=title,
            content_excerpt=story_text,
            published_at=published_at,
            fetched_at=now,
            engagement=EngagementMetrics(points=points, comments=comments),
        )
