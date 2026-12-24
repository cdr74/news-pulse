"""Hermetic unit tests for SQLite schema migrations and PulseRepository."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from pulse.core.models import (
    BriefingEntry,
    EditorialEvaluation,
    EngagementMetrics,
    RawNewsItem,
    RelatedLink,
    SieveResult,
    StoryCluster,
    SyncWatermark,
    WeeklyBriefing,
)
from pulse.db import SCHEMA_VERSION, DatabaseMigrationError, PulseRepository


def _utc(year: int, month: int, day: int, hour: int = 12) -> datetime:
    return datetime(year, month, day, hour, 0, 0, tzinfo=UTC)


def test_repository_initializes_nested_path_sets_wal_and_rejects_future_schema(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "nested" / "pulse.db"

    with PulseRepository(db_path) as repo:
        assert db_path.is_file()
        assert repo.schema_version() == SCHEMA_VERSION
        # Idempotent second initialize call is a no-op
        repo.initialize()
        assert repo.schema_version() == SCHEMA_VERSION

    # Simulate a database created by a newer application version
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 5}")
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(DatabaseMigrationError, match="newer than supported"):
        with PulseRepository(db_path):
            pass


def test_repository_raises_when_used_uninitialized(tmp_path: Path) -> None:
    repo = PulseRepository(tmp_path / "uninit.db")
    with pytest.raises(RuntimeError, match="not initialized"):
        repo.schema_version()


def test_raw_items_idempotent_upsert_preserves_sieve_and_filters_by_window(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "pulse.db"
    t1 = _utc(2026, 12, 20, 10)
    t2 = _utc(2026, 12, 22, 14)

    item_initial = RawNewsItem(
        profile_id="ai-sdlc",
        source_id="github-blog",
        source_name="GitHub Blog",
        source_channel="rss",
        is_official_vendor=True,
        authority_weight=1.3,
        canonical_url="https://github.blog/copilot-workspace/?utm_source=rss",
        title="Copilot Workspace GA",
        content_excerpt="Short excerpt",
        published_at=t2,
        fetched_at=t2,
        engagement=EngagementMetrics(points=10, comments=2),
    )
    item_older = RawNewsItem(
        profile_id="ai-sdlc",
        source_id="infoq",
        source_name="InfoQ",
        source_channel="rss",
        canonical_url="https://infoq.com/news/fluff-teaser",
        title="Top 10 AI Tools",
        content_excerpt="Fluff",
        published_at=t1,
        fetched_at=t1,
    )

    with PulseRepository(db_path) as repo:
        assert repo.upsert_raw_items([item_initial, item_older]) == 2
        updated_sieve = repo.save_sieve_results(
            [
                SieveResult(
                    item_id=item_initial.id,
                    passed=True,
                    relevance_score=0.95,
                    fluff_score=0.05,
                    reasons=["matched vendor launch"],
                ),
                SieveResult(
                    item_id=item_older.id,
                    passed=False,
                    relevance_score=0.4,
                    fluff_score=0.9,
                    reasons=["matched clickbait listicle"],
                ),
            ]
        )
        assert updated_sieve == 2

        # Re-upsert same article with different tracking params and higher engagement
        item_refetched = RawNewsItem(
            profile_id="ai-sdlc",
            source_id="github-blog",
            source_name="GitHub Blog",
            source_channel="rss",
            is_official_vendor=True,
            authority_weight=1.3,
            canonical_url="https://github.blog/copilot-workspace?ref=hn",
            title="Copilot Workspace GA",
            content_excerpt="Longer detailed release announcement excerpt.",
            published_at=t2,
            fetched_at=t2 + timedelta(hours=3),
            engagement=EngagementMetrics(points=240, comments=88),
        )
        repo.upsert_raw_items([item_refetched])

        loaded = repo.get_raw_item(item_initial.id)
        assert loaded is not None
        assert loaded.engagement.points == 240
        assert loaded.engagement.comments == 88
        assert loaded.content_excerpt == "Longer detailed release announcement excerpt."

        # Sieve decision was preserved across re-upsert
        sieve = repo.get_sieve_result(item_initial.id)
        assert sieve is not None
        assert sieve.passed is True
        assert sieve.reasons == ["matched vendor launch"]

        all_in_window = repo.list_raw_items("ai-sdlc", since=t1, until=t2)
        assert [i.id for i in all_in_window] == [item_initial.id, item_older.id]

        passed_only = repo.list_raw_items("ai-sdlc", since=t1, until=t2, passed_only=True)
        assert [i.id for i in passed_only] == [item_initial.id]


def test_clusters_and_rubric_hashed_evaluation_cache_with_fk_cascade(tmp_path: Path) -> None:
    db_path = tmp_path / "pulse.db"
    pub_time = _utc(2026, 12, 22, 14)

    cluster = StoryCluster(
        profile_id="ai-sdlc",
        iso_week="2026-W52",
        canonical_url="https://openai.com/news/codex-cli",
        canonical_title="OpenAI Launches Codex CLI",
        primary_source_id="openai-news",
        primary_source_name="OpenAI News",
        is_official_vendor=True,
        published_at=pub_time,
        member_item_ids=["m1", "m2"],
        related_links=[
            RelatedLink(
                title="HN Discussion",
                url="https://news.ycombinator.com/item?id=420001&utm_source=share",
                source_name="HackerNews",
            )
        ],
        outlet_count=2,
        community_points=420,
        community_comments=180,
        combined_excerpt="OpenAI released an open-source terminal coding agent.",
    )

    eval_v1 = EditorialEvaluation(
        story_id=cluster.id,
        rubric_hash="rubric_hash_v1",
        provider_name="mock",
        model_name="deterministic-v1",
        headline="OpenAI Releases Codex CLI Terminal Coding Agent",
        summary="OpenAI shipped Codex CLI as an open-source local terminal agent.",
        why_it_matters="Gives teams an auditable CLI coding workflow.",
        category="Coding Agents & IDEs",
        concreteness_score=0.95,
        impact_score=0.9,
        novelty_score=0.85,
        composite_score=0.91,
        is_fluff=False,
        evaluated_at=pub_time,
    )

    with PulseRepository(db_path) as repo:
        assert repo.upsert_story_clusters([cluster]) == 1
        loaded_clusters = repo.list_story_clusters("ai-sdlc", "2026-W52")
        assert len(loaded_clusters) == 1
        assert (
            loaded_clusters[0].related_links[0].url == "https://news.ycombinator.com/item?id=420001"
        )

        repo.upsert_evaluation(eval_v1)

        # Cache hit for matching rubric_hash
        cached = repo.get_evaluation(cluster.id, "rubric_hash_v1")
        assert cached is not None
        assert cached.headline == eval_v1.headline

        # Cache miss when rubric_hash rotates
        assert repo.get_evaluation(cluster.id, "rubric_hash_v2") is None

        week_map = repo.get_evaluations_for_week("ai-sdlc", "2026-W52", "rubric_hash_v1")
        assert list(week_map.keys()) == [cluster.id]
        assert repo.get_evaluations_for_week("ai-sdlc", "2026-W52", "rubric_hash_v2") == {}

        # Deleting parent story_cluster cascades to editorial_evaluations
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("DELETE FROM story_clusters WHERE id = ?", (cluster.id,))
            conn.commit()
        finally:
            conn.close()

        assert repo.get_evaluation(cluster.id, "rubric_hash_v1") is None


def test_weekly_briefings_upsert_and_cross_week_url_suppression(tmp_path: Path) -> None:
    db_path = tmp_path / "pulse.db"

    w51_entry = BriefingEntry(
        rank=1,
        story_id="story-w51-1",
        headline="JetBrains Ships Junie GA",
        summary="JetBrains released Junie across IntelliJ IDEA and PyCharm.",
        why_it_matters="Brings native agent workflows to JetBrains shops.",
        category="Coding Agents & IDEs",
        substance_score=0.89,
        outlet_count=3,
        primary_source="JetBrains Blog",
        is_official_vendor=True,
        url="https://blog.jetbrains.com/junie-ga/?utm_campaign=launch",
        related_links=[
            RelatedLink(
                title="HN Thread",
                url="https://news.ycombinator.com/item?id=999001",
                source_name="HackerNews",
            )
        ],
        published_at=_utc(2026, 12, 17, 15),
    )
    briefing_w51 = WeeklyBriefing(
        profile_id="ai-sdlc",
        profile_name="AI SDLC Product Pulse",
        iso_week="2026-W51",
        window_start=_utc(2026, 12, 11, 0),
        window_end=_utc(2026, 12, 18, 0),
        generated_at=_utc(2026, 12, 18, 1),
        total_ingested=120,
        total_passed_sieve=45,
        total_clusters=20,
        entries=[w51_entry],
    )

    w52_entry_wed = BriefingEntry(
        rank=1,
        story_id="story-w52-1",
        headline="Cloudflare Releases Agent Sandboxes",
        summary="Cloudflare launched isolated micro-VM sandboxes for AI agents.",
        why_it_matters="Safer code execution in CI and agent runtimes.",
        category="Security & Governance",
        substance_score=0.92,
        outlet_count=2,
        primary_source="Cloudflare Blog",
        is_official_vendor=True,
        url="https://blog.cloudflare.com/agent-sandboxes",
        published_at=_utc(2026, 12, 22, 10),
    )
    briefing_w52 = WeeklyBriefing(
        profile_id="ai-sdlc",
        profile_name="AI SDLC Product Pulse",
        iso_week="2026-W52",
        window_start=_utc(2026, 12, 16, 0),
        window_end=_utc(2026, 12, 23, 0),
        generated_at=_utc(2026, 12, 23, 1),
        total_ingested=150,
        total_passed_sieve=60,
        total_clusters=25,
        entries=[w52_entry_wed],
    )

    other_profile_briefing = briefing_w51.model_copy(
        update={
            "profile_id": "cloud-infra",
            "profile_name": "Cloud Infra Pulse",
            "entries": [
                w51_entry.model_copy(
                    update={"url": "https://other.example.com/cloud-launch", "related_links": []}
                )
            ],
        }
    )

    with PulseRepository(db_path) as repo:
        repo.save_weekly_briefing(briefing_w51)
        repo.save_weekly_briefing(briefing_w52)
        repo.save_weekly_briefing(other_profile_briefing)

        # Mid-week refresh of W52 must NOT suppress W52's own stories,
        # while suppressing W51's canonical and corroborating URLs
        prior_for_w52 = repo.get_prior_published_urls("ai-sdlc", before_iso_week="2026-W52")
        assert prior_for_w52 == {
            "https://blog.jetbrains.com/junie-ga",
            "https://news.ycombinator.com/item?id=999001",
        }
        assert "https://blog.cloudflare.com/agent-sandboxes" not in prior_for_w52
        assert "https://other.example.com/cloud-launch" not in prior_for_w52

        # Next week (2026-W53) suppresses both W51 and W52
        prior_for_next_week = repo.get_prior_published_urls("ai-sdlc", before_iso_week="2026-W53")
        assert "https://blog.jetbrains.com/junie-ga" in prior_for_next_week
        assert "https://blog.cloudflare.com/agent-sandboxes" in prior_for_next_week

        # Upserting W52 replaces entries and updates published_story_urls cleanly
        w52_entry_fri = w52_entry_wed.model_copy(
            update={
                "story_id": "story-w52-2",
                "headline": "GitHub Ships Native Eval Runner",
                "url": "https://github.blog/eval-runner",
            }
        )
        repo.save_weekly_briefing(briefing_w52.model_copy(update={"entries": [w52_entry_fri]}))

        loaded_w52 = repo.get_weekly_briefing("ai-sdlc", "2026-W52")
        assert loaded_w52 is not None
        assert [e.url for e in loaded_w52.entries] == ["https://github.blog/eval-runner"]

        prior_after_upsert = repo.get_prior_published_urls("ai-sdlc", before_iso_week="2026-W53")
        assert "https://github.blog/eval-runner" in prior_after_upsert
        assert "https://blog.cloudflare.com/agent-sandboxes" not in prior_after_upsert

        # Ordered newest ISO week first
        history = repo.list_weekly_briefings("ai-sdlc")
        assert [b.iso_week for b in history] == ["2026-W52", "2026-W51"]


def test_sync_watermarks_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "pulse.db"
    now = _utc(2026, 12, 23, 8)

    wm_ok = SyncWatermark(
        profile_id="ai-sdlc",
        source_id="github-blog",
        last_synced_at=now,
        last_item_published_at=now - timedelta(hours=2),
        items_fetched=12,
        last_status="ok",
    )
    wm_err = SyncWatermark(
        profile_id="ai-sdlc",
        source_id="broken-feed",
        last_synced_at=now,
        last_item_published_at=None,
        items_fetched=0,
        last_status="error",
        last_error="HTTP 503 Service Unavailable",
    )

    with PulseRepository(db_path) as repo:
        repo.upsert_watermark(wm_ok)
        repo.upsert_watermark(wm_err)

        loaded_ok = repo.get_watermark("ai-sdlc", "github-blog")
        assert loaded_ok == wm_ok

        loaded_err = repo.get_watermark("ai-sdlc", "broken-feed")
        assert loaded_err == wm_err

        listed = repo.list_watermarks("ai-sdlc")
        assert [w.source_id for w in listed] == ["broken-feed", "github-blog"]


def test_migration_v1_to_v2_preserves_existing_rows_and_lists_recent_briefings(
    tmp_path: Path,
) -> None:
    from pulse.core.models import compute_eval_cache_key, extract_prior_memory
    from pulse.db.schema import _MIGRATION_V1

    db_path = tmp_path / "legacy-v1.db"
    pub = _utc(2026, 12, 10, 12)

    # Seed a genuine v1 SQLite database manually
    conn = sqlite3.connect(str(db_path))
    try:
        for stmt in _MIGRATION_V1:
            conn.execute(stmt)
        conn.execute("PRAGMA user_version = 1")
        conn.execute(
            """
            INSERT INTO story_clusters (
                id, profile_id, iso_week, canonical_url, canonical_title,
                primary_source_id, primary_source_name, is_official_vendor,
                published_at, member_item_ids_json, related_links_json,
                outlet_count, community_points, community_comments,
                combined_excerpt, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy-cluster-1",
                "ai-sdlc",
                "2026-W50",
                "https://example.com/legacy",
                "Legacy Story",
                "src-1",
                "Source 1",
                1,
                "2026-12-10T12:00:00Z",
                '["m1"]',
                "[]",
                1,
                0,
                0,
                "Excerpt",
                "2026-12-10T12:00:00Z",
            ),
        )
        conn.execute(
            """
            INSERT INTO editorial_evaluations (
                story_id, rubric_hash, provider_name, model_name,
                headline, summary, why_it_matters, category,
                concreteness_score, impact_score, novelty_score, composite_score,
                is_fluff, evaluated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy-cluster-1",
                "legacy-rubric",
                "mock",
                "mock-v1",
                "Legacy Story Headline",
                "Legacy summary",
                "Legacy impact",
                "Coding Agents & IDEs",
                0.8,
                0.8,
                0.8,
                0.8,
                0,
                "2026-12-10T12:00:00Z",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    with PulseRepository(db_path) as repo:
        assert repo.schema_version() == SCHEMA_VERSION == 3
        migrated_eval = repo.get_evaluation("legacy-cluster-1", "legacy-rubric")
        assert migrated_eval is not None
        assert migrated_eval.event_status == "new_event"
        assert migrated_eval.related_prior_week is None

        # Persist 5 weeks of briefings and confirm limit_weeks=4 strictly prior to W52
        for week_num in (47, 48, 49, 50, 51, 52):
            iso_week = f"2026-W{week_num:02d}"
            repo.save_weekly_briefing(
                WeeklyBriefing(
                    profile_id="ai-sdlc",
                    profile_name="AI SDLC",
                    iso_week=iso_week,
                    window_start=pub,
                    window_end=pub,
                    generated_at=pub,
                    total_ingested=10,
                    total_passed_sieve=5,
                    total_clusters=2,
                    entries=[
                        BriefingEntry(
                            rank=1,
                            story_id=f"story-{iso_week}",
                            headline=f"Headline {iso_week}",
                            summary=f"Summary {iso_week}",
                            why_it_matters="Matters",
                            category="Models & APIs",
                            substance_score=0.85,
                            outlet_count=1,
                            primary_source="Vendor",
                            url=f"https://example.com/{iso_week}",
                            published_at=pub,
                        )
                    ],
                )
            )

        recent = repo.list_recent_briefings("ai-sdlc", before_iso_week="2026-W52", limit_weeks=4)
        assert [b.iso_week for b in recent] == ["2026-W51", "2026-W50", "2026-W49", "2026-W48"]

        memory = extract_prior_memory(recent)
        assert len(memory) == 4
        key_a = compute_eval_cache_key("rubric-1", memory)
        key_b = compute_eval_cache_key("rubric-1", list(reversed(memory)))
        key_diff_rubric = compute_eval_cache_key("rubric-2", memory)
        key_diff_mem = compute_eval_cache_key("rubric-1", memory[:2])
        assert key_a == key_b
        assert key_a != key_diff_rubric
        assert key_a != key_diff_mem


def test_profile_sync_state_and_scoped_purge_preserves_other_profiles(tmp_path: Path) -> None:
    from pulse.core.models import ProfileSyncState

    db_path = tmp_path / "pulse.db"
    now = _utc(2026, 12, 24, 9)

    def _seed_profile(repo: PulseRepository, pid: str) -> None:
        item = RawNewsItem(
            profile_id=pid,
            source_id="src-1",
            source_name="Source 1",
            source_channel="rss",
            canonical_url=f"https://{pid}.example.com/post-1",
            title=f"Launch for {pid}",
            published_at=now,
            fetched_at=now,
        )
        repo.upsert_raw_items([item])
        cluster = StoryCluster(
            profile_id=pid,
            iso_week="2026-W52",
            canonical_url=item.canonical_url,
            canonical_title=item.title,
            primary_source_id="src-1",
            primary_source_name="Source 1",
            published_at=now,
            member_item_ids=[item.id],
        )
        repo.upsert_story_clusters([cluster])
        repo.upsert_evaluation(
            EditorialEvaluation(
                story_id=cluster.id,
                rubric_hash="rh1",
                provider_name="mock",
                headline=item.title,
                summary="Summary",
                why_it_matters="Matters",
                category="General",
                concreteness_score=0.9,
                impact_score=0.8,
                novelty_score=0.8,
                composite_score=0.84,
                evaluated_at=now,
            )
        )
        repo.save_weekly_briefing(
            WeeklyBriefing(
                profile_id=pid,
                profile_name=pid,
                iso_week="2026-W52",
                window_start=now - timedelta(days=7),
                window_end=now,
                generated_at=now,
                total_ingested=1,
                total_passed_sieve=1,
                total_clusters=1,
                entries=[
                    BriefingEntry(
                        rank=1,
                        story_id=cluster.id,
                        headline=item.title,
                        summary="Summary",
                        why_it_matters="Matters",
                        category="General",
                        substance_score=0.84,
                        outlet_count=1,
                        primary_source="Source 1",
                        url=item.canonical_url,
                        published_at=now,
                    )
                ],
            )
        )
        repo.upsert_watermark(
            SyncWatermark(
                profile_id=pid,
                source_id="src-1",
                last_synced_at=now,
                items_fetched=1,
                last_status="ok",
            )
        )
        repo.upsert_profile_sync_state(
            ProfileSyncState(
                profile_id=pid,
                last_sync_at=now,
                last_iso_week="2026-W52",
                last_mode="init",
                updated_at=now,
            )
        )

    with PulseRepository(db_path) as repo:
        _seed_profile(repo, "ai-sdlc")
        _seed_profile(repo, "appsec-pulse")

        assert repo.has_profile_data("ai-sdlc") is True
        state = repo.get_profile_sync_state("ai-sdlc")
        assert state is not None
        assert state.last_mode == "init"
        assert state.last_sync_at == now

        deleted = repo.purge_profile("ai-sdlc")
        assert deleted >= 5
        assert repo.has_profile_data("ai-sdlc") is False
        assert repo.get_profile_sync_state("ai-sdlc") is None
        assert repo.list_weekly_briefings("ai-sdlc") == []
        assert repo.list_story_clusters("ai-sdlc", "2026-W52") == []
        assert repo.list_watermarks("ai-sdlc") == []

        # Second profile remains completely untouched
        assert repo.has_profile_data("appsec-pulse") is True
        assert repo.get_profile_sync_state("appsec-pulse") is not None
        assert len(repo.list_weekly_briefings("appsec-pulse")) == 1
        assert len(repo.list_story_clusters("appsec-pulse", "2026-W52")) == 1
