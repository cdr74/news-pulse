"""Hermetic end-to-end integration tests for PulsePipelineRunner and Click CLI."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from click.testing import CliRunner

from pulse.core.config import PulseSettings
from pulse.db import PulseRepository
from pulse.ingestion import IngestionOrchestrator
from pulse.pipeline import PulsePipelineRunner
from pulse.presentation.cli import main
from pulse.providers import MockProvider

W51_NOW = datetime(2026, 12, 17, 15, 0, 0, tzinfo=UTC)
W52_NOW = datetime(2026, 12, 23, 15, 0, 0, tzinfo=UTC)


def _write_test_profile(profiles_dir: Path) -> None:
    profiles_dir.mkdir(parents=True, exist_ok=True)
    (profiles_dir / "test-pulse.yaml").write_text(
        """
version: "1.0"
id: "test-pulse"
name: "Test AI SDLC Pulse"
description: "Hermetic test profile"
top_n: 5
lookback_days: 7
categories:
  - "Coding Agents"
  - "Security & Evals"
sources:
  - id: "vendor-rss"
    name: "Vendor Blog"
    channel: "rss"
    url: "https://vendor.example.com/feed.xml"
    is_official_vendor: true
    authority_weight: 1.3
    enabled: true
  - id: "hn-feed"
    name: "HackerNews"
    channel: "community"
    url: "https://hn.algolia.com/api/v1/search_by_date"
    is_official_vendor: false
    authority_weight: 0.9
    enabled: true
    query_params:
      queries:
        - "coding agent"
      min_points: 50
relevance_rules:
  required_any_patterns:
    - '\\b(?:agent|copilot|eval|sandbox|codex)\\b'
  negative_title_patterns:
    - '\\b(?:hiring|office)\\b'
fluff_rules:
  drop_patterns:
    - '\\b(?:top 10 best|you won''t believe)\\b'
editorial_rubric:
  audience: "Staff software engineers"
  prioritize:
    - "Concrete shipped capabilities and engineering benchmarks."
  deprioritize:
    - "Fluff and rehashes."
