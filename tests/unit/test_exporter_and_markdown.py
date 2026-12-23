"""Hermetic unit tests for pulse.json static exporter and Markdown digest renderer."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from pulse.core.models import BriefingEntry, RelatedLink, WeeklyBriefing
from pulse.db import PulseRepository
from pulse.presentation import (
    EXPORT_SCHEMA_VERSION,
    PulseExportBundle,
    export_pulse_bundle,
    render_markdown_digest,
    write_markdown_digest,
)


def _utc(year: int, month: int, day: int, hour: int = 12) -> datetime:
    return datetime(year, month, day, hour, 0, 0, tzinfo=UTC)


def _sample_briefing(
    *,
    profile_id: str = "ai-sdlc",
    profile_name: str = "AI SDLC Product Pulse",
    iso_week: str = "2026-W52",
    headline: str = "OpenAI Ships Codex CLI 2.0",
    empty: bool = False,
) -> WeeklyBriefing:
    entries = (
        []
        if empty
        else [
            BriefingEntry(
                rank=1,
                story_id=f"story-{profile_id}-{iso_week}",
                headline=headline,
                summary="OpenAI shipped Codex CLI 2.0 with local sandbox execution and MCP support.",
                why_it_matters="Enables safer deterministic agent workflows in CI pipelines.",
                category="Coding Agents & IDEs",
                substance_score=0.92,
                outlet_count=3,
                primary_source="OpenAI News",
                is_official_vendor=True,
                url=f"https://openai.com/news/{iso_week.lower()}",
                related_links=[
                    RelatedLink(
                        title="HN Discussion",
                        url="https://news.ycombinator.com/item?id=991001",
                        source_name="HackerNews",
                    )
                ],
                published_at=_utc(2026, 12, 22, 14),
            )
        ]
    )
    return WeeklyBriefing(
        profile_id=profile_id,
        profile_name=profile_name,
        iso_week=iso_week,
        window_start=_utc(2026, 12, 16, 0),
        window_end=_utc(2026, 12, 23, 0),
        generated_at=_utc(2026, 12, 23, 15),
        total_ingested=140,
        total_passed_sieve=55,
        total_clusters=24,
        entries=entries,
    )


def test_export_pulse_bundle_multi_profile_and_multi_week_ordering(tmp_path: Path) -> None:
    db_path = tmp_path / "pulse.db"
    export_path = tmp_path / "out" / "pulse.json"

    with PulseRepository(db_path) as repo:
        repo.save_weekly_briefing(_sample_briefing(iso_week="2026-W51", headline="W51 Launch"))
        repo.save_weekly_briefing(_sample_briefing(iso_week="2026-W52", headline="W52 Launch"))
        repo.save_weekly_briefing(
            _sample_briefing(
                profile_id="cloud-infra",
                profile_name="Cloud Infra Pulse",
                iso_week="2026-W52",
                headline="Kubernetes 1.35 GA",
            )
        )

        written = export_pulse_bundle(
            repo,
            Path("profiles"),
            export_path,
            generated_at=_utc(2026, 12, 23, 16),
        )

    assert written == export_path
    raw = json.loads(export_path.read_text(encoding="utf-8"))
    bundle = PulseExportBundle.model_validate(raw)

    assert bundle.schema_version == EXPORT_SCHEMA_VERSION
    assert bundle.generated_at == "2026-12-23T16:00:00Z"
    assert [p.id for p in bundle.profiles] == ["ai-sdlc", "cloud-infra"]

    ai_profile = bundle.profiles[0]
    assert [w.iso_week for w in ai_profile.weeks] == ["2026-W52", "2026-W51"]
    assert ai_profile.weeks[0].date_range == "2026-12-16 – 2026-12-23"
    assert ai_profile.weeks[0].entries[0].is_official_vendor is True
    assert ai_profile.weeks[0].entries[0].related_links[0].source_name == "HackerNews"


def test_markdown_digest_renderer_handles_populated_and_empty_briefings(tmp_path: Path) -> None:
    briefing = _sample_briefing()
    digest_path = tmp_path / "reports" / "ai-sdlc-2026-W52.md"
    write_markdown_digest(briefing, digest_path)

    content = digest_path.read_text(encoding="utf-8")
    assert "# AI SDLC Product Pulse — 2026-W52" in content
    assert "## 1. [OpenAI Ships Codex CLI 2.0](https://openai.com/news/2026-w52)" in content
    assert "*(Official)*" in content
    assert "> **Why it matters:** Enables safer deterministic agent workflows" in content
    assert "**Related coverage:**" in content
    assert "[HN Discussion](https://news.ycombinator.com/item?id=991001)" in content

    empty_md = render_markdown_digest(_sample_briefing(empty=True))
    assert "No qualifying high-substance stories" in empty_md
