"""3-stage editorial pipeline components."""

from pulse.pipeline.deduplicator import EventDeduplicator, extract_outbound_urls
from pulse.pipeline.ranker import (
    DEFAULT_MAX_CLUSTERS_TO_RANK,
    MIN_CONCRETENESS_SCORE,
    MIN_MATERIAL_UPDATE_NOVELTY,
    EditorialRanker,
    RankingResult,
    compute_composite_score,
)
from pulse.pipeline.runner import (
    MAX_DYNAMIC_LOOKBACK_DAYS,
    MAX_INIT_LOOKBACK_DAYS,
    SYNC_OVERLAP_HOURS,
    PulsePipelineRunner,
    SyncRunSummary,
    SyncStateError,
    WeekRunResult,
)
from pulse.pipeline.sieve import SOFT_FLUFF_DROP_THRESHOLD, AntiFluffSieve

__all__ = [
    "AntiFluffSieve",
    "DEFAULT_MAX_CLUSTERS_TO_RANK",
    "EditorialRanker",
    "EventDeduplicator",
    "MAX_DYNAMIC_LOOKBACK_DAYS",
    "MAX_INIT_LOOKBACK_DAYS",
    "MIN_CONCRETENESS_SCORE",
    "MIN_MATERIAL_UPDATE_NOVELTY",
    "PulsePipelineRunner",
    "RankingResult",
    "SOFT_FLUFF_DROP_THRESHOLD",
    "SYNC_OVERLAP_HOURS",
    "SyncRunSummary",
    "SyncStateError",
    "WeekRunResult",
    "compute_composite_score",
    "extract_outbound_urls",
]