""",
        encoding="utf-8",
    )


async def test_end_to_end_pipeline_two_weeks_cache_hits_and_cross_week_suppression(
    tmp_path: Path,
) -> None:
    profiles_dir = tmp_path / "profiles"
    _write_test_profile(profiles_dir)

    settings = PulseSettings(
        pulse_db_path=tmp_path / "data" / "pulse.db",
        pulse_profiles_dir=profiles_dir,
        pulse_reports_dir=tmp_path / "reports",
        pulse_export_path=tmp_path / "web" / "public" / "pulse.json",
        pulse_default_profile="test-pulse",
        pulse_llm_provider="mock",
    )

    rss_w51 = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Vendor Ships Codex Coding Agent v1</title>
        <link>https://vendor.example.com/codex-v1</link>
        <pubDate>Wed, 16 Dec 2026 14:00:00 +0000</pubDate>
        <description>Concrete launch of Codex coding agent with deterministic eval support.</description>
      </item>
      <item>
        <title>Top 10 Best Agent Tools You Won't Believe</title>
        <link>https://vendor.example.com/fluff</link>
        <pubDate>Wed, 16 Dec 2026 12:00:00 +0000</pubDate>
        <description>Pure clickbait.</description>
      </item>
    </channel></rss>"""

    rss_w52 = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Vendor Ships Codex Coding Agent v1</title>
        <link>https://vendor.example.com/codex-v1?utm_source=feed</link>
        <pubDate>Wed, 16 Dec 2026 14:00:00 +0000</pubDate>
        <description>Still inside 7-day rolling window but already published in W51.</description>
      </item>
      <item>
        <title>Cloudflare Releases Micro-VM Agent Sandboxes</title>
        <link>https://vendor.example.com/agent-sandboxes</link>
        <pubDate>Tue, 22 Dec 2026 10:00:00 +0000</pubDate>
        <description>Isolated security sandboxes for deterministic coding agent execution.</description>
      </item>
    </channel></rss>"""

    current_rss = {"xml": rss_w51}

    def handler(request: httpx.Request) -> httpx.Response:
        if "vendor.example.com" in str(request.url):
            return httpx.Response(200, text=current_rss["xml"])
        return httpx.Response(200, json={"hits": []})

    orchestrator = IngestionOrchestrator(backoff_seconds=0.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = PulsePipelineRunner(
            settings,
            provider=MockProvider(),
            orchestrator=orchestrator,
            client=client,
        )

        # Week 51 initial sync
        w51_summary = await runner.run_sync(
            profile_id="test-pulse",
            iso_week="2026-W51",
            now=W51_NOW,
        )
        assert len(w51_summary.ranking.briefing.entries) == 1
        assert w51_summary.ranking.briefing.entries[0].url == "https://vendor.example.com/codex-v1"
        assert w51_summary.ranking.cache_hits == 0
        assert w51_summary.export_path is not None and w51_summary.export_path.is_file()
        assert w51_summary.digest_path is not None and w51_summary.digest_path.is_file()

        # Week 51 mid-week re-sync must hit 100% SQLite evaluation cache
        w51_refresh = await runner.run_sync(
            profile_id="test-pulse",
            iso_week="2026-W51",
            now=W51_NOW,
        )
        assert w51_refresh.ranking.cache_hits == 1
        assert len(w51_refresh.ranking.new_evaluations) == 0

        # Week 52 sync suppresses W51's URL and publishes only the new W52 story
        current_rss["xml"] = rss_w52
        w52_summary = await runner.run_sync(
            profile_id="test-pulse",
            iso_week="2026-W52",
            now=W52_NOW,
        )
        assert [e.url for e in w52_summary.ranking.briefing.entries] == [
            "https://vendor.example.com/agent-sandboxes"
        ]

    # Verify exported pulse.json contains both W52 and W51 in reverse chronological order
    exported = json.loads(settings.pulse_export_path.read_text(encoding="utf-8"))
    assert len(exported["profiles"]) == 1
    assert [w["iso_week"] for w in exported["profiles"][0]["weeks"]] == ["2026-W52", "2026-W51"]


def test_cli_profiles_export_and_digest_commands(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    profiles_dir = tmp_path / "profiles"
    _write_test_profile(profiles_dir)
    db_path = tmp_path / "data" / "pulse.db"
    export_path = tmp_path / "out" / "pulse.json"
    reports_dir = tmp_path / "reports"

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PULSE_DB_PATH", str(db_path))
    monkeypatch.setenv("PULSE_PROFILES_DIR", str(profiles_dir))
    monkeypatch.setenv("PULSE_EXPORT_PATH", str(export_path))
    monkeypatch.setenv("PULSE_REPORTS_DIR", str(reports_dir))
    monkeypatch.setenv("PULSE_DEFAULT_PROFILE", "test-pulse")

    runner = CliRunner()

    # 1. `pulse profiles` validates test profile cleanly
    res_profiles = runner.invoke(main, ["profiles"])
    assert res_profiles.exit_code == 0
    assert "test-pulse" in res_profiles.output

    # 2. `pulse digest` fails cleanly when no briefings exist yet
    res_missing = runner.invoke(main, ["digest", "--profile", "test-pulse"])
    assert res_missing.exit_code != 0
    assert "Run `pulse sync` first" in res_missing.output

    # 3. Seed a briefing in SQLite and verify `pulse export` + `pulse digest`
    from pulse.core.models import BriefingEntry, WeeklyBriefing

    with PulseRepository(db_path) as repo:
        repo.save_weekly_briefing(
            WeeklyBriefing(
                profile_id="test-pulse",
                profile_name="Test AI SDLC Pulse",
                iso_week="2026-W52",
                window_start=W51_NOW,
                window_end=W52_NOW,
                generated_at=W52_NOW,
                total_ingested=10,
                total_passed_sieve=5,
                total_clusters=2,
                entries=[
                    BriefingEntry(
                        rank=1,
                        story_id="s1",
                        headline="CLI Export Verified",
                        summary="Verified offline CLI export.",
                        why_it_matters="Ensures zero-network regeneration.",
                        category="Coding Agents",
                        substance_score=0.9,
                        outlet_count=2,
                        primary_source="Vendor Blog",
                        is_official_vendor=True,
                        url="https://vendor.example.com/cli-verified",
                        published_at=W52_NOW,
                    )
                ],
            )
        )

    res_export = runner.invoke(main, ["export"])
    assert res_export.exit_code == 0
    assert export_path.is_file()

    res_digest = runner.invoke(main, ["digest", "--profile", "test-pulse"])
    assert res_digest.exit_code == 0
    digest_file = reports_dir / "test-pulse-2026-W52.md"
    assert digest_file.is_file()
    assert "CLI Export Verified" in digest_file.read_text(encoding="utf-8")
