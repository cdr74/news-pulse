"""Hermetic offline unit tests for RSS/Atom, GitHub Releases, HN Algolia, and Orchestrator."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from pulse.core.models import (
    EditorialRubric,
    FluffRules,
    RelevanceRules,
    SourceConfig,
    TopicProfile,
)
from pulse.ingestion import (
    CollectorError,
    CommunityCollector,
    FeedParseError,
    GitHubReleasesCollector,
    IngestionOrchestrator,
    RssAtomCollector,
    strip_html_to_text,
)

NOW = datetime(2026, 12, 23, 15, 0, 0, tzinfo=UTC)
SINCE = NOW - timedelta(days=7)


def _rss_source(
    source_id: str = "vendor-rss",
    url: str = "https://vendor.example.com/feed.xml",
    *,
    is_official: bool = True,
) -> SourceConfig:
    return SourceConfig(
        id=source_id,
        name="Vendor Blog",
        channel="rss",
        url=url,
        is_official_vendor=is_official,
        authority_weight=1.3 if is_official else 1.0,
    )


def test_strip_html_to_text_removes_scripts_styles_and_truncates() -> None:
    raw = (
        "<style>.a{color:red}</style><script>alert(1)</script>"
        "<p>Hello &amp; <b>world</b>!</p><div>Second line</div>"
    )
    assert strip_html_to_text(raw) == "Hello & world! Second line"
    assert strip_html_to_text("a" * 50, max_chars=10) == "aaaaaaaaa…"


async def test_rss_collector_parses_rss2_sanitizes_bare_ampersand_and_handles_dateless_items() -> (
    None
):
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"
         xmlns:dc="http://purl.org/dc/elements/1.1/">
      <channel>
        <title>Vendor Blog</title>
        <item>
          <title>Copilot &amp; Agent Launch</title>
          <link>https://vendor.example.com/posts/copilot-ga/?utm_source=rss</link>
          <pubDate>Tue, 22 Dec 2026 14:00:00 +0000</pubDate>
          <description>Short summary</description>
          <content:encoded><![CDATA[<p>Full R&D details for <b>Copilot GA</b>.</p>]]></content:encoded>
        </item>
        <item>
          <title>Dateless Google-Style Post with bare & ampersand</title>
          <link>https://vendor.example.com/posts/dateless</link>
          <description>No pubDate element here</description>
        </item>
        <item>
          <title>Too Old Post</title>
          <link>https://vendor.example.com/posts/old</link>
          <dc:date>2026-11-01T10:00:00Z</dc:date>
          <description>Should be filtered by since</description>
        </item>
      </channel>
    </rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://vendor.example.com/feed.xml"
        return httpx.Response(200, text=rss_xml)

    collector = RssAtomCollector(backoff_seconds=0.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await collector.fetch(_rss_source(), "ai-sdlc", SINCE, NOW, client)

    assert len(items) == 2
    assert items[0].canonical_url == "https://vendor.example.com/posts/copilot-ga"
    assert items[0].content_excerpt == "Full R&D details for Copilot GA."
    assert items[0].published_at == datetime(2026, 12, 22, 14, 0, 0, tzinfo=UTC)

    # Dateless item falls back cleanly to `now`
    assert items[1].canonical_url == "https://vendor.example.com/posts/dateless"
    assert items[1].published_at == NOW


async def test_rss_collector_parses_atom_and_rejects_unrecoverable_xml() -> None:
    atom_xml = """<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Practitioner Blog</title>
      <entry>
        <title>Debugging LLM Evals in CI</title>
        <link rel="self" href="https://blog.example.org/atom/1"/>
        <link rel="alternate" href="https://blog.example.org/posts/evals-ci/"/>
        <published>2026-12-21T15:30:00-05:00</published>
        <summary type="html">&lt;p&gt;Practical eval harness lessons.&lt;/p&gt;</summary>
      </entry>
    </feed>"""

    def handler(request: httpx.Request) -> httpx.Response:
        if "broken" in str(request.url):
            return httpx.Response(200, text="<html><body>Not XML at all <<<")
        return httpx.Response(200, text=atom_xml)

    collector = RssAtomCollector(backoff_seconds=0.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await collector.fetch(
            _rss_source("atom-feed", "https://blog.example.org/atom.xml", is_official=False),
            "ai-sdlc",
            SINCE,
            NOW,
            client,
        )
        assert len(items) == 1
        assert items[0].canonical_url == "https://blog.example.org/posts/evals-ci"
        assert items[0].published_at == datetime(2026, 12, 21, 20, 30, 0, tzinfo=UTC)
        assert items[0].content_excerpt == "Practical eval harness lessons."

        with pytest.raises(FeedParseError, match="Malformed RSS/Atom XML"):
            await collector.fetch(
                _rss_source("broken", "https://blog.example.org/broken.xml"),
                "ai-sdlc",
                SINCE,
                NOW,
                client,
            )


async def test_github_releases_collector_filters_drafts_prereleases_and_handles_rate_limit() -> (
    None
):
    releases_payload = [
        {
            "tag_name": "v2.1.0",
            "name": "v2.1.0 - Subagent Sandboxing",
            "html_url": "https://github.com/anthropics/claude-code/releases/tag/v2.1.0",
            "body": "## Changes\nAdded isolated sandbox execution for CI.",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-12-22T10:00:00Z",
        },
        {
            "tag_name": "v2.2.0-rc1",
            "name": "v2.2.0-rc1",
            "html_url": "https://github.com/anthropics/claude-code/releases/tag/v2.2.0-rc1",
            "body": "Release candidate",
            "draft": False,
            "prerelease": True,
            "published_at": "2026-12-23T08:00:00Z",
        },
        {
            "tag_name": "v2.2.0-draft",
            "name": "Draft",
            "html_url": "https://github.com/anthropics/claude-code/releases/tag/v2.2.0-draft",
            "body": "WIP",
            "draft": True,
            "prerelease": False,
            "published_at": "2026-12-23T09:00:00Z",
        },
        {
            "tag_name": "v1.0.0",
            "name": "Old release",
            "html_url": "https://github.com/anthropics/claude-code/releases/tag/v1.0.0",
            "body": "Old",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-10-01T00:00:00Z",
        },
    ]

    seen_auth_headers: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth_headers.append(request.headers.get("Authorization"))
        if "ratelimited" in str(request.url):
            return httpx.Response(
                403,
                headers={"X-RateLimit-Remaining": "0"},
                json={"message": "API rate limit exceeded"},
            )
        return httpx.Response(200, json=releases_payload)

    source = SourceConfig(
        id="claude-code-releases",
        name="Claude Code Releases",
        channel="github_releases",
        url="https://api.github.com/repos/anthropics/claude-code/releases",
        is_official_vendor=True,
        query_params={"per_page": 10, "include_prereleases": False},
    )

    collector = GitHubReleasesCollector(github_token="ghp_test_token", backoff_seconds=0.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await collector.fetch(source, "ai-sdlc", SINCE, NOW, client)
        assert len(items) == 1
        assert items[0].title == "Claude Code Releases: v2.1.0 - Subagent Sandboxing"
        assert "isolated sandbox execution" in items[0].content_excerpt
        assert seen_auth_headers[-1] == "Bearer ghp_test_token"

        # Enable prereleases
        pre_source = source.model_copy(
            update={"query_params": {"per_page": 10, "include_prereleases": True}}
        )
        items_with_pre = await collector.fetch(pre_source, "ai-sdlc", SINCE, NOW, client)
        assert len(items_with_pre) == 2

        # Rate limit error message mentions GITHUB_TOKEN
        rl_source = source.model_copy(
            update={"url": "https://api.github.com/repos/ratelimited/repo/releases"}
        )
        with pytest.raises(CollectorError, match="GITHUB_TOKEN"):
            await collector.fetch(rl_source, "ai-sdlc", SINCE, NOW, client)


async def test_community_collector_fans_out_queries_dedups_and_handles_self_posts() -> None:
    seen_queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params.get("query", "")
        seen_queries.append(query)
        assert request.url.params.get("typoTolerance") == "false"
        assert request.url.params.get("restrictSearchableAttributes") == "title,url"
        assert "points>=50" in (request.url.params.get("numericFilters") or "")

        if query == "claude code":
            hits = [
                {
                    "objectID": "42001",
                    "title": "Claude Code v2.1 ships sandboxed subagents",
                    "url": "https://vendor.example.com/posts/copilot-ga/?ref=hn",
                    "points": 180,
                    "num_comments": 95,
                    "created_at": "2026-12-22T15:00:00Z",
                },
                {
                    "objectID": "42002",
                    "title": "Ask HN: Best LLM eval harness for CI?",
                    "url": None,
                    "story_text": "<p>Looking for practical eval frameworks.</p>",
                    "points": 120,
                    "num_comments": 88,
                    "created_at": "2026-12-22T16:00:00Z",
                },
            ]
        else:
            hits = [
                {
                    "objectID": "42001",
                    "title": "Claude Code v2.1 ships sandboxed subagents",
                    "url": "https://vendor.example.com/posts/copilot-ga",
                    "points": 260,
                    "num_comments": 110,
                    "created_at": "2026-12-22T15:00:00Z",
                },
                {
                    "objectID": "42003",
                    "title": "Low score noise",
                    "url": "https://noise.example.com/post",
                    "points": 12,
                    "num_comments": 2,
                    "created_at": "2026-12-22T17:00:00Z",
                },
            ]
        return httpx.Response(200, text=json.dumps({"hits": hits}))

    source = SourceConfig(
        id="hn-ai-sdlc",
        name="HackerNews AI SDLC Stories",
        channel="community",
        url="https://hn.algolia.com/api/v1/search_by_date",
        query_params={
            "queries": ["claude code", "coding agent"],
            "tags": "story",
            "min_points": 50,
        },
    )

    collector = CommunityCollector(backoff_seconds=0.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await collector.fetch(source, "ai-sdlc", SINCE, NOW, client)

    assert seen_queries == ["claude code", "coding agent"]
    assert len(items) == 2

    by_url = {item.canonical_url: item for item in items}
    shared = by_url["https://vendor.example.com/posts/copilot-ga"]
    assert shared.engagement.points == 260
    assert shared.engagement.comments == 110

    self_post = by_url["https://news.ycombinator.com/item?id=42002"]
    assert self_post.content_excerpt == "Looking for practical eval frameworks."


async def test_orchestrator_isolates_failures_retries_503_and_merges_official_with_hn() -> None:
    attempts = {"flaky": 0}

    rss_ok = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Official Launch Post</title>
        <link>https://vendor.example.com/launch</link>
        <pubDate>Tue, 22 Dec 2026 12:00:00 +0000</pubDate>
        <description>Official engineering launch details for our coding agent.</description>
      </item>
    </channel></rss>"""

    hn_ok = {
        "hits": [
            {
                "objectID": "55555",
                "title": "Official Launch Post",
                "url": "https://vendor.example.com/launch?utm_source=hn",
                "points": 340,
                "num_comments": 140,
                "created_at": "2026-12-22T13:00:00Z",
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "flaky" in url_str:
            attempts["flaky"] += 1
            if attempts["flaky"] == 1:
                return httpx.Response(503, text="Service Unavailable")
            return httpx.Response(200, text=rss_ok)
        if "broken" in url_str:
            return httpx.Response(500, text="Internal Server Error")
        if "algolia" in url_str:
            return httpx.Response(200, json=hn_ok)
        raise AssertionError(f"Unexpected URL {url_str}")

    profile = TopicProfile(
        version="1.0",
        id="test-profile",
        name="Test Pulse",
        description="Orchestrator isolation test",
        categories=["Agents"],
        sources=[
            _rss_source("flaky-official", "https://flaky.example.com/feed.xml", is_official=True),
            _rss_source("broken-feed", "https://broken.example.com/feed.xml", is_official=False),
            SourceConfig(
                id="hn-feed",
                name="HackerNews",
                channel="community",
                url="https://hn.algolia.com/api/v1/search_by_date",
                is_official_vendor=False,
                authority_weight=0.9,
                query_params={"queries": ["agent"], "min_points": 50},
            ),
            SourceConfig(
                id="disabled-feed",
                name="Disabled",
                channel="rss",
                url="https://never-called.example.com/rss",
                enabled=False,
            ),
        ],
        relevance_rules=RelevanceRules(required_any_patterns=[r"\bagent\b"]),
        fluff_rules=FluffRules(),
        editorial_rubric=EditorialRubric(audience="Engineers", prioritize=["Launches"]),
    )

    orchestrator = IngestionOrchestrator(max_concurrency=3, max_retries=2, backoff_seconds=0.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        batch = await orchestrator.ingest_profile(profile, SINCE, now=NOW, client=client)

    assert attempts["flaky"] == 2
    assert len(batch.watermarks) == 3  # disabled source skipped

    wm_by_source = {wm.source_id: wm for wm in batch.watermarks}
    assert wm_by_source["flaky-official"].last_status == "ok"
    assert wm_by_source["flaky-official"].items_fetched == 1
    assert wm_by_source["hn-feed"].last_status == "ok"
    assert wm_by_source["broken-feed"].last_status == "error"
    assert wm_by_source["broken-feed"].last_error is not None
    assert "500" in wm_by_source["broken-feed"].last_error

    # Official vendor item merged with HN engagement metrics into 1 canonical item
    assert len(batch.items) == 1
    merged = batch.items[0]
    assert merged.source_id == "flaky-official"
    assert merged.is_official_vendor is True
    assert merged.engagement.points == 340
    assert merged.engagement.comments == 140
