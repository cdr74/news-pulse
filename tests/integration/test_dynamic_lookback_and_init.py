"""Hermetic tests for dynamic lookback, multi-week ISO bucketing, same-week merge, and pulse init."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from click.testing import CliRunner

from pulse.core.config import PulseSettings
from pulse.core.models import iso_week_bounds, iter_iso_weeks
from pulse.db import PulseRepository
from pulse.ingestion import IngestionOrchestrator
from pulse.pipeline import PulsePipelineRunner, SyncStateError
from pulse.presentation.cli import main
from pulse.providers import MockProvider


def _write_profile(profiles_dir: Path) -> None:
    profiles_dir.mkdir(parents=True, exist_ok=True)
    (profiles_dir / "test-pulse.yaml").write_text(
        """
version: "1.0"
id: "test-pulse"
name: "Test Dynamic Pulse"
description: "Dynamic lookback test profile"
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
relevance_rules:
  required_any_patterns:
    - '\\b(?:agent|copilot|eval|sandbox|codex)\\b'
fluff_rules:
  drop_patterns: []
editorial_rubric:
  audience: "Staff engineers"
  prioritize:
    - "Concrete product launches."
""",
        encoding="utf-8",
    )


def test_iso_week_bounds_and_iter_iso_weeks_across_year_boundary() -> None:
    start = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)  # W50
    end = datetime(2027, 1, 5, 12, 0, 0, tzinfo=UTC)  # 2027-W01 (2026 has 53 ISO weeks)
    assert iter_iso_weeks(start, end) == [
        "2026-W50",
        "2026-W51",
        "2026-W52",
        "2026-W53",
        "2027-W01",
    ]
    mon, sun = iso_week_bounds("2026-W52")
    assert mon == datetime(2026, 12, 21, 0, 0, 0, tzinfo=UTC)
    assert sun == datetime(2026, 12, 27, 23, 59, 59, tzinfo=UTC)


async def test_dynamic_sync_fails_before_init_and_init_backfills_multiple_weeks_chronologically(
    tmp_path: Path,
) -> None:
    profiles_dir = tmp_path / "profiles"
    _write_profile(profiles_dir)
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    stale_report = reports_dir / "test-pulse-2026-W40.md"
    stale_report.write_text("# Old stale report\n", encoding="utf-8")

    settings = PulseSettings(
        pulse_db_path=tmp_path / "data" / "pulse.db",
        pulse_profiles_dir=profiles_dir,
        pulse_reports_dir=reports_dir,
        pulse_export_path=tmp_path / "web" / "public" / "pulse.json",
        pulse_default_profile="test-pulse",
        pulse_llm_provider="mock",
    )

    rss_multi_week = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Vendor Ships Codex Agent v1</title>
        <link>https://vendor.example.com/codex-v1</link>
        <pubDate>Wed, 09 Dec 2026 14:00:00 +0000</pubDate>
        <description>W50 launch of Codex coding agent.</description>
      </item>
      <item>
        <title>Vendor Ships Copilot Eval Harness</title>
        <link>https://vendor.example.com/eval-harness</link>
        <pubDate>Wed, 16 Dec 2026 14:00:00 +0000</pubDate>
        <description>W51 deterministic eval runner for CI.</description>
      </item>
      <item>
        <title>Vendor Ships Agent Sandbox Micro-VMs</title>
        <link>https://vendor.example.com/agent-sandboxes</link>
        <pubDate>Tue, 22 Dec 2026 10:00:00 +0000</pubDate>
        <description>W52 isolated security sandboxes for coding agents.</description>
      </item>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, text=rss_multi_week)

    now_w52_tue = datetime(2026, 12, 22, 16, 0, 0, tzinfo=UTC)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = PulsePipelineRunner(
            settings,
            provider=MockProvider(),
            orchestrator=IngestionOrchestrator(backoff_seconds=0.0),
            client=client,
        )

        # 1. `run_sync` without prior init must fail fast with SyncStateError
        with pytest.raises(SyncStateError, match="pulse init"):
            await runner.run_sync(profile_id="test-pulse", now=now_w52_tue)

        # 2. `run_init(days=15)` sweeps stale report and dynamically creates W50, W51, W52
        init_summary = await runner.run_init(
            profile_id="test-pulse",
            days=15,
            now=now_w52_tue,
        )

    assert not stale_report.exists()
    assert stale_report in init_summary.purged_reports
    assert [w.iso_week for w in init_summary.weeks] == ["2026-W50", "2026-W51", "2026-W52"]
    assert (reports_dir / "test-pulse-2026-W50.md").is_file()
    assert (reports_dir / "test-pulse-2026-W51.md").is_file()
    assert (reports_dir / "test-pulse-2026-W52.md").is_file()

    exported = json.loads(settings.pulse_export_path.read_text(encoding="utf-8"))
    assert [w["iso_week"] for w in exported["profiles"][0]["weeks"]] == [
        "2026-W52",
        "2026-W51",
        "2026-W50",
    ]


async def test_same_week_dynamic_sync_accumulates_into_current_week_with_cache_hits(
    tmp_path: Path,
) -> None:
    profiles_dir = tmp_path / "profiles"
    _write_profile(profiles_dir)

    settings = PulseSettings(
        pulse_db_path=tmp_path / "data" / "pulse.db",
        pulse_profiles_dir=profiles_dir,
        pulse_reports_dir=tmp_path / "reports",
        pulse_export_path=tmp_path / "web" / "public" / "pulse.json",
        pulse_default_profile="test-pulse",
        pulse_llm_provider="mock",
    )

    rss_mon = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Monday Copilot Launch</title>
        <link>https://vendor.example.com/mon-copilot</link>
        <pubDate>Mon, 21 Dec 2026 10:00:00 +0000</pubDate>
        <description>Monday coding agent launch.</description>
      </item>
    </channel></rss>"""

    rss_thu = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Thursday Agent Sandbox Release</title>
        <link>https://vendor.example.com/thu-sandbox</link>
        <pubDate>Thu, 24 Dec 2026 09:00:00 +0000</pubDate>
        <description>Thursday isolated sandbox agent release.</description>
      </item>
    </channel></rss>"""

    rss_next_week_and_after = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>W53 New Year Eval Engine</title>
        <link>https://vendor.example.com/w53-eval</link>
        <pubDate>Tue, 29 Dec 2026 11:00:00 +0000</pubDate>
        <description>W53 eval harness release.</description>
      </item>
      <item>
        <title>2027 W01 Codex Enterprise GA</title>
        <link>https://vendor.example.com/2027-w01-codex</link>
        <pubDate>Tue, 05 Jan 2027 11:00:00 +0000</pubDate>
        <description>2027-W01 codex launch.</description>
      </item>
    </channel></rss>"""

    feed_state = {"xml": rss_mon}

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, text=feed_state["xml"])

    mon_now = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
    thu_now = datetime(2026, 12, 24, 12, 0, 0, tzinfo=UTC)
    jan_now = datetime(2027, 1, 6, 12, 0, 0, tzinfo=UTC)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = PulsePipelineRunner(
            settings,
            provider=MockProvider(),
            orchestrator=IngestionOrchestrator(backoff_seconds=0.0),
            client=client,
        )

        # 1. Monday initial load (3d inside W52)
        mon_res = await runner.run_init(profile_id="test-pulse", days=1, now=mon_now)
        assert [w.iso_week for w in mon_res.weeks] == ["2026-W52"]
        assert [e.url for e in mon_res.ranking.briefing.entries] == [
            "https://vendor.example.com/mon-copilot"
        ]

        # 2. Thursday dynamic sync inside SAME ISO week (W52):
        #    Must start dynamically at mon_now - 2h, ADD Thursday's story into W52,
        #    KEEP Monday's story, and hit SQLite evaluation cache for Monday's story!
        feed_state["xml"] = rss_thu
        thu_res = await runner.run_sync(profile_id="test-pulse", now=thu_now)
        assert thu_res.window_start == datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
        assert [w.iso_week for w in thu_res.weeks] == ["2026-W52"]
        w52_urls = {e.url for e in thu_res.ranking.briefing.entries}
        assert w52_urls == {
            "https://vendor.example.com/mon-copilot",
            "https://vendor.example.com/thu-sandbox",
        }
        assert thu_res.ranking.cache_hits == 1
        assert len(thu_res.ranking.new_evaluations) == 1

        # 3. Sync after a 13-day break (Dec 24 -> Jan 6):
        #    Dynamically creates 2026-W53 AND 2027-W01 while preserving W52!
        feed_state["xml"] = rss_next_week_and_after
        jan_res = await runner.run_sync(profile_id="test-pulse", now=jan_now)
        assert "2026-W53" in [w.iso_week for w in jan_res.weeks]
        assert "2027-W01" in [w.iso_week for w in jan_res.weeks]

    with PulseRepository(settings.pulse_db_path) as repo:
        all_weeks = [b.iso_week for b in repo.list_weekly_briefings("test-pulse")]
        assert all_weeks == ["2027-W01", "2026-W53", "2026-W52"]


