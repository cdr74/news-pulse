"""Unit tests for pure core domain models, URL canonicalization, and boundary invariants."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from pulse.core.models import (
    EditorialRubric,
    FluffRules,
    RawNewsItem,
    RelevanceRules,
    SourceConfig,
    StoryCluster,
    TopicProfile,
    WeeklyBriefing,
    format_utc_iso,
    iso_week_from_datetime,
    parse_utc_iso,
    validate_iso_week,
)
from pulse.core.urls import canonicalize_url, compute_cluster_id, compute_item_id

FORBIDDEN_CORE_IMPORTS = (
    "pulse.db",
    "pulse.ingestion",
    "pulse.pipeline",
    "pulse.providers",
    "pulse.presentation",
)


def _make_sample_profile() -> TopicProfile:
    return TopicProfile(
        version="1.0",
        id="sample-topic",
        name="Sample Pulse",
        description="Test topic profile",
        categories=["Agents", "Models"],
        sources=[
            SourceConfig(
                id="vendor-blog",
                name="Vendor Blog",
                channel="rss",
                url="https://vendor.example.com/feed.xml",
                is_official_vendor=True,
                enabled=True,
            ),
            SourceConfig(
                id="disabled-feed",
                name="Disabled Feed",
                channel="rss",
                url="https://disabled.example.com/rss",
                enabled=False,
            ),
        ],
        relevance_rules=RelevanceRules(required_any_patterns=[r"\bagent\b"]),
        fluff_rules=FluffRules(drop_patterns=[r"\bclickbait\b"]),
        editorial_rubric=EditorialRubric(
            audience="Staff engineers",
            prioritize=["Shipped features"],
            deprioritize=["Teasers"],
        ),
    )


def test_core_package_has_zero_forbidden_layer_imports() -> None:
    core_dir = Path("src/pulse/core")
    py_files = sorted(core_dir.glob("*.py"))
    assert py_files, "Expected Python modules in src/pulse/core"

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(FORBIDDEN_CORE_IMPORTS), (
                        f"Forbidden import {alias.name} in {py_file}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(FORBIDDEN_CORE_IMPORTS), (
                    f"Forbidden import {node.module} in {py_file}"
                )


def test_canonicalize_url_normalizes_tracking_ports_paths_and_query_order() -> None:
    raw = (
        "  HTTPS://Blog.Example.COM:443/posts/ai-launch/"
        "?utm_source=hn&b=2&ref=newsletter&a=1&fbclid=xyz#comments  "
    )
    assert canonicalize_url(raw) == "https://blog.example.com/posts/ai-launch?a=1&b=2"
    assert canonicalize_url("http://example.com:80") == "http://example.com/"
    assert canonicalize_url("http://example.com:80/") == "http://example.com/"
    assert canonicalize_url("https://example.com:8443/api/") == "https://example.com:8443/api"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "ftp://example.com/file",
        "javascript:alert(1)",
        "https:///missing-host",
        "http://example.com:notaport/path",
    ],
)
def test_canonicalize_url_rejects_invalid_urls(bad_url: str) -> None:
    with pytest.raises(ValueError):
        canonicalize_url(bad_url)


def test_utc_datetime_validation_and_iso_week_helpers() -> None:
    cet = timezone(timedelta(hours=2))
    aware = datetime(2026, 12, 22, 16, 30, 0, tzinfo=cet)

    iso_str = format_utc_iso(aware)
    assert iso_str == "2026-12-22T14:30:00Z"
    assert parse_utc_iso(iso_str) == datetime(2026, 12, 22, 14, 30, 0, tzinfo=UTC)
    assert iso_week_from_datetime(aware) == "2026-W52"

    assert validate_iso_week("2026-W52") == "2026-W52"
    assert validate_iso_week("2026-W53") == "2026-W53"

    with pytest.raises(ValueError, match="Invalid calendar ISO week"):
        validate_iso_week("2025-W53")
    with pytest.raises(ValueError, match="Invalid ISO week format"):
        validate_iso_week("2026-52")


def test_raw_news_item_normalizes_url_computes_deterministic_id_and_rejects_naive_dt() -> None:
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    item_a = RawNewsItem(
        profile_id="ai-sdlc",
        source_id="github-blog",
        source_name="GitHub Blog",
        source_channel="rss",
        canonical_url="https://github.blog/changelog/launch/?utm_source=rss#top",
        title="  Copilot GA Release  ",
        published_at=now,
        fetched_at=now,
    )
    item_b = RawNewsItem(
        profile_id="ai-sdlc",
        source_id="hn-ai-sdlc",
        source_name="HackerNews",
        source_channel="community",
        canonical_url="https://GITHUB.BLOG/changelog/launch",
        title="Copilot GA Release",
        published_at=now,
        fetched_at=now,
    )

    assert item_a.title == "Copilot GA Release"
    assert item_a.canonical_url == "https://github.blog/changelog/launch"
    assert item_a.raw_url == "https://github.blog/changelog/launch/?utm_source=rss#top"
    assert item_a.id == item_b.id == compute_item_id("ai-sdlc", item_a.canonical_url)

    with pytest.raises(ValidationError, match="timezone-aware"):
        RawNewsItem(
            profile_id="ai-sdlc",
            source_id="github-blog",
            source_name="GitHub Blog",
            source_channel="rss",
            canonical_url="https://github.blog/post",
            title="Naive timestamp",
            published_at=datetime(2026, 12, 22, 12, 0, 0),
            fetched_at=now,
        )

    with pytest.raises(ValidationError, match="does not match deterministic id"):
        RawNewsItem(
            id="wrong-id",
            profile_id="ai-sdlc",
            source_id="github-blog",
            source_name="GitHub Blog",
            source_channel="rss",
            canonical_url="https://github.blog/post",
            title="Mismatched ID",
            published_at=now,
            fetched_at=now,
        )


def test_story_cluster_deterministic_id_and_unique_members() -> None:
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    cluster = StoryCluster(
        profile_id="ai-sdlc",
        iso_week="2026-W52",
        canonical_url="https://openai.com/news/codex/?utm_medium=social",
        canonical_title="Codex GA",
        primary_source_id="openai-news",
        primary_source_name="OpenAI News",
        is_official_vendor=True,
        published_at=now,
        member_item_ids=["item-1", "item-2"],
        outlet_count=2,
    )
    assert cluster.canonical_url == "https://openai.com/news/codex"
    assert cluster.id == compute_cluster_id("ai-sdlc", "2026-W52", cluster.canonical_url)

    with pytest.raises(ValidationError, match="unique IDs"):
        StoryCluster(
            profile_id="ai-sdlc",
            iso_week="2026-W52",
            canonical_url="https://openai.com/news/codex",
            canonical_title="Codex GA",
            primary_source_id="openai-news",
            primary_source_name="OpenAI News",
            published_at=now,
            member_item_ids=["dup", "dup"],
        )


def test_topic_profile_validation_and_rubric_hash_rotation() -> None:
    profile = _make_sample_profile()
    assert [s.id for s in profile.enabled_sources()] == ["vendor-blog"]

    hash_initial = profile.rubric_hash()
    assert len(hash_initial) == 16
    assert hash_initial == profile.rubric_hash()

    changed_category = profile.model_copy(update={"categories": ["Agents", "Models", "Security"]})
    assert changed_category.rubric_hash() != hash_initial

    changed_rubric = profile.model_copy(
        update={
            "editorial_rubric": profile.editorial_rubric.model_copy(update={"prompt_version": "2"})
        }
    )
    assert changed_rubric.rubric_hash() != hash_initial

    with pytest.raises(ValidationError, match="Invalid regex pattern"):
        RelevanceRules(required_any_patterns=["[unclosed"])

    with pytest.raises(ValidationError, match="Duplicate source id"):
        TopicProfile(
            version="1.0",
            id="dup-sources",
            name="Dup",
            description="Dup",
            categories=["A"],
            sources=[profile.sources[0], profile.sources[0]],
            editorial_rubric=profile.editorial_rubric,
        )

    with pytest.raises(ValidationError, match="Duplicate category"):
        TopicProfile(
            version="1.0",
            id="dup-cats",
            name="Dup",
            description="Dup",
            categories=["Agents", "agents"],
            sources=[profile.sources[0]],
            editorial_rubric=profile.editorial_rubric,
        )


def test_weekly_briefing_rejects_inverted_window() -> None:
    start = datetime(2026, 12, 22, 0, 0, 0, tzinfo=UTC)
    earlier = datetime(2026, 12, 15, 0, 0, 0, tzinfo=UTC)
    with pytest.raises(ValidationError, match="window_end"):
        WeeklyBriefing(
            profile_id="ai-sdlc",
            profile_name="AI SDLC",
            iso_week="2026-W52",
            window_start=start,
            window_end=earlier,
            generated_at=start,
            total_ingested=10,
            total_passed_sieve=5,
            total_clusters=3,
        )
