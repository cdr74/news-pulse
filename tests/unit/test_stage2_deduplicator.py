"""Hermetic unit tests for Stage 2 (Layer 1) EventDeduplicator."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pulse.core.models import EngagementMetrics, RawNewsItem, SourceChannel
from pulse.pipeline import EventDeduplicator

BASE_TIME = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)


def _item(
    *,
    source_id: str,
    source_name: str,
    channel: SourceChannel = "rss",
    is_official: bool = False,
    authority: float = 1.0,
    url: str,
    title: str,
    excerpt: str = "",
    hours_offset: int = 0,
    points: int = 0,
    comments: int = 0,
) -> RawNewsItem:
    ts = BASE_TIME + timedelta(hours=hours_offset)
    return RawNewsItem(
        profile_id="ai-sdlc",
        source_id=source_id,
        source_name=source_name,
        source_channel=channel,
        is_official_vendor=is_official,
        authority_weight=authority,
        canonical_url=url,
        title=title,
        content_excerpt=excerpt,
        published_at=ts,
        fetched_at=ts,
        engagement=EngagementMetrics(points=points, comments=comments),
    )


def test_deduplicator_clusters_multi_outlet_launch_and_elects_official_vendor() -> None:
    official = _item(
        source_id="openai-news",
        source_name="OpenAI News",
        is_official=True,
        authority=1.3,
        url="https://openai.com/news/codex-cli-2",
        title="OpenAI Launches Codex CLI 2.0",
        excerpt="OpenAI shipped Codex CLI 2.0 with sandboxed subagent execution and MCP support.",
        hours_offset=0,
    )
    secondary_citing = _item(
        source_id="simon-willison",
        source_name="Simon Willison",
        is_official=False,
        authority=1.25,
        url="https://simonwillison.net/2026/Dec/22/codex-cli-2",
        title="Notes on Codex CLI 2.0",
        excerpt="Testing the new terminal agent announced at https://openai.com/news/codex-cli-2/?ref=sw.",
        hours_offset=2,
    )
    hn_thread = _item(
        source_id="hn-ai-sdlc",
        source_name="HackerNews",
        channel="community",
        is_official=False,
        authority=0.9,
        url="https://news.ycombinator.com/item?id=990001",
        title="OpenAI Launches Codex CLI 2.0 with MCP Support",
        excerpt="HackerNews discussion (420 points, 190 comments): https://news.ycombinator.com/item?id=990001",
        hours_offset=3,
        points=420,
        comments=190,
    )

    deduper = EventDeduplicator()
    clusters = deduper.deduplicate(
        [hn_thread, secondary_citing, official],
        profile_id="ai-sdlc",
        iso_week="2026-W52",
    )

    assert len(clusters) == 1
    cluster = clusters[0]
    assert cluster.canonical_url == "https://openai.com/news/codex-cli-2"
    assert cluster.primary_source_id == "openai-news"
    assert cluster.is_official_vendor is True
    assert cluster.outlet_count == 3
    assert cluster.community_points == 420
    assert cluster.community_comments == 190
    related_urls = {link.url for link in cluster.related_links}
    assert "https://simonwillison.net/2026/Dec/22/codex-cli-2" in related_urls
    assert "https://news.ycombinator.com/item?id=990001" in related_urls


def test_deduplicator_keeps_distinct_launches_from_same_vendor_separate() -> None:
    codex = _item(
        source_id="openai-news",
        source_name="OpenAI News",
        is_official=True,
        url="https://openai.com/news/codex-cli-2",
        title="OpenAI Launches Codex CLI 2.0 for Local Terminal Coding",
        excerpt="Terminal coding agent with sandboxed shell execution.",
    )
    audio = _item(
        source_id="openai-news",
        source_name="OpenAI News",
        is_official=True,
        url="https://openai.com/news/realtime-audio-api",
        title="OpenAI Releases Realtime Speech-to-Speech Audio API v3",
        excerpt="Low-latency WebRTC voice streaming for customer support telephony.",
        hours_offset=4,
    )

    clusters = EventDeduplicator().deduplicate(
        [codex, audio],
        profile_id="ai-sdlc",
        iso_week="2026-W52",
    )
    assert len(clusters) == 2


def test_deduplicator_suppresses_prior_published_urls_and_link_posts() -> None:
    prior_url = "https://blog.jetbrains.com/junie-ga"
    reposted_official = _item(
        source_id="jetbrains-blog",
        source_name="JetBrains Blog",
        is_official=True,
        url="https://blog.jetbrains.com/junie-ga/?utm_source=feed",
        title="JetBrains Ships Junie GA",
        excerpt="Junie is generally available.",
    )
    secondary_link_post = _item(
        source_id="infoq",
        source_name="InfoQ",
        is_official=False,
        url="https://infoq.com/news/jetbrains-junie-recap",
        title="Recap of JetBrains Junie Release",
        excerpt=f"Coverage referencing original post {prior_url}/",
    )
    fresh_story = _item(
        source_id="github-blog",
        source_name="GitHub Blog",
        is_official=True,
        url="https://github.blog/eval-runner-ga",
        title="GitHub Actions Adds Native LLM Eval Runner",
        excerpt="Run deterministic prompt evaluations in pull requests.",
    )

    clusters = EventDeduplicator().deduplicate(
        [reposted_official, secondary_link_post, fresh_story],
        profile_id="ai-sdlc",
        iso_week="2026-W52",
        prior_published_urls={prior_url},
    )
    assert [c.canonical_url for c in clusters] == ["https://github.blog/eval-runner-ga"]