def test_cli_sync_fails_before_init_and_defaults_to_all_profiles(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pulse.core.models import ProfileSyncState
    from pulse.ingestion.base import IngestionBatch
    from pulse.pipeline.ranker import RankingResult
    from pulse.pipeline.runner import SyncRunSummary, WeekRunResult

    profiles_dir = tmp_path / "profiles"
    _write_profile(profiles_dir)
    # Write a second profile to prove all-profiles default
    (profiles_dir / "second-pulse.yaml").write_text(
        (profiles_dir / "test-pulse.yaml")
        .read_text(encoding="utf-8")
        .replace('id: "test-pulse"', 'id: "second-pulse"')
        .replace('name: "Test Dynamic Pulse"', 'name: "Second Dynamic Pulse"'),
        encoding="utf-8",
    )

    db_path = tmp_path / "data" / "pulse.db"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PULSE_DB_PATH", str(db_path))
    monkeypatch.setenv("PULSE_PROFILES_DIR", str(profiles_dir))
    monkeypatch.setenv("PULSE_EXPORT_PATH", str(tmp_path / "web" / "public" / "pulse.json"))
    monkeypatch.setenv("PULSE_REPORTS_DIR", str(tmp_path / "reports"))

    runner = CliRunner()

    # 1. `pulse sync` with no initialized profiles fails cleanly
    res_uninit = runner.invoke(main, ["sync", "--mock"])
    assert res_uninit.exit_code != 0
    assert "pulse init" in res_uninit.output

    # 2. `pulse init --days 7 --yes --mock` without --profile initializes BOTH profiles
    now = datetime(2026, 12, 24, 10, 0, 0, tzinfo=UTC)
    called_inits: list[str] = []
    called_syncs: list[str] = []

    from pulse.core.models import WeeklyBriefing
    from pulse.core.profiles import load_profile

    def _fake_summary(pid: str, mode: str) -> SyncRunSummary:
        prof = load_profile(pid, profiles_dir)
        briefing = WeeklyBriefing(
            profile_id=pid,
            profile_name=prof.name,
            iso_week="2026-W52",
            window_start=now,
            window_end=now,
            generated_at=now,
            total_ingested=0,
            total_passed_sieve=0,
            total_clusters=0,
            entries=[],
        )
        ranking = RankingResult(briefing=briefing, effective_cache_key="abc")
        week_res = WeekRunResult(
            iso_week="2026-W52",
            window_start=now,
            window_end=now,
            sieve_results=[],
            clusters=[],
            ranking=ranking,
        )
        return SyncRunSummary(
            profile=prof,
            mode="init" if mode == "init" else "sync",
            iso_week="2026-W52",
            window_start=now,
            window_end=now,
            ingestion=IngestionBatch(
                profile_id=pid, fetched_at=now, items=[], outcomes=[], watermarks=[]
            ),
            sieve_results=[],
            clusters=[],
            ranking=ranking,
            weeks=[week_res],
        )

    async def fake_run_init(self: PulsePipelineRunner, **kwargs: object) -> SyncRunSummary:
        del self
        pid = str(kwargs["profile_id"])
        called_inits.append(pid)
        return _fake_summary(pid, "init")

    async def fake_run_sync(self: PulsePipelineRunner, **kwargs: object) -> SyncRunSummary:
        del self
        pid = str(kwargs["profile_id"])
        called_syncs.append(pid)
        return _fake_summary(pid, "sync")

    monkeypatch.setattr(PulsePipelineRunner, "run_init", fake_run_init)
    monkeypatch.setattr(PulsePipelineRunner, "run_sync", fake_run_sync)

    res_init_all = runner.invoke(main, ["init", "--days", "7", "--yes", "--mock"])
    assert res_init_all.exit_code == 0, res_init_all.output
    assert called_inits == ["second-pulse", "test-pulse"]

    # 3. If only `test-pulse` has sync state, `pulse sync --mock` syncs it & warns on `second-pulse`
    with PulseRepository(db_path) as repo:
        repo.upsert_profile_sync_state(
            ProfileSyncState(
                profile_id="test-pulse",
                last_sync_at=now,
                last_iso_week="2026-W52",
                last_mode="init",
                updated_at=now,
            )
        )

    res_sync_all = runner.invoke(main, ["sync", "--mock"])
    assert res_sync_all.exit_code == 0, res_sync_all.output
    assert called_syncs == ["test-pulse"]
    assert "Skipped uninitialized profile(s)" in res_sync_all.output
    assert "second-pulse" in res_sync_all.output
