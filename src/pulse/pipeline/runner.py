"""End-to-end 3-stage pipeline runner coordinating ingestion, SQLite, ranking, and exports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from pulse.core.config import PulseSettings
from pulse.core.models import (
    LLMProviderName,
    SieveResult,
    StoryCluster,
    TopicProfile,
    compute_eval_cache_key,
    extract_prior_memory,
    iso_week_from_datetime,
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


@dataclass(frozen=True, slots=True)
class SyncRunSummary:
    """Complete structured outcome of an end-to-end ``pulse sync`` execution."""

    profile: TopicProfile
    iso_week: str
    window_start: datetime
    window_end: datetime
    ingestion: IngestionBatch
    sieve_results: list[SieveResult]
    clusters: list[StoryCluster]
    ranking: RankingResult
    export_path: Path | None = None
    digest_path: Path | None = None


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

    async def run_sync(
        self,
        *,
        profile_id: str | None = None,
        iso_week: str | None = None,
        provider_override: LLMProviderName | None = None,
        force_reval: bool = False,
        auto_export: bool = True,
        enable_curation: bool = True,
        now: datetime | None = None,
    ) -> SyncRunSummary:
        """Execute a complete weekly briefing sync for ``profile_id``."""
        target_profile_id = profile_id or self._settings.pulse_default_profile
        profile = load_profile(target_profile_id, self._settings.pulse_profiles_dir)

        run_now = (now or datetime.now(tz=UTC)).astimezone(UTC)
        target_week = (
            validate_iso_week(iso_week) if iso_week is not None else iso_week_from_datetime(run_now)
        )
        window_end = run_now
        window_start = run_now - timedelta(days=profile.lookback_days)

        github_token = (
            self._settings.github_token.get_secret_value()
            if self._settings.github_token is not None
            else None
        )
        orchestrator = self._orchestrator or IngestionOrchestrator(github_token=github_token)
        active_provider = self._provider or create_provider(
            self._settings, provider_override=provider_override
        )

        # 1. Multi-channel async ingestion
        ingestion = await orchestrator.ingest_profile(
            profile,
            since=window_start,
            now=run_now,
            client=self._client,
        )

        with PulseRepository(self._settings.pulse_db_path) as repo:
            # Persist raw items & per-source watermarks
            repo.upsert_raw_items(ingestion.items)
            for watermark in ingestion.watermarks:
                repo.upsert_watermark(watermark)

            # 2. Stage 1 deterministic anti-fluff & relevance sieve over rolling window
            window_items = repo.list_raw_items(profile.id, since=window_start, until=window_end)
            sieve = AntiFluffSieve(profile)
            sieve_results = sieve.evaluate_batch(window_items)
            repo.save_sieve_results(sieve_results)

            passed_ids = {res.item_id for res in sieve_results if res.passed}
            passed_items = [item for item in window_items if item.id in passed_ids]

            # 3. Load cross-week suppression URLs & 4-week novelty memory
            prior_urls = repo.get_prior_published_urls(profile.id, before_iso_week=target_week)
            recent_briefings = repo.list_recent_briefings(
                profile.id, before_iso_week=target_week, limit_weeks=4
            )
            prior_memory = extract_prior_memory(recent_briefings)

            # 4. Stage 2 (Layer 1) 7-day deterministic event deduplication
            deduper = EventDeduplicator(max_day_gap=profile.lookback_days)
            clusters = deduper.deduplicate(
                passed_items,
                profile_id=profile.id,
                iso_week=target_week,
                prior_published_urls=prior_urls,
            )
            repo.upsert_story_clusters(clusters, updated_at=run_now)

            # 5. Stage 3 (Layers 2 & 3) editorial ranking + Editor-in-Chief curation
            effective_cache_key = compute_eval_cache_key(profile.rubric_hash(), prior_memory)
            cached_evals = repo.get_evaluations_for_week(
                profile.id, target_week, effective_cache_key
            )
            ranker = EditorialRanker(
                active_provider,
                max_concurrency=self._settings.pulse_llm_max_concurrency,
                enable_curation_pass=enable_curation,
            )
            ranking = await ranker.rank_week(
                profile=profile,
                iso_week=target_week,
                clusters=clusters,
                window_start=window_start,
                window_end=window_end,
                total_ingested=len(window_items),
                total_passed_sieve=len(passed_items),
                prior_memory=prior_memory,
                cached_evaluations=cached_evals,
                force_reval=force_reval,
                now=run_now,
            )

            for evaluation in ranking.new_evaluations:
                repo.upsert_evaluation(evaluation)
            repo.save_weekly_briefing(ranking.briefing)

            export_path: Path | None = None
            digest_path: Path | None = None
            if auto_export:
                export_path = export_pulse_bundle(
                    repo,
                    self._settings.pulse_profiles_dir,
                    self._settings.pulse_export_path,
                    generated_at=run_now,
                )
                digest_file = self._settings.pulse_reports_dir / f"{profile.id}-{target_week}.md"
                digest_path = write_markdown_digest(ranking.briefing, digest_file)

        return SyncRunSummary(
            profile=profile,
            iso_week=target_week,
            window_start=window_start,
            window_end=window_end,
            ingestion=ingestion,
            sieve_results=sieve_results,
            clusters=clusters,
            ranking=ranking,
            export_path=export_path,
            digest_path=digest_path,
        )
