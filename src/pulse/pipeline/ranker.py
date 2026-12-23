"""Stage 3 editorial substance ranker, 4-week novelty gate, and Editor-in-Chief pass."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pulse.core.models import (
    BriefingEntry,
    EditorialEvaluation,
    PriorBriefingItem,
    RelatedLink,
    StoryCluster,
    TopicProfile,
    WeeklyBriefing,
    compute_eval_cache_key,
)
from pulse.providers.base import (
    EditorialLLMOutput,
    LLMProvider,
    ShortlistCandidate,
    normalize_category,
)

MIN_CONCRETENESS_SCORE: float = 0.35
MIN_MATERIAL_UPDATE_NOVELTY: float = 0.55
DEFAULT_MAX_CLUSTERS_TO_RANK: int = 30
SOURCE_DAMPENING_THRESHOLD: int = 2
SOURCE_DAMPENING_STEP: float = 0.06
CATEGORY_DAMPENING_THRESHOLD: int = 3
CATEGORY_DAMPENING_STEP: float = 0.04


@dataclass(frozen=True, slots=True)
class RankingResult:
    """Output bundle emitted by Stage 3 ``EditorialRanker``."""

    briefing: WeeklyBriefing
    effective_cache_key: str
    new_evaluations: list[EditorialEvaluation] = field(default_factory=list)
    cache_hits: int = 0
    failed_story_ids: list[str] = field(default_factory=list)
    sample_evaluation_error: str | None = None
    curation_merges_applied: int = 0
    curation_drops_applied: int = 0
    curation_error: str | None = None


@dataclass(slots=True)
class _WorkingCandidate:
    cluster: StoryCluster
    evaluation: EditorialEvaluation


def compute_composite_score(
    output: EditorialLLMOutput,
    cluster: StoryCluster,
) -> float:
    """Compute final substance score blending LLM rubric scores with corroboration signals."""
    base = (
        0.40 * output.concreteness_score + 0.40 * output.impact_score + 0.20 * output.novelty_score
    )
    corroboration_boost = min(0.08, 0.04 * math.log2(max(1, cluster.outlet_count)))
    community_boost = min(0.04, 0.015 * math.log10(max(0, cluster.community_points) + 1))
    return round(min(1.0, max(0.0, base + corroboration_boost + community_boost)), 4)


def _pre_score_cluster(cluster: StoryCluster, window_end: datetime, lookback_days: int) -> float:
    age_seconds = max(0.0, (window_end - cluster.published_at).total_seconds())
    window_seconds = max(1.0, float(lookback_days * 86400))
    recency = max(0.0, min(1.0, 1.0 - (age_seconds / window_seconds)))
    official = 1.0 if cluster.is_official_vendor else 0.0
    outlet = min(1.0, math.log2(cluster.outlet_count + 1) / 3.0)
    community = min(1.0, math.log10(cluster.community_points + 1) / 3.0)
    return 0.35 * official + 0.30 * outlet + 0.20 * community + 0.15 * recency


def _passes_novelty_and_fluff_gate(evaluation: EditorialEvaluation) -> bool:
    if evaluation.is_fluff:
        return False
    if evaluation.event_status == "rehash_or_commentary":
        return False
    if evaluation.concreteness_score < MIN_CONCRETENESS_SCORE:
        return False
    if (
        evaluation.event_status == "material_update"
        and evaluation.novelty_score < MIN_MATERIAL_UPDATE_NOVELTY
    ):
        return False
    return True


class EditorialRanker:
    """Orchestrates Layer 2 per-story LLM evaluation and Layer 3 Editor-in-Chief curation."""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        max_concurrency: int = 4,
        max_clusters_to_rank: int = DEFAULT_MAX_CLUSTERS_TO_RANK,
        enable_curation_pass: bool = True,
    ) -> None:
        self._provider = provider
        self._max_concurrency = max(1, max_concurrency)
        self._max_clusters_to_rank = max(1, max_clusters_to_rank)
        self._enable_curation_pass = enable_curation_pass

    async def rank_week(
        self,
        *,
        profile: TopicProfile,
        iso_week: str,
        clusters: Sequence[StoryCluster],
        window_start: datetime,
        window_end: datetime,
        total_ingested: int,
        total_passed_sieve: int,
        prior_memory: Sequence[PriorBriefingItem] = (),
        cached_evaluations: Mapping[str, EditorialEvaluation] | None = None,
        force_reval: bool = False,
        now: datetime | None = None,
    ) -> RankingResult:
        """Evaluate, curate, and rank ``clusters`` into a Top-N ``WeeklyBriefing``."""
        run_now = (now or datetime.now(tz=UTC)).astimezone(UTC)
        effective_cache_key = compute_eval_cache_key(profile.rubric_hash(), prior_memory)

        if not clusters:
            empty_briefing = WeeklyBriefing(
                profile_id=profile.id,
                profile_name=profile.name,
                iso_week=iso_week,
                window_start=window_start,
                window_end=window_end,
                generated_at=run_now,
                total_ingested=total_ingested,
                total_passed_sieve=total_passed_sieve,
                total_clusters=0,
                entries=[],
            )
            return RankingResult(
                briefing=empty_briefing,
                effective_cache_key=effective_cache_key,
            )

        # 1. Pre-ranking candidate cap
        ordered_candidates = sorted(
            clusters,
            key=lambda c: (
                _pre_score_cluster(c, window_end, profile.lookback_days),
                c.published_at,
                c.id,
            ),
            reverse=True,
        )[: self._max_clusters_to_rank]

        # 2. Layer 2: Cached lookup + bounded concurrent per-story LLM evaluation
        cache_map = cached_evaluations or {}
        evaluations_by_id: dict[str, EditorialEvaluation] = {}
        new_evaluations: list[EditorialEvaluation] = []
        failed_story_ids: list[str] = []
        sample_eval_error: str | None = None
        to_evaluate: list[StoryCluster] = []
        cache_hits = 0

        for cluster in ordered_candidates:
            cached = None if force_reval else cache_map.get(cluster.id)
            if cached is not None and cached.rubric_hash == effective_cache_key:
                evaluations_by_id[cluster.id] = cached
                cache_hits += 1
            else:
                to_evaluate.append(cluster)

        if to_evaluate:
            semaphore = asyncio.Semaphore(self._max_concurrency)

            async def _eval_one(
                cluster: StoryCluster,
            ) -> tuple[str, EditorialEvaluation | None, str | None]:
                async with semaphore:
                    try:
                        output = await self._provider.evaluate_story(
                            cluster=cluster,
                            profile=profile,
                            prior_memory=prior_memory,
                        )
                    except Exception as exc:
                        return cluster.id, None, str(exc)

                normalized_category = normalize_category(output.category, profile.categories)
                composite = compute_composite_score(output, cluster)
                evaluation = EditorialEvaluation(
                    story_id=cluster.id,
                    rubric_hash=effective_cache_key,
                    provider_name=self._provider.provider_name,
                    model_name=self._provider.model_name,
                    headline=output.headline.strip(),
                    summary=output.summary.strip(),
                    why_it_matters=output.why_it_matters.strip(),
                    category=normalized_category,
                    event_status=output.event_status,
                    related_prior_week=output.related_prior_week,
                    concreteness_score=output.concreteness_score,
                    impact_score=output.impact_score,
                    novelty_score=output.novelty_score,
                    composite_score=composite,
                    is_fluff=output.is_fluff,
                    evaluated_at=run_now,
                )
                return cluster.id, evaluation, None

            results = await asyncio.gather(*(_eval_one(cluster) for cluster in to_evaluate))
            for story_id, evaluation, error_text in results:
                if evaluation is None:
                    failed_story_ids.append(story_id)
                    if sample_eval_error is None and error_text:
                        sample_eval_error = error_text
                else:
                    evaluations_by_id[story_id] = evaluation
                    new_evaluations.append(evaluation)

        # 3. Novelty & Fluff Gate
        working: dict[str, _WorkingCandidate] = {}
        for cluster in ordered_candidates:
            evaluation = evaluations_by_id.get(cluster.id)
            if evaluation is None:
                continue
            if _passes_novelty_and_fluff_gate(evaluation):
                working[cluster.id] = _WorkingCandidate(cluster=cluster, evaluation=evaluation)

        # 4. Layer 3: Single Editor-in-Chief semantic dedup & residual rehash sweep
        curation_merges = 0
        curation_drops = 0
        curation_error: str | None = None

        if self._enable_curation_pass and (len(working) > 1 or (working and prior_memory)):
            shortlist_limit = min(20, max(profile.top_n * 2, 16))
            ranked_working = sorted(
                working.values(),
                key=lambda item: (
                    item.evaluation.composite_score,
                    item.cluster.published_at,
                    item.cluster.id,
                ),
                reverse=True,
            )[:shortlist_limit]

            shortlist_payload = [
                ShortlistCandidate(
                    story_id=item.cluster.id,
                    headline=item.evaluation.headline,
                    summary=item.evaluation.summary,
                    primary_source=item.cluster.primary_source_name,
                    is_official_vendor=item.cluster.is_official_vendor,
                    url=item.cluster.canonical_url,
                    category=item.evaluation.category,
                    composite_score=item.evaluation.composite_score,
                )
                for item in ranked_working
            ]
            shortlist_ids = {cand.story_id for cand in shortlist_payload}

            try:
                curation = await self._provider.curate_shortlist(
                    candidates=shortlist_payload,
                    profile=profile,
                    prior_memory=prior_memory,
                )
            except Exception as exc:
                curation_error = str(exc)
            else:
                curation_merges = self._apply_merges(working, shortlist_ids, curation.merges)
                curation_drops = self._apply_drops(working, shortlist_ids, curation.drops)

        # 5. Greedy Top-N selection with soft source & category diversity dampening
        selected_candidates = self._select_diverse_top_n(list(working.values()), profile.top_n)
        entries = [
            BriefingEntry(
                rank=idx,
                story_id=item.cluster.id,
                headline=item.evaluation.headline,
                summary=item.evaluation.summary,
                why_it_matters=item.evaluation.why_it_matters,
                category=item.evaluation.category,
                substance_score=item.evaluation.composite_score,
                outlet_count=item.cluster.outlet_count,
                primary_source=item.cluster.primary_source_name,
                is_official_vendor=item.cluster.is_official_vendor,
                url=item.cluster.canonical_url,
                related_links=item.cluster.related_links,
                published_at=item.cluster.published_at,
            )
            for idx, item in enumerate(selected_candidates, start=1)
        ]

        briefing = WeeklyBriefing(
            profile_id=profile.id,
            profile_name=profile.name,
            iso_week=iso_week,
            window_start=window_start,
            window_end=window_end,
            generated_at=run_now,
            total_ingested=total_ingested,
            total_passed_sieve=total_passed_sieve,
            total_clusters=len(clusters),
            entries=entries,
        )
        return RankingResult(
            briefing=briefing,
            effective_cache_key=effective_cache_key,
            new_evaluations=new_evaluations,
            cache_hits=cache_hits,
            failed_story_ids=failed_story_ids,
            sample_evaluation_error=sample_eval_error,
            curation_merges_applied=curation_merges,
            curation_drops_applied=curation_drops,
            curation_error=curation_error,
        )

    @staticmethod
    def _apply_merges(
        working: dict[str, _WorkingCandidate],
        shortlist_ids: set[str],
        merges: Sequence[object],
    ) -> int:
        from pulse.providers.base import StoryMergeDirective

        applied = 0
        for directive in merges:
            if not isinstance(directive, StoryMergeDirective):
                continue
            if (
                directive.keep_story_id not in shortlist_ids
                or directive.keep_story_id not in working
            ):
                continue

            valid_merge_ids = [
                mid
                for mid in directive.merge_story_ids
                if mid != directive.keep_story_id and mid in shortlist_ids and mid in working
            ]
            if not valid_merge_ids:
                continue

            group_ids = [directive.keep_story_id, *valid_merge_ids]
            # Promote official vendor story as keeper if one of the merged items is official
            keeper_id = directive.keep_story_id
            if not working[keeper_id].cluster.is_official_vendor:
                official_candidates = [
                    gid for gid in group_ids if working[gid].cluster.is_official_vendor
                ]
                if official_candidates:
                    official_candidates.sort(
                        key=lambda gid: (
                            working[gid].evaluation.composite_score,
                            working[gid].cluster.published_at,
                        ),
                        reverse=True,
                    )
                    keeper_id = official_candidates[0]

            keeper = working[keeper_id]
            other_ids = [gid for gid in group_ids if gid != keeper_id]

            seen_urls: set[str] = {keeper.cluster.canonical_url}
            merged_links: list[RelatedLink] = []
            for link in keeper.cluster.related_links:
                if link.url not in seen_urls:
                    seen_urls.add(link.url)
                    merged_links.append(link)

            total_outlets = keeper.cluster.outlet_count
            max_points = keeper.cluster.community_points
            max_comments = keeper.cluster.community_comments
            best_score = keeper.evaluation.composite_score

            for oid in other_ids:
                other = working.pop(oid)
                total_outlets += other.cluster.outlet_count
                max_points = max(max_points, other.cluster.community_points)
                max_comments = max(max_comments, other.cluster.community_comments)
                best_score = max(best_score, other.evaluation.composite_score)

                if other.cluster.canonical_url not in seen_urls:
                    seen_urls.add(other.cluster.canonical_url)
                    merged_links.append(
                        RelatedLink(
                            title=other.evaluation.headline,
                            url=other.cluster.canonical_url,
                            source_name=other.cluster.primary_source_name,
                        )
                    )
                for link in other.cluster.related_links:
                    if link.url not in seen_urls:
                        seen_urls.add(link.url)
                        merged_links.append(link)

            keeper.cluster = keeper.cluster.model_copy(
                update={
                    "related_links": merged_links,
                    "outlet_count": total_outlets,
                    "community_points": max_points,
                    "community_comments": max_comments,
                }
            )
            keeper.evaluation = keeper.evaluation.model_copy(
                update={"composite_score": round(min(1.0, best_score + 0.02), 4)}
            )
            applied += 1

        return applied

    @staticmethod
    def _apply_drops(
        working: dict[str, _WorkingCandidate],
        shortlist_ids: set[str],
        drops: Sequence[object],
    ) -> int:
        from pulse.providers.base import StoryDropDirective

        applied = 0
        for directive in drops:
            if not isinstance(directive, StoryDropDirective):
                continue
            if directive.story_id in shortlist_ids and directive.story_id in working:
                working.pop(directive.story_id)
                applied += 1
        return applied

    @staticmethod
    def _select_diverse_top_n(
        candidates: list[_WorkingCandidate],
        top_n: int,
    ) -> list[_WorkingCandidate]:
        remaining = list(candidates)
        selected: list[_WorkingCandidate] = []
        source_counts: dict[str, int] = {}
        category_counts: dict[str, int] = {}

        while remaining and len(selected) < top_n:
            best_idx = 0
            best_key: tuple[float, float, datetime, str] | None = None

            for idx, item in enumerate(remaining):
                src_count = source_counts.get(item.cluster.primary_source_id, 0)
                cat_count = category_counts.get(item.evaluation.category, 0)

                source_penalty = SOURCE_DAMPENING_STEP * max(
                    0, src_count - (SOURCE_DAMPENING_THRESHOLD - 1)
                )
                category_penalty = CATEGORY_DAMPENING_STEP * max(
                    0, cat_count - (CATEGORY_DAMPENING_THRESHOLD - 1)
                )
                effective = max(
                    0.0, item.evaluation.composite_score - source_penalty - category_penalty
                )
                key = (
                    effective,
                    item.evaluation.composite_score,
                    item.cluster.published_at,
                    item.cluster.id,
                )
                if best_key is None or key > best_key:
                    best_key = key
                    best_idx = idx

            chosen = remaining.pop(best_idx)
            selected.append(chosen)
            source_counts[chosen.cluster.primary_source_id] = (
                source_counts.get(chosen.cluster.primary_source_id, 0) + 1
            )
            category_counts[chosen.evaluation.category] = (
                category_counts.get(chosen.evaluation.category, 0) + 1
            )

        return selected
