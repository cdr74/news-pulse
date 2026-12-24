"""Embedded SQLite repository implementing News Pulse persistence contracts."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import cast

from pulse.core.models import (
    BriefingEntry,
    EditorialEvaluation,
    EngagementMetrics,
    EventStatus,
    LLMProviderName,
    ProfileSyncState,
    RawNewsItem,
    RelatedLink,
    SieveResult,
    SourceChannel,
    StoryCluster,
    SyncMode,
    SyncStatus,
    SyncWatermark,
    WeeklyBriefing,
    format_utc_iso,
    parse_utc_iso,
    validate_iso_week,
)
from pulse.db.schema import apply_migrations, get_schema_version


class PulseRepository:
    """Typed synchronous SQLite repository using standard library ``sqlite3``."""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path_str = str(db_path)
        self._is_memory = self._db_path_str == ":memory:"
        self._db_path = None if self._is_memory else Path(db_path)
        self._conn: sqlite3.Connection | None = None

    def initialize(self) -> None:
        """Open SQLite connection, apply safety PRAGMAs, and run pending migrations."""
        if self._conn is not None:
            return
        if self._db_path is not None:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)

        conn = sqlite3.connect(self._db_path_str, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            if not self._is_memory:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
            apply_migrations(conn)
        except Exception:
            conn.close()
            raise
        self._conn = conn

    def close(self) -> None:
        """Close the active SQLite connection if open."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> PulseRepository:
        self.initialize()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("PulseRepository is not initialized; call initialize() first")
        return self._conn

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._require_conn()
        conn.execute("BEGIN")
        try:
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def schema_version(self) -> int:
        """Return the active SQLite schema ``PRAGMA user_version``."""
        return get_schema_version(self._require_conn())

    # ------------------------------------------------------------------
    # Raw News Items & Stage 1 Sieve Results
    # ------------------------------------------------------------------

    def upsert_raw_items(self, items: Sequence[RawNewsItem]) -> int:
        """Idempotently insert or refresh raw items without clobbering sieve columns."""
        if not items:
            return 0
        sql = """
            INSERT INTO raw_items (
                id, profile_id, source_id, source_name, source_channel,
                is_official_vendor, authority_weight, canonical_url, raw_url,
                title, content_excerpt, published_at, fetched_at,
                engagement_points, engagement_comments
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile_id, canonical_url) DO UPDATE SET
                source_id = excluded.source_id,
                source_name = excluded.source_name,
                source_channel = excluded.source_channel,
                is_official_vendor = excluded.is_official_vendor,
                authority_weight = excluded.authority_weight,
                raw_url = excluded.raw_url,
                title = excluded.title,
                content_excerpt = CASE
                    WHEN length(excluded.content_excerpt) >= length(raw_items.content_excerpt)
                    THEN excluded.content_excerpt
                    ELSE raw_items.content_excerpt
                END,
                fetched_at = excluded.fetched_at,
                engagement_points = MAX(raw_items.engagement_points, excluded.engagement_points),
                engagement_comments = MAX(raw_items.engagement_comments, excluded.engagement_comments)
        """
        rows = [
            (
                item.id,
                item.profile_id,
                item.source_id,
                item.source_name,
                item.source_channel,
                int(item.is_official_vendor),
                item.authority_weight,
                item.canonical_url,
                item.raw_url,
                item.title,
                item.content_excerpt,
                format_utc_iso(item.published_at),
                format_utc_iso(item.fetched_at),
                item.engagement.points,
                item.engagement.comments,
            )
            for item in items
        ]
        with self._transaction() as conn:
            conn.executemany(sql, rows)
        return len(rows)

    def save_sieve_results(self, results: Sequence[SieveResult]) -> int:
        """Persist Stage 1 sieve decisions onto matching ``raw_items`` rows."""
        if not results:
            return 0
        sql = """
            UPDATE raw_items
            SET
                sieve_passed = ?,
                sieve_relevance_score = ?,
                sieve_fluff_score = ?,
                sieve_reasons_json = ?
            WHERE id = ?
        """
        updated = 0
        with self._transaction() as conn:
            for result in results:
                cursor = conn.execute(
                    sql,
                    (
                        int(result.passed),
                        result.relevance_score,
                        result.fluff_score,
                        json.dumps(result.reasons),
                        result.item_id,
                    ),
                )
                updated += cursor.rowcount
        return updated

    def get_raw_item(self, item_id: str) -> RawNewsItem | None:
        """Fetch a single raw news item by its deterministic ID."""
        row = (
            self._require_conn()
            .execute("SELECT * FROM raw_items WHERE id = ?", (item_id,))
            .fetchone()
        )
        return self._row_to_raw_item(row) if row is not None else None

    def get_sieve_result(self, item_id: str) -> SieveResult | None:
        """Fetch the persisted Stage 1 sieve result for a raw item, if evaluated."""
        row = (
            self._require_conn()
            .execute(
                """
            SELECT id, sieve_passed, sieve_relevance_score, sieve_fluff_score, sieve_reasons_json
            FROM raw_items
            WHERE id = ? AND sieve_passed IS NOT NULL
            """,
                (item_id,),
            )
            .fetchone()
        )
        if row is None:
            return None
        reasons_raw = json.loads(str(row["sieve_reasons_json"] or "[]"))
        return SieveResult(
            item_id=str(row["id"]),
            passed=bool(row["sieve_passed"]),
            relevance_score=float(row["sieve_relevance_score"]),
            fluff_score=float(row["sieve_fluff_score"]),
            reasons=[str(reason) for reason in reasons_raw],
        )

    def list_raw_items(
        self,
        profile_id: str,
        since: datetime,
        until: datetime | None = None,
        *,
        passed_only: bool = False,
    ) -> list[RawNewsItem]:
        """List raw items for a profile published within ``[since, until]``."""
        clauses = ["profile_id = ?", "published_at >= ?"]
        params: list[object] = [profile_id, format_utc_iso(since)]
        if until is not None:
            clauses.append("published_at <= ?")
            params.append(format_utc_iso(until))
        if passed_only:
            clauses.append("sieve_passed = 1")

        query = (
            f"SELECT * FROM raw_items WHERE {' AND '.join(clauses)} "
            "ORDER BY published_at DESC, id ASC"
        )
        rows = self._require_conn().execute(query, params).fetchall()
        return [self._row_to_raw_item(row) for row in rows]

    @staticmethod
    def _row_to_raw_item(row: sqlite3.Row) -> RawNewsItem:
        return RawNewsItem(
            id=str(row["id"]),
            profile_id=str(row["profile_id"]),
            source_id=str(row["source_id"]),
            source_name=str(row["source_name"]),
            source_channel=cast(SourceChannel, str(row["source_channel"])),
            is_official_vendor=bool(row["is_official_vendor"]),
            authority_weight=float(row["authority_weight"]),
            canonical_url=str(row["canonical_url"]),
            raw_url=str(row["raw_url"]),
            title=str(row["title"]),
            content_excerpt=str(row["content_excerpt"]),
            published_at=parse_utc_iso(str(row["published_at"])),
            fetched_at=parse_utc_iso(str(row["fetched_at"])),
            engagement=EngagementMetrics(
                points=int(row["engagement_points"]),
                comments=int(row["engagement_comments"]),
            ),
        )

    # ------------------------------------------------------------------
    # Stage 2 Story Clusters
    # ------------------------------------------------------------------

    def upsert_story_clusters(
        self,
        clusters: Sequence[StoryCluster],
        *,
        updated_at: datetime | None = None,
    ) -> int:
        """Idempotently persist deduplicated StoryClusters for an ISO week."""
        if not clusters:
            return 0
        timestamp = format_utc_iso(updated_at or datetime.now(tz=UTC))
        sql = """
            INSERT INTO story_clusters (
                id, profile_id, iso_week, canonical_url, canonical_title,
                primary_source_id, primary_source_name, is_official_vendor,
                published_at, member_item_ids_json, related_links_json,
                outlet_count, community_points, community_comments,
                combined_excerpt, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                canonical_title = excluded.canonical_title,
                primary_source_id = excluded.primary_source_id,
                primary_source_name = excluded.primary_source_name,
                is_official_vendor = excluded.is_official_vendor,
                published_at = excluded.published_at,
                member_item_ids_json = excluded.member_item_ids_json,
                related_links_json = excluded.related_links_json,
                outlet_count = excluded.outlet_count,
                community_points = excluded.community_points,
                community_comments = excluded.community_comments,
                combined_excerpt = excluded.combined_excerpt,
                updated_at = excluded.updated_at
        """
        rows = [
            (
                cluster.id,
                cluster.profile_id,
                cluster.iso_week,
                cluster.canonical_url,
                cluster.canonical_title,
                cluster.primary_source_id,
                cluster.primary_source_name,
                int(cluster.is_official_vendor),
                format_utc_iso(cluster.published_at),
                json.dumps(cluster.member_item_ids),
                json.dumps([link.model_dump(mode="json") for link in cluster.related_links]),
                cluster.outlet_count,
                cluster.community_points,
                cluster.community_comments,
                cluster.combined_excerpt,
                timestamp,
            )
            for cluster in clusters
        ]
        with self._transaction() as conn:
            conn.executemany(sql, rows)
        return len(rows)

    def list_story_clusters(self, profile_id: str, iso_week: str) -> list[StoryCluster]:
        """List all persisted StoryClusters for a given profile and ISO week."""
        validated_week = validate_iso_week(iso_week)
        rows = (
            self._require_conn()
            .execute(
                """
            SELECT * FROM story_clusters
            WHERE profile_id = ? AND iso_week = ?
            ORDER BY published_at DESC, id ASC
            """,
                (profile_id, validated_week),
            )
            .fetchall()
        )
        return [self._row_to_story_cluster(row) for row in rows]

    @staticmethod
    def _row_to_story_cluster(row: sqlite3.Row) -> StoryCluster:
        member_ids = [str(item_id) for item_id in json.loads(str(row["member_item_ids_json"]))]
        related_links = [
            RelatedLink.model_validate(link) for link in json.loads(str(row["related_links_json"]))
        ]
        return StoryCluster(
            id=str(row["id"]),
            profile_id=str(row["profile_id"]),
            iso_week=str(row["iso_week"]),
            canonical_url=str(row["canonical_url"]),
            canonical_title=str(row["canonical_title"]),
            primary_source_id=str(row["primary_source_id"]),
            primary_source_name=str(row["primary_source_name"]),
            is_official_vendor=bool(row["is_official_vendor"]),
            published_at=parse_utc_iso(str(row["published_at"])),
            member_item_ids=member_ids,
            related_links=related_links,
            outlet_count=int(row["outlet_count"]),
            community_points=int(row["community_points"]),
            community_comments=int(row["community_comments"]),
            combined_excerpt=str(row["combined_excerpt"]),
        )

    # ------------------------------------------------------------------
    # Stage 3 Rubric-Hashed Editorial Evaluations
    # ------------------------------------------------------------------

    def upsert_evaluation(self, evaluation: EditorialEvaluation) -> None:
        """Persist or refresh an LLM editorial evaluation keyed by ``(story_id, rubric_hash)``."""
        sql = """
            INSERT INTO editorial_evaluations (
                story_id, rubric_hash, provider_name, model_name,
                headline, summary, why_it_matters, category,
                event_status, related_prior_week,
                concreteness_score, impact_score, novelty_score, composite_score,
                is_fluff, evaluated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(story_id, rubric_hash) DO UPDATE SET
                provider_name = excluded.provider_name,
                model_name = excluded.model_name,
                headline = excluded.headline,
                summary = excluded.summary,
                why_it_matters = excluded.why_it_matters,
                category = excluded.category,
                event_status = excluded.event_status,
                related_prior_week = excluded.related_prior_week,
                concreteness_score = excluded.concreteness_score,
                impact_score = excluded.impact_score,
                novelty_score = excluded.novelty_score,
                composite_score = excluded.composite_score,
                is_fluff = excluded.is_fluff,
                evaluated_at = excluded.evaluated_at
        """
        with self._transaction() as conn:
            conn.execute(
                sql,
                (
                    evaluation.story_id,
                    evaluation.rubric_hash,
                    evaluation.provider_name,
                    evaluation.model_name,
                    evaluation.headline,
                    evaluation.summary,
                    evaluation.why_it_matters,
                    evaluation.category,
                    evaluation.event_status,
                    evaluation.related_prior_week,
                    evaluation.concreteness_score,
                    evaluation.impact_score,
                    evaluation.novelty_score,
                    evaluation.composite_score,
                    int(evaluation.is_fluff),
                    format_utc_iso(evaluation.evaluated_at),
                ),
            )

    def get_evaluation(self, story_id: str, rubric_hash: str) -> EditorialEvaluation | None:
        """Return a cached evaluation for ``(story_id, rubric_hash)``, or ``None``."""
        row = (
            self._require_conn()
            .execute(
                "SELECT * FROM editorial_evaluations WHERE story_id = ? AND rubric_hash = ?",
                (story_id, rubric_hash),
            )
            .fetchone()
        )
        return self._row_to_evaluation(row) if row is not None else None

    def get_evaluations_for_week(
        self, profile_id: str, iso_week: str, rubric_hash: str
    ) -> dict[str, EditorialEvaluation]:
        """Load all cached evaluations for a profile/week matching ``rubric_hash``."""
        validated_week = validate_iso_week(iso_week)
        rows = (
            self._require_conn()
            .execute(
                """
            SELECT e.*
            FROM editorial_evaluations e
            INNER JOIN story_clusters c ON c.id = e.story_id
            WHERE c.profile_id = ? AND c.iso_week = ? AND e.rubric_hash = ?
            """,
                (profile_id, validated_week, rubric_hash),
            )
            .fetchall()
        )
        return {str(row["story_id"]): self._row_to_evaluation(row) for row in rows}

    @staticmethod
    def _row_to_evaluation(row: sqlite3.Row) -> EditorialEvaluation:
        related_week = row["related_prior_week"]
        return EditorialEvaluation(
            story_id=str(row["story_id"]),
            rubric_hash=str(row["rubric_hash"]),
            provider_name=cast(LLMProviderName, str(row["provider_name"])),
            model_name=str(row["model_name"]),
            headline=str(row["headline"]),
            summary=str(row["summary"]),
            why_it_matters=str(row["why_it_matters"]),
            category=str(row["category"]),
            event_status=cast(EventStatus, str(row["event_status"])),
            related_prior_week=str(related_week) if related_week is not None else None,
            concreteness_score=float(row["concreteness_score"]),
            impact_score=float(row["impact_score"]),
            novelty_score=float(row["novelty_score"]),
            composite_score=float(row["composite_score"]),
            is_fluff=bool(row["is_fluff"]),
            evaluated_at=parse_utc_iso(str(row["evaluated_at"])),
        )

    # ------------------------------------------------------------------
    # Weekly Briefings & Cross-Week URL Suppression
    # ------------------------------------------------------------------

    def save_weekly_briefing(self, briefing: WeeklyBriefing) -> None:
        """Atomically upsert a WeeklyBriefing and refresh its published story URL index."""
        entries_payload = json.dumps([entry.model_dump(mode="json") for entry in briefing.entries])
        upsert_sql = """
            INSERT INTO weekly_briefings (
                profile_id, iso_week, profile_name, window_start, window_end,
                generated_at, total_ingested, total_passed_sieve, total_clusters,
                entries_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile_id, iso_week) DO UPDATE SET
                profile_name = excluded.profile_name,
                window_start = excluded.window_start,
                window_end = excluded.window_end,
                generated_at = excluded.generated_at,
                total_ingested = excluded.total_ingested,
                total_passed_sieve = excluded.total_passed_sieve,
                total_clusters = excluded.total_clusters,
                entries_json = excluded.entries_json
        """
        published_url_rows: list[tuple[str, str, str, str]] = []
        for entry in briefing.entries:
            published_url_rows.append(
                (briefing.profile_id, briefing.iso_week, entry.url, entry.story_id)
            )
            for link in entry.related_links:
                published_url_rows.append(
                    (briefing.profile_id, briefing.iso_week, link.url, entry.story_id)
                )

        with self._transaction() as conn:
            conn.execute(
                upsert_sql,
                (
                    briefing.profile_id,
                    briefing.iso_week,
                    briefing.profile_name,
                    format_utc_iso(briefing.window_start),
                    format_utc_iso(briefing.window_end),
                    format_utc_iso(briefing.generated_at),
                    briefing.total_ingested,
                    briefing.total_passed_sieve,
                    briefing.total_clusters,
                    entries_payload,
                ),
            )
            conn.execute(
                "DELETE FROM published_story_urls WHERE profile_id = ? AND iso_week = ?",
                (briefing.profile_id, briefing.iso_week),
            )
            if published_url_rows:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO published_story_urls (
                        profile_id, iso_week, canonical_url, story_id
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    published_url_rows,
                )

    def get_weekly_briefing(self, profile_id: str, iso_week: str) -> WeeklyBriefing | None:
        """Retrieve a published WeeklyBriefing by ``(profile_id, iso_week)``."""
        validated_week = validate_iso_week(iso_week)
        row = (
            self._require_conn()
            .execute(
                "SELECT * FROM weekly_briefings WHERE profile_id = ? AND iso_week = ?",
                (profile_id, validated_week),
            )
            .fetchone()
        )
        return self._row_to_weekly_briefing(row) if row is not None else None

    def list_briefing_profile_ids(self) -> list[str]:
        """Return sorted distinct profile IDs that have at least one stored weekly briefing."""
        rows = (
            self._require_conn()
            .execute("SELECT DISTINCT profile_id FROM weekly_briefings ORDER BY profile_id ASC")
            .fetchall()
        )
        return [str(row["profile_id"]) for row in rows]

    def list_weekly_briefings(self, profile_id: str) -> list[WeeklyBriefing]:
        """List all published WeeklyBriefings for a profile, newest ISO week first."""
        rows = (
            self._require_conn()
            .execute(
                """
            SELECT * FROM weekly_briefings
            WHERE profile_id = ?
            ORDER BY iso_week DESC
            """,
                (profile_id,),
            )
            .fetchall()
        )
        return [self._row_to_weekly_briefing(row) for row in rows]

    def list_recent_briefings(
        self,
        profile_id: str,
        before_iso_week: str,
        *,
        limit_weeks: int = 4,
    ) -> list[WeeklyBriefing]:
        """Return up to ``limit_weeks`` published briefings strictly prior to ``before_iso_week``."""
        validated_week = validate_iso_week(before_iso_week)
        bounded_limit = max(0, limit_weeks)
        if bounded_limit == 0:
            return []
        rows = (
            self._require_conn()
            .execute(
                """
            SELECT * FROM weekly_briefings
            WHERE profile_id = ? AND iso_week < ?
            ORDER BY iso_week DESC
            LIMIT ?
            """,
                (profile_id, validated_week, bounded_limit),
            )
            .fetchall()
        )
        return [self._row_to_weekly_briefing(row) for row in rows]

    def get_prior_published_urls(self, profile_id: str, before_iso_week: str) -> set[str]:
        """Return canonical URLs published in briefings strictly prior to ``before_iso_week``."""
        validated_week = validate_iso_week(before_iso_week)
        rows = (
            self._require_conn()
            .execute(
                """
            SELECT DISTINCT canonical_url
            FROM published_story_urls
            WHERE profile_id = ? AND iso_week < ?
            """,
                (profile_id, validated_week),
            )
            .fetchall()
        )
        return {str(row["canonical_url"]) for row in rows}

    @staticmethod
    def _row_to_weekly_briefing(row: sqlite3.Row) -> WeeklyBriefing:
        entries = [
            BriefingEntry.model_validate(entry) for entry in json.loads(str(row["entries_json"]))
        ]
        return WeeklyBriefing(
            profile_id=str(row["profile_id"]),
            profile_name=str(row["profile_name"]),
            iso_week=str(row["iso_week"]),
            window_start=parse_utc_iso(str(row["window_start"])),
            window_end=parse_utc_iso(str(row["window_end"])),
            generated_at=parse_utc_iso(str(row["generated_at"])),
            total_ingested=int(row["total_ingested"]),
            total_passed_sieve=int(row["total_passed_sieve"]),
            total_clusters=int(row["total_clusters"]),
            entries=entries,
        )

    # ------------------------------------------------------------------
    # Per-Source Sync Watermarks
    # ------------------------------------------------------------------

    def upsert_watermark(self, watermark: SyncWatermark) -> None:
        """Upsert a per-(profile, source) ingestion watermark."""
        sql = """
            INSERT INTO sync_watermarks (
                profile_id, source_id, last_synced_at, last_item_published_at,
                items_fetched, last_status, last_error
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(profile_id, source_id) DO UPDATE SET
                last_synced_at = excluded.last_synced_at,
                last_item_published_at = excluded.last_item_published_at,
                items_fetched = excluded.items_fetched,
                last_status = excluded.last_status,
                last_error = excluded.last_error
        """
        with self._transaction() as conn:
            conn.execute(
                sql,
                (
                    watermark.profile_id,
                    watermark.source_id,
                    format_utc_iso(watermark.last_synced_at),
                    (
                        format_utc_iso(watermark.last_item_published_at)
                        if watermark.last_item_published_at is not None
                        else None
                    ),
                    watermark.items_fetched,
                    watermark.last_status,
                    watermark.last_error,
                ),
            )

    def get_watermark(self, profile_id: str, source_id: str) -> SyncWatermark | None:
        """Fetch a per-source sync watermark if present."""
        row = (
            self._require_conn()
            .execute(
                "SELECT * FROM sync_watermarks WHERE profile_id = ? AND source_id = ?",
                (profile_id, source_id),
            )
            .fetchone()
        )
        return self._row_to_watermark(row) if row is not None else None

    def list_watermarks(self, profile_id: str) -> list[SyncWatermark]:
        """List all sync watermarks for a profile sorted by source ID."""
        rows = (
            self._require_conn()
            .execute(
                """
            SELECT * FROM sync_watermarks
            WHERE profile_id = ?
            ORDER BY source_id ASC
            """,
                (profile_id,),
            )
            .fetchall()
        )
        return [self._row_to_watermark(row) for row in rows]

    @staticmethod
    def _row_to_watermark(row: sqlite3.Row) -> SyncWatermark:
        last_item_raw = row["last_item_published_at"]
        return SyncWatermark(
            profile_id=str(row["profile_id"]),
            source_id=str(row["source_id"]),
            last_synced_at=parse_utc_iso(str(row["last_synced_at"])),
            last_item_published_at=(
                parse_utc_iso(str(last_item_raw)) if last_item_raw is not None else None
            ),
            items_fetched=int(row["items_fetched"]),
            last_status=cast(SyncStatus, str(row["last_status"])),
            last_error=str(row["last_error"]) if row["last_error"] is not None else None,
        )

    # ------------------------------------------------------------------
    # Profile-Level Dynamic Sync State & Profile-Scoped Purge (v3)
    # ------------------------------------------------------------------

    def upsert_profile_sync_state(self, state: ProfileSyncState) -> None:
        """Persist or advance the authoritative per-profile sync cursor."""
        sql = """
            INSERT INTO profile_sync_state (
                profile_id, last_sync_at, last_iso_week, last_mode, updated_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(profile_id) DO UPDATE SET
                last_sync_at = excluded.last_sync_at,
                last_iso_week = excluded.last_iso_week,
                last_mode = excluded.last_mode,
                updated_at = excluded.updated_at
        """
        with self._transaction() as conn:
            conn.execute(
                sql,
                (
                    state.profile_id,
                    format_utc_iso(state.last_sync_at),
                    state.last_iso_week,
                    state.last_mode,
                    format_utc_iso(state.updated_at),
                ),
            )

    def get_profile_sync_state(self, profile_id: str) -> ProfileSyncState | None:
        """Return the last recorded sync cursor for ``profile_id``, or ``None``."""
        row = (
            self._require_conn()
            .execute(
                "SELECT * FROM profile_sync_state WHERE profile_id = ?",
                (profile_id,),
            )
            .fetchone()
        )
        if row is None:
            return None
        return ProfileSyncState(
            profile_id=str(row["profile_id"]),
            last_sync_at=parse_utc_iso(str(row["last_sync_at"])),
            last_iso_week=str(row["last_iso_week"]),
            last_mode=cast(SyncMode, str(row["last_mode"])),
            updated_at=parse_utc_iso(str(row["updated_at"])),
        )

    def has_profile_data(self, profile_id: str) -> bool:
        """Return True if SQLite holds any raw items, briefings, or sync state for ``profile_id``."""
        conn = self._require_conn()
        for table in ("raw_items", "weekly_briefings", "profile_sync_state"):
            row = conn.execute(
                f"SELECT 1 FROM {table} WHERE profile_id = ? LIMIT 1",
                (profile_id,),
            ).fetchone()
            if row is not None:
                return True
        return False

    def purge_profile(self, profile_id: str) -> int:
        """Atomically delete all persisted rows for ``profile_id`` without affecting other profiles."""
        deleted = 0
        with self._transaction() as conn:
            # FK cascades clear editorial_evaluations and published_story_urls automatically
            for table in (
                "story_clusters",
                "weekly_briefings",
                "raw_items",
                "sync_watermarks",
                "profile_sync_state",
            ):
                cursor = conn.execute(f"DELETE FROM {table} WHERE profile_id = ?", (profile_id,))
                deleted += max(0, cursor.rowcount)
        return deleted
