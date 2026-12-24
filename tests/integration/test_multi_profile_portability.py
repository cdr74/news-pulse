"""Hermetic multi-profile portability tests proving 100% subject-agnosticism (Backlog M5-T2)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from pulse.core.config import PulseSettings
from pulse.core.models import RawNewsItem
from pulse.core.profiles import discover_profiles, load_profile
from pulse.ingestion import IngestionOrchestrator
from pulse.pipeline import AntiFluffSieve, EventDeduplicator, PulsePipelineRunner
from pulse.presentation import PulseExportBundle
from pulse.providers import MockProvider

NOW = datetime(2026, 12, 23, 15, 0, 0, tzinfo=UTC)


def test_discover_profiles_loads_both_ai_sdlc_and_appsec_profiles() -> None:
    profiles = discover_profiles(Path("profiles"))
    ids = [p.id for p in profiles]
    assert "ai-sdlc" in ids
    assert "appsec-pulse" in ids

    ai_sdlc = load_profile("ai-sdlc", Path("profiles"))
    assert len(ai_sdlc.enabled_sources()) == 30
    assert len(ai_sdlc.categories) == 6

    appsec = load_profile("appsec-pulse", Path("profiles"))
    assert len(appsec.enabled_sources()) == 19
    assert len(appsec.categories) == 6
    assert appsec.rubric_hash() != ai_sdlc.rubric_hash()


def test_curated_ai_sdlc_sieve_passes_new_eval_and_agent_sources() -> None:
    ai_sdlc = load_profile("ai-sdlc", Path("profiles"))
    sieve = AntiFluffSieve(ai_sdlc)

    curated_samples = [
        ("hamel-husain", "Lies, Damned Lies, and AI Benchmarks", "Evaluating benchmark validity."),
        ("addy-osmani", "Testing for coding agents", "Deterministic verification loops."),
        (
            "datadog-engineering",
            "How we measured whether our CI/CD tooling was ready for AI agents",
            "Telemetry and sandbox latency.",
        ),
        ("playwright-releases", "Playwright Releases: v1.66.1", "New browser agent locators."),
        ("promptfoo-releases", "Promptfoo Releases: 0.128.0", "CI regression assertions."),
        ("inspect-ai-releases", "Inspect AI Releases: v0.3.298", "Sandboxed task evaluation."),
    ]
    for source_id, title, excerpt in curated_samples:
        item = RawNewsItem(
            profile_id="ai-sdlc",
            source_id=source_id,
            source_name=source_id,
            source_channel="rss",
            canonical_url=f"https://{source_id}.example.com/post",
            title=title,
            content_excerpt=excerpt,
            published_at=NOW,
            fetched_at=NOW,
        )
        assert sieve.evaluate(item).passed is True, f"Expected pass for {title!r}"


def test_appsec_primary_research_beats_breaking_aggregators_in_stage2_dedup() -> None:
    primary = RawNewsItem(
        profile_id="appsec-pulse",
        source_id="chainguard-unchained",
        source_name="Chainguard Unchained",
        source_channel="rss",
        is_official_vendor=True,
        authority_weight=1.3,
        canonical_url="https://www.chainguard.dev/unchained/pymilvus-3-0-6-compromised",
        title="pymilvus 3.0.6 compromised on PyPI supply-chain attack",
        content_excerpt="Chainguard detected and blocked malicious pymilvus 3.0.6 on PyPI.",
        published_at=NOW,
        fetched_at=NOW,
    )
    aggregator = RawNewsItem(
        profile_id="appsec-pulse",
        source_id="bleepingcomputer",
        source_name="BleepingComputer",
        source_channel="rss",
        is_official_vendor=False,
        authority_weight=0.95,
        canonical_url="https://www.bleepingcomputer.com/news/security/pymilvus-pypi-compromised",
        title="Malicious pymilvus 3.0.6 package compromised on PyPI supply-chain attack",
        content_excerpt=(
            "Report citing https://www.chainguard.dev/unchained/pymilvus-3-0-6-compromised"
        ),
        published_at=NOW,
        fetched_at=NOW,
    )

    clusters = EventDeduplicator().deduplicate(
        [aggregator, primary],
        profile_id="appsec-pulse",
        iso_week="2026-W52",
    )
    assert len(clusters) == 1
    assert clusters[0].canonical_url == primary.canonical_url
    assert clusters[0].primary_source_id == "chainguard-unchained"
    assert any(link.url == aggregator.canonical_url for link in clusters[0].related_links)


def test_appsec_profile_sieve_filters_real_security_signals_vs_fluff() -> None:
    appsec = load_profile("appsec-pulse", Path("profiles"))
    sieve = AntiFluffSieve(appsec)

    concrete_cve = RawNewsItem(
        profile_id="appsec-pulse",
        source_id="cisa-advisories",
        source_name="CISA Cybersecurity Advisories",
        source_channel="rss",
        is_official_vendor=True,
        canonical_url="https://www.cisa.gov/advisories/cve-2026-12345",
        title="CISA Adds CVE-2026-12345 Critical RCE Vulnerability to KEV Catalog",
        content_excerpt="Actively exploited remote code execution flaw with immediate patch guidance.",
        published_at=NOW,
        fetched_at=NOW,
    )
    trivy_release = RawNewsItem(
        profile_id="appsec-pulse",
        source_id="trivy-releases",
        source_name="Aqua Trivy Releases",
        source_channel="github_releases",
        is_official_vendor=True,
        canonical_url="https://github.com/aquasecurity/trivy/releases/tag/v0.70.0",
        title="Aqua Trivy Releases: v0.70.0",
        content_excerpt="Added CycloneDX SBOM attestation verification and Kubernetes runtime checks.",
        published_at=NOW,
        fetched_at=NOW,
    )
    vendor_fluff = RawNewsItem(
        profile_id="appsec-pulse",
        source_id="vendor-blog",
        source_name="Vendor",
        source_channel="rss",
        canonical_url="https://example.com/webinar",
        title="Register Now: Top 10 Best Security Tools for an Unhackable Cloud",
        content_excerpt="Free whitepaper download and webinar registration.",
        published_at=NOW,
        fetched_at=NOW,
    )

    assert sieve.evaluate(concrete_cve).passed is True
    assert sieve.evaluate(trivy_release).passed is True
    assert sieve.evaluate(vendor_fluff).passed is False


async def test_multi_profile_offline_sync_and_combined_pulse_json_export(tmp_path: Path) -> None:
    settings = PulseSettings(
        pulse_db_path=tmp_path / "data" / "pulse.db",
        pulse_profiles_dir=Path("profiles"),
        pulse_reports_dir=tmp_path / "reports",
        pulse_export_path=tmp_path / "web" / "public" / "pulse.json",
        pulse_llm_provider="mock",
    )

    ai_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>GitHub Ships Deterministic Copilot Eval Harness</title>
        <link>https://github.blog/copilot-eval-harness</link>
        <pubDate>Tue, 22 Dec 2026 12:00:00 +0000</pubDate>
        <description>Run automated LLM evaluations across pull requests.</description>
      </item>
    </channel></rss>"""

    appsec_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>PortSwigger Discloses HTTP/3 Request Smuggling Vulnerability</title>
        <link>https://portswigger.net/research/http3-request-smuggling</link>
        <pubDate>Tue, 22 Dec 2026 14:00:00 +0000</pubDate>
        <description>New web and API exploitation technique affecting reverse proxies.</description>
      </item>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "github.blog/feed" in url:
            return httpx.Response(200, text=ai_rss)
        if "portswigger.net/research/rss" in url:
            return httpx.Response(200, text=appsec_rss)
        if "api.github.com" in url:
            return httpx.Response(200, json=[])
        if "hn.algolia.com" in url:
            return httpx.Response(200, json={"hits": []})
        return httpx.Response(200, text="<rss version='2.0'><channel></channel></rss>")

    orchestrator = IngestionOrchestrator(backoff_seconds=0.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = PulsePipelineRunner(
            settings,
            provider=MockProvider(),
            orchestrator=orchestrator,
            client=client,
        )
        ai_summary = await runner.run_sync(profile_id="ai-sdlc", iso_week="2026-W52", now=NOW)
        appsec_summary = await runner.run_sync(
            profile_id="appsec-pulse", iso_week="2026-W52", now=NOW
        )

    assert len(ai_summary.ranking.briefing.entries) == 1
    assert len(appsec_summary.ranking.briefing.entries) == 1

    bundle = PulseExportBundle.model_validate(
        json.loads(settings.pulse_export_path.read_text(encoding="utf-8"))
    )
    assert [p.id for p in bundle.profiles] == ["ai-sdlc", "appsec-pulse"]
    assert bundle.profiles[0].weeks[0].entries[0].url == "https://github.blog/copilot-eval-harness"
    assert (
        bundle.profiles[1].weeks[0].entries[0].url
        == "https://portswigger.net/research/http3-request-smuggling"
    )
    assert (tmp_path / "reports" / "ai-sdlc-2026-W52.md").is_file()
    assert (tmp_path / "reports" / "appsec-pulse-2026-W52.md").is_file()
