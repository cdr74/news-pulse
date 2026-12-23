"""Hermetic unit tests for Stage 1 deterministic AntiFluffSieve."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from pulse.core.models import (
    EditorialRubric,
    FluffRules,
    RawNewsItem,
    RelevanceRules,
    SourceConfig,
    TopicProfile,
)
from pulse.core.profiles import load_profile
from pulse.pipeline import AntiFluffSieve

NOW = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)


def _make_item(
    title: str,
    excerpt: str = "",
    *,
    url: str = "https://example.com/post",
    is_official: bool = False,
    profile_id: str = "ai-sdlc",
) -> RawNewsItem:
    return RawNewsItem(
        profile_id=profile_id,
        source_id="test-src",
        source_name="Test Source",
        source_channel="rss",
        is_official_vendor=is_official,
        canonical_url=url,
        title=title,
        content_excerpt=excerpt,
        published_at=NOW,
        fetched_at=NOW,
    )


def test_stage1_sieve_high_precision_and_recall_on_ai_sdlc_samples() -> None:
    profile = load_profile("ai-sdlc", Path("profiles"))
    sieve = AntiFluffSieve(profile)

    expected_pass = [
        _make_item(
            "How GitHub Copilot Fusion picks a model",
            "Deep dive into model routing inside GitHub Copilot.",
            url="https://github.blog/copilot-fusion",
            is_official=True,
        ),
        _make_item(
            "Anthropic Shifts Claude Code Best Practices From Prompt Tuning to Automated Harness",
            "Engineering teams adopt deterministic eval harnesses for coding agents.",
            url="https://infoq.com/claude-code-harness",
        ),
        _make_item(
            "Article: Your Evals Are Lying to You: Debugging LLM-as-Judge and RAG Evaluations",
            "Concrete pitfalls when measuring LLM evaluation reliability in CI.",
            url="https://infoq.com/evals-lying",
        ),
        _make_item(
            "Bridging the Frontier With Efficiency: Self-Hosting Junie Lite",
            "JetBrains benchmarks self-hosted Junie coding agent latency.",
            url="https://blog.jetbrains.com/junie-lite",
            is_official=True,
        ),
        _make_item(
            "How Google Builds a Data Center Supply Chain AI Platform with ADK and MCP",
            "Production architecture using ADK and Model Context Protocol.",
            url="https://developers.googleblog.com/adk-mcp",
            is_official=True,
        ),
        _make_item(
            "llm-anthropic 0.32",
            "CLI plugin release supporting new Anthropic streaming tool calls.",
            url="https://simonwillison.net/llm-anthropic-032",
        ),
    ]

    expected_drop = [
        _make_item(
            "Observing BGP during an RPKI outage",
            "Network telemetry across autonomous systems during route leaks.",
            url="https://blog.cloudflare.com/bgp-rpki",
            is_official=True,
        ),
        _make_item(
            "Small Talk With Andrew Tolesnikov, Founder of Soul Studios",
            "Interview on indie game development and studio management.",
            url="https://blog.jetbrains.com/small-talk",
            is_official=True,
        ),
        _make_item(
            "Opening an OpenAI Office in Canada",
            "OpenAI announces regional expansion in Toronto.",
            url="https://openai.com/news/canada-office",
            is_official=True,
        ),
        _make_item(
            "Startup Raises $50M Series B Funding for AI Platform",
            "Announces new venture capital round led by investors.",
            url="https://example.com/funding-pr",
        ),
        _make_item(
            "Top 10 Best AI Tools You Won't Believe in 2026",
            "Affiliate link included for every coding tool.",
            url="https://example.com/clickbait-listicle",
        ),
        _make_item(
            "Why This Agent Replaces All Software Engineers",
            "Hot take predicting the end of engineering teams.",
            url="https://example.com/replaces-engineers",
        ),
        _make_item(
            "NEXT GEN AI AGENT COMING SOON!!",
            "",
            url="https://example.com/empty-teaser",
        ),
    ]

    pass_results = sieve.evaluate_batch(expected_pass)
    for item, result in zip(expected_pass, pass_results, strict=True):
        assert result.passed is True, f"Expected PASS for {item.title!r}, got {result}"
        assert result.relevance_score >= 0.45

    # Official vendor item scores higher than non-vendor with same pattern hits
    assert pass_results[0].relevance_score > pass_results[-1].relevance_score

    drop_results = sieve.evaluate_batch(expected_drop)
    for item, result in zip(expected_drop, drop_results, strict=True):
        assert result.passed is False, f"Expected DROP for {item.title!r}, got {result}"
        assert result.reasons


def test_stage1_sieve_is_domain_agnostic_and_enforces_required_all_patterns() -> None:
    rust_profile = TopicProfile(
        version="1.0",
        id="rust-systems",
        name="Rust Systems Pulse",
        description="Weekly Rust compiler and async runtime updates.",
        categories=["Compiler", "Async"],
        sources=[
            SourceConfig(
                id="rust-blog",
                name="Rust Blog",
                channel="rss",
                url="https://blog.rust-lang.org/feed.xml",
                is_official_vendor=True,
            )
        ],
        relevance_rules=RelevanceRules(
            required_all_patterns=[r"\brust\b", r"\b(?:compiler|tokio|cargo|borrow checker)\b"],
            negative_title_patterns=[r"\bmeetup\b"],
        ),
        fluff_rules=FluffRules(drop_patterns=[r"\bsponsored\b"]),
        editorial_rubric=EditorialRubric(audience="Systems devs", prioritize=["Releases"]),
    )

    sieve = AntiFluffSieve(rust_profile)

    both_match = _make_item(
        "Rust 1.92 stabilizes parallel cargo builds",
        "Faster incremental compilation in the Rust compiler.",
        url="https://blog.rust-lang.org/1-92",
        is_official=True,
        profile_id="rust-systems",
    )
    only_one_group = _make_item(
        "Rust community governance update",
        "Annual council election timeline.",
        url="https://blog.rust-lang.org/governance",
        is_official=True,
        profile_id="rust-systems",
    )

    res_pass = sieve.evaluate(both_match)
    assert res_pass.passed is True
    assert "official_vendor" in res_pass.reasons

    res_fail = sieve.evaluate(only_one_group)
    assert res_fail.passed is False
    assert any(r.startswith("missing_required_all:") for r in res_fail.reasons)
