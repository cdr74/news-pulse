"""End-to-end 3-stage pipeline runner with dynamic lookback and multi-week ISO bucketing."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from pulse.core.config import PulseSettings
from pulse.core.models import (
    LLMProviderName,
    ProfileSyncState,
    SieveResult,
    StoryCluster,
    SyncMode,
    TopicProfile,
    compute_eval_cache_key,
    extract_prior_memory,
    iso_week_bounds,
    iso_week_from_datetime,
    iter_iso_weeks,
    validate_iso_week,
)
from pulse.core.profiles import load_profile
from pulse.db.repository import PulseRepository
from pulse.ingestion.base import IngestionBatch
from pulse.ingestion.orchestrator import IngestionOrchestrator
from pulse.pipeline.deduplicator import EventDeduplicator
from pulse.pipeline.ranker import EditorialRanker, RankingResult
from pulse.pipeline.sieve import AntiFluffSieve
from pulse.presentation.exporter import export_pulse_bundle
from pulse.presentation.markdown import write_markdown_digest
from pulse.providers.base import LLMProvider
from pulse.providers.factory import create_provider

SYNC_OVERLAP_HOURS: int = 2
MAX_DYNAMIC_LOOKBACK_DAYS: int = 30
MAX_INIT_LOOKBACK_DAYS: int = 90


class SyncStateError(Exception):
    """Raised when ``pulse sync`` is invoked before a profile has been initialized."""


@dataclass(frozen=True, slots=True)
class WeekRunResult:
    """Pipeline outcome for a single ISO week created or updated during a run."""

    iso_week: str
    window_start: datetime
    window_end: datetime
    sieve_results: list[SieveResult]
    clusters: list[StoryCluster]
    ranking: RankingResult
    digest_path: Path | None = None


@dataclass(frozen=True, slots=True)
class SyncRunSummary:
    """Complete structured outcome of an end-to-end ``pulse init`` or ``pulse sync`` run."""

    profile: TopicProfile
    mode: SyncMode
    iso_week: str
    window_start: datetime
    window_end: datetime
    ingestion: IngestionBatch
    sieve_results: list[SieveResult]
    clusters: list[StoryCluster]
    ranking: RankingResult
    weeks: list[WeekRunResult] = field(default_factory=list)
    export_path: Path | None = None
    digest_path: Path | None = None
    digest_paths: list[Path] = field(default_factory=list)
    purged_reports: list[Path] = field(default_factory=list)


class PulsePipelineRunner:
    """Executes Ingest -> Stage 1 Sieve -> Stage 2 Dedup -> Stage 3 Rank -> Persist -> Export."""

    def __init__(
        self,
        settings: PulseSettings,
        *,
        provider: LLMProvider | None = None,
        orchestrator: IngestionOrchestrator | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._provider = provider
        self._orchestrator = orchestrator
        self._client = client

    async def run_init(
        self,
        *,
        profile_id: str | None = None,
        days: int | None = None,
        since: datetime | None = None,
        provider_override: LLMProviderName | None = None,
        auto_export: bool = True,
        enable_curation: bool = True,
        now: datetime | None = None,
    ) -> SyncRunSummary:
        """Sweep existing profile data and execute an initial multi-week load."""
        target_profile_id = profile_id or self._settings.pulse_default_profile
        profile = load_profile(target_profile_id, self._settings.pulse_profiles_dir)
        run_now = (now or datetime.now(tz=UTC)).astimezone(UTC)

        if since is not None:
            ingest_since = since.astimezone(UTC)
            if ingest_since > run_now:
                raise ValueError("--since date must not be in the future")
        else:
            effective_days = days if days is not None else profile.lookback_days
            if effective_days < 1 or effective_days > MAX_INIT_LOOKBACK_DAYS:
                raise ValueError(
                    f"Initial lookback days must be between 1 and {MAX_INIT_LOOKBACK_DAYS}, "
                    f"got {effective_days}"
                )
            ingest_since = run_now - timedelta(days=effective_days)

        # Sweep existing DB rows and report markdown files strictly for this profile
        purged_reports: list[Path] = []
        with PulseRepository(self._settings.pulse_db_path) as repo:
            repo.purge_profile(profile.id)

        if self._settings.pulse_reports_dir.is_dir():
            for report_file in sorted(self._settings.pulse_reports_dir.glob(f"{profile.id}-*.md")):
                if report_file.is_file():
                    report_file.unlink()
                    purged_reports.append(report_file)

        return await self._execute_window(
            profile=profile,
            mode="init",
            ingest_since=ingest_since,
            run_now=run_now,
            explicit_iso_week=None,
            provider_override=provider_override,
            force_reval=True,
            auto_export=auto_export,
            enable_curation=enable_curation,
            purged_reports=purged_reports,
        )

    async def run_sync(
        self,
        *,
        profile_id: str | None = None,
        days: int | None = None,
        since: datetime | None = None,
        iso_week: str | None = None,
        provider_override: LLMProviderName | None = None,
        force_reval: bool = False,
        auto_export: bool = True,
        enable_curation: bool = True,
        now: datetime | None = None,
    ) -> SyncRunSummary:
        """Execute an incremental sync continuing dynamically from the last sync cursor."""
        target_profile_id = profile_id or self._settings.pulse_default_profile
        profile = load_profile(target_profile_id, self._settings.pulse_profiles_dir)
        run_now = (now or datetime.now(tz=UTC)).astimezone(UTC)

        explicit_week = validate_iso_week(iso_week) if iso_week is not None else None

        if since is not None:
            ingest_since = since.astimezone(UTC)
            if ingest_since > run_now:
                raise ValueError("--since date must not be in the future")
        elif days is not None:
            if days < 1 or days > MAX_INIT_LOOKBACK_DAYS:
                raise ValueError(
                    f"Lookback days must be between 1 and {MAX_INIT_LOOKBACK_DAYS}, got {days}"
                )
            ingest_since = run_now - timedelta(days=days)
        elif explicit_week is not None:
            ingest_since = run_now - timedelta(days=profile.lookback_days)
        else:
            with PulseRepository(self._settings.pulse_db_path) as repo:
                state = repo.get_profile_sync_state(profile.id)
            if state is None:
                raise SyncStateError(
                    f"Profile {profile.id!r} has not been initialized yet. "
                    f"Run `uv run pulse init --profile {profile.id}` first."
                )
            raw_since = state.last_sync_at - timedelta(hours=SYNC_OVERLAP_HOURS)
            floor_since = run_now - timedelta(days=MAX_DYNAMIC_LOOKBACK_DAYS)
            ingest_since = min(run_now, max(raw_since, floor_since))

        return await self._execute_window(
            profile=profile,
            mode="sync",
            ingest_since=ingest_since,
            run_now=run_now,
            explicit_iso_week=explicit_week,
            provider_override=provider_override,
            force_reval=force_reval,
            auto_export=auto_export,
            enable_curation=enable_curation,
            purged_reports=[],
        )

    async def _execute_window(
        self,
        *,
        profile: TopicProfile,
        mode: SyncMode,
        ingest_since: datetime,
        run_now: datetime,
        explicit_iso_week: str | None,
        provider_override: LLMProviderName | None,
        force_reval: bool,
        auto_export: bool,
        enable_curation: bool,
        purged_reports: list[Path],
    ) -> SyncRunSummary:
        github_token = (
            self._settings.github_token.get_secret_value()
            if self._settings.github_token is not None
            else None
        )
        orchestrator = self._orchestrator or IngestionOrchestrator(github_token=github_token)
        active_provider = self._provider or create_provider(
            self._settings, provider_override=provider_override
        )

        # 1. Multi-channel async ingestion across [ingest_since .. run_now]
        ingestion = await orchestrator.ingest_profile(
            profile,
            since=ingest_since,
            now=run_now,
            client=self._client,
        )

        spanned_weeks = (
            [explicit_iso_week]
            if explicit_iso_week is not None
            else iter_iso_weeks(ingest_since, run_now)
        )
        latest_week = spanned_weeks[-1]

        week_results: list[WeekRunResult] = []
        digest_paths: list[Path] = []
        export_path: Path | None = None

        with PulseRepository(self._settings.pulse_db_path) as repo:
            repo.upsert_raw_items(ingestion.items)
            for watermark in ingestion.watermarks:
                repo.upsert_watermark(watermark)

            sieve = AntiFluffSieve(profile)
            deduper = EventDeduplicator(max_day_gap=profile.lookback_days)
            ranker = EditorialRanker(
                active_provider,
                max_concurrency=self._settings.pulse_llm_max_concurrency,
                enable_curation_pass=enable_curation,
            )

            # 2. Process each spanned ISO week chronologically (oldest -> newest)
            for target_week in spanned_weeks:
                if explicit_iso_week is not None:
                    query_start = ingest_since
                    query_end = run_now
                else:
                    week_mon, week_sun = iso_week_bounds(target_week)
                    query_start = week_mon
                    query_end = min(run_now, week_sun)

                week_items = repo.list_raw_items(profile.id, since=query_start, until=query_end)
                # Skip empty historical weeks; always record the latest/target week
                if not week_items and target_week != latest_week:
                    continue

                if explicit_iso_week is not None:
                    eff_start = ingest_since
                    eff_end = run_now
                else:
                    week_mon, week_sun = iso_week_bounds(target_week)
                    eff_start = max(week_mon, ingest_since)
                    eff_end = min(run_now, week_sun)
                    existing_briefing = repo.get_weekly_briefing(profile.id, target_week)
                    if existing_briefing is not None:
                        eff_start = min(existing_briefing.window_start, eff_start)

                sieve_results = sieve.evaluate_batch(week_items)
                repo.save_sieve_results(sieve_results)
                passed_ids = {res.item_id for res in sieve_results if res.passed}
                passed_items = [item for item in week_items if item.id in passed_ids]

                prior_urls = repo.get_prior_published_urls(profile.id, before_iso_week=target_week)
                recent_briefings = repo.list_recent_briefings(
                    profile.id, before_iso_week=target_week, limit_weeks=4
                )
                prior_memory = extract_prior_memory(recent_briefings)

                clusters = deduper.deduplicate(
                    passed_items,
                    profile_id=profile.id,
                    iso_week=target_week,
                    prior_published_urls=prior_urls,
                )
                repo.upsert_story_clusters(clusters, updated_at=run_now)

                effective_cache_key = compute_eval_cache_key(profile.rubric_hash(), prior_memory)
                cached_evals = repo.get_evaluations_for_week(
                    profile.id, target_week, effective_cache_key
                )
                ranking = await ranker.rank_week(
                    profile=profile,
                    iso_week=target_week,
                    clusters=clusters,
                    window_start=eff_start,
                    window_end=eff_end,
                    total_ingested=len(week_items),
                    total_passed_sieve=len(passed_items),
                    prior_memory=prior_memory,
                    cached_evaluations=cached_evals,
                    force_reval=force_reval,
                    now=run_now,
                )

                for evaluation in ranking.new_evaluations:
                    repo.upsert_evaluation(evaluation)
                repo.save_weekly_briefing(ranking.briefing)

                digest_file: Path | None = None
                if auto_export:
                    target_digest = (
                        self._settings.pulse_reports_dir / f"{profile.id}-{target_week}.md"
                    )
                    digest_file = write_markdown_digest(ranking.briefing, target_digest)
                    digest_paths.append(digest_file)

                week_results.append(
                    WeekRunResult(
                        iso_week=target_week,
                        window_start=eff_start,
                        window_end=eff_end,
                        sieve_results=sieve_results,
                        clusters=clusters,
                        ranking=ranking,
                        digest_path=digest_file,
                    )
                )

            # 3. Persist authoritative profile sync cursor
            repo.upsert_profile_sync_state(
                ProfileSyncState(
                    profile_id=profile.id,
                    last_sync_at=run_now,
                    last_iso_week=iso_week_from_datetime(run_now),
                    last_mode=mode,
                    updated_at=run_now,
                )
            )

            # 4. Export full multi-week archive to pulse.json
            if auto_export:
                export_path = export_pulse_bundle(
                    repo,
                    self._settings.pulse_profiles_dir,
                    self._settings.pulse_export_path,
                    generated_at=run_now,
                )

        primary = week_results[-1]
        return SyncRunSummary(
            profile=profile,
            mode=mode,
            iso_week=primary.iso_week,
            window_start=ingest_since,
            window_end=run_now,
            ingestion=ingestion,
            sieve_results=primary.sieve_results,
            clusters=primary.clusters,
            ranking=primary.ranking,
            weeks=week_results,
            export_path=export_path,
            digest_path=primary.digest_path,
            digest_paths=digest_paths,
            purged_reports=purged_reports,
        )
