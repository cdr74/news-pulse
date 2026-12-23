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
from pulse.pipeline.runner import PulsePipelineRunner, SyncRunSummary
from pulse.pipeline.sieve import SOFT_FLUFF_DROP_THRESHOLD, AntiFluffSieve

__all__ = [
    "AntiFluffSieve",
    "DEFAULT_MAX_CLUSTERS_TO_RANK",
    "EditorialRanker",
    "EventDeduplicator",
    "MIN_CONCRETENESS_SCORE",
    "MIN_MATERIAL_UPDATE_NOVELTY",
    "PulsePipelineRunner",
    "RankingResult",
    "SOFT_FLUFF_DROP_THRESHOLD",
    "SyncRunSummary",
    "compute_composite_score",
    "extract_outbound_urls",
]
