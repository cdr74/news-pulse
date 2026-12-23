"""Multi-channel async news ingestion collectors and fault-isolated orchestrator."""

from pulse.ingestion.base import (
    USER_AGENT,
    BaseCollector,
    CollectorError,
    CollectorOutcome,
    FeedParseError,
    IngestionBatch,
    parse_feed_datetime,
    strip_html_to_text,
)
from pulse.ingestion.community import CommunityCollector
from pulse.ingestion.github_releases import GitHubReleasesCollector
from pulse.ingestion.orchestrator import IngestionOrchestrator
from pulse.ingestion.rss import RssAtomCollector

__all__ = [
    "USER_AGENT",
    "BaseCollector",
    "CollectorError",
    "CollectorOutcome",
    "CommunityCollector",
    "FeedParseError",
    "GitHubReleasesCollector",
    "IngestionBatch",
    "IngestionOrchestrator",
    "RssAtomCollector",
    "parse_feed_datetime",
    "strip_html_to_text",
]
