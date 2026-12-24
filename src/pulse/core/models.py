"""Pure Pydantic v2 domain models for News Pulse (zero DB/network imports)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from pulse.core.urls import canonicalize_url, compute_cluster_id, compute_item_id

SourceChannel = Literal["rss", "github_releases", "community"]
LLMProviderName = Literal["agy", "gemini", "openai_compat", "ollama", "mock"]
SyncStatus = Literal["ok", "error"]
SyncMode = Literal["init", "sync"]
EventStatus = Literal["new_event", "material_update", "rehash_or_commentary"]

_PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ISO_WEEK_RE = re.compile(r"^(\d{4})-W(0[1-9]|[1-4]\d|5[0-3])$")


def _ensure_utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Datetime values must be timezone-aware (UTC required)")
    return value.astimezone(UTC)


def validate_iso_week(value: str) -> str:
    """Validate an ISO-8601 week identifier (e.g. ``2026-W52``) against the calendar."""
    match = _ISO_WEEK_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"Invalid ISO week format {value!r}; expected 'YYYY-WXX'")
    year = int(match.group(1))
    week = int(match.group(2))
    try:
        date.fromisocalendar(year, week, 1)
    except ValueError as exc:
        raise ValueError(f"Invalid calendar ISO week {value!r}") from exc
    return f"{year:04d}-W{week:02d}"


def format_utc_iso(dt: datetime) -> str:
    """Format a UTC-aware datetime into lexicographically sortable ISO-8601 text."""
    normalized = _ensure_utc_datetime(dt)
    return normalized.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc_iso(value: str) -> datetime:
    """Parse an ISO-8601 UTC string back into a timezone-aware UTC datetime."""
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    parsed = datetime.fromisoformat(cleaned)
    return _ensure_utc_datetime(parsed)


def iso_week_from_datetime(dt: datetime) -> str:
    """Derive the UTC ISO week string (``YYYY-WXX``) from a timezone-aware datetime."""
    normalized = _ensure_utc_datetime(dt)
    iso = normalized.isocalendar()
    return f"{iso.year:04d}-W{iso.week:02d}"


def iso_week_bounds(iso_week: str) -> tuple[datetime, datetime]:
    """Return ``(Monday 00:00:00 UTC, Sunday 23:59:59 UTC)`` for a validated ISO week."""
    validated = validate_iso_week(iso_week)
    year_str, week_str = validated.split("-W")
    monday = date.fromisocalendar(int(year_str), int(week_str), 1)
    sunday = date.fromisocalendar(int(year_str), int(week_str), 7)
    start_dt = datetime(monday.year, monday.month, monday.day, 0, 0, 0, tzinfo=UTC)
    end_dt = datetime(sunday.year, sunday.month, sunday.day, 23, 59, 59, tzinfo=UTC)
    return start_dt, end_dt


def iter_iso_weeks(start: datetime, end: datetime) -> list[str]:
    """Return chronologically ordered unique UTC ISO weeks spanning ``[start, end]``."""
    start_utc = _ensure_utc_datetime(start)
    end_utc = _ensure_utc_datetime(end)
    if end_utc < start_utc:
        raise ValueError("end must be greater than or equal to start")

    weeks: list[str] = []
    seen: set[str] = set()
    cursor = date(start_utc.year, start_utc.month, start_utc.day)
    end_date = date(end_utc.year, end_utc.month, end_utc.day)
    while cursor <= end_date:
        iso = cursor.isocalendar()
        week_str = f"{iso.year:04d}-W{iso.week:02d}"
        if week_str not in seen:
            seen.add(week_str)
            weeks.append(week_str)
        cursor += timedelta(days=1)
    return weeks


UtcDatetime = Annotated[datetime, AfterValidator(_ensure_utc_datetime)]
IsoWeekStr = Annotated[str, AfterValidator(validate_iso_week)]


def _validate_regex_list(patterns: list[str]) -> list[str]:
    validated: list[str] = []
    for pattern in patterns:
        if not pattern.strip():
            raise ValueError("Regex pattern must not be empty")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"Invalid regex pattern {pattern!r}: {exc}") from exc
        validated.append(pattern)
    return validated


class SourceConfig(BaseModel):
    """Single ingestion source configured inside a Topic Profile."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = Field(min_length=1)
    channel: SourceChannel
    url: str
    is_official_vendor: bool = False
    authority_weight: float = Field(default=1.0, ge=0.1, le=3.0)
    enabled: bool = True
    query_params: dict[str, str | int | float | bool | list[str]] = Field(default_factory=dict)
    description: str = ""

    @field_validator("id")
    @classmethod
    def _validate_source_id(cls, value: str) -> str:
        if not _SOURCE_ID_RE.fullmatch(value):
            raise ValueError(f"Invalid source id {value!r}; must match {_SOURCE_ID_RE.pattern}")
        return value

    @field_validator("url")
    @classmethod
    def _validate_source_url(cls, value: str) -> str:
        # Validate HTTP(S) syntax without mutating source-specific query params
        canonicalize_url(value)
        return value.strip()


class RelevanceRules(BaseModel):
    """Word-boundary relevance anchors and negative title filters."""

    model_config = ConfigDict(extra="forbid")

    required_any_patterns: list[str] = Field(default_factory=list)
    required_all_patterns: list[str] = Field(default_factory=list)
    negative_title_patterns: list[str] = Field(default_factory=list)

    @field_validator("required_any_patterns", "required_all_patterns", "negative_title_patterns")
    @classmethod
    def _check_patterns(cls, patterns: list[str]) -> list[str]:
        return _validate_regex_list(patterns)


class FluffRules(BaseModel):
    """Deterministic anti-fluff drop patterns."""

    model_config = ConfigDict(extra="forbid")

    drop_patterns: list[str] = Field(default_factory=list)

    @field_validator("drop_patterns")
    @classmethod
    def _check_patterns(cls, patterns: list[str]) -> list[str]:
        return _validate_regex_list(patterns)


class EditorialRubric(BaseModel):
    """Subject-specific instructions guiding the Stage 3 LLM editorial ranker."""

    model_config = ConfigDict(extra="forbid")

    audience: str = Field(min_length=1)
    prioritize: list[str] = Field(min_length=1)
    deprioritize: list[str] = Field(default_factory=list)
    prompt_version: str = Field(default="1", min_length=1)

    @field_validator("prioritize", "deprioritize")
    @classmethod
    def _strip_non_empty(cls, items: list[str]) -> list[str]:
        cleaned = [item.strip() for item in items if item.strip()]
        if len(cleaned) != len(items):
            raise ValueError("Editorial rubric entries must be non-empty strings")
        return cleaned


class TopicProfile(BaseModel):
    """Declarative subject profile loaded from ``profiles/<id>.yaml``."""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1)
    id: str
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    top_n: int = Field(default=10, ge=1, le=50)
    lookback_days: int = Field(default=7, ge=1, le=30)
    categories: list[str] = Field(min_length=1)
    sources: list[SourceConfig] = Field(min_length=1)
    relevance_rules: RelevanceRules = Field(default_factory=RelevanceRules)
    fluff_rules: FluffRules = Field(default_factory=FluffRules)
    editorial_rubric: EditorialRubric

    @field_validator("id")
    @classmethod
    def _validate_profile_id(cls, value: str) -> str:
        if not _PROFILE_ID_RE.fullmatch(value):
            raise ValueError(f"Invalid profile id {value!r}; must match {_PROFILE_ID_RE.pattern}")
        return value

    @field_validator("categories")
    @classmethod
    def _validate_categories(cls, categories: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for category in categories:
            stripped = category.strip()
            if not stripped:
                raise ValueError("Category names must be non-empty")
            key = stripped.lower()
            if key in seen:
                raise ValueError(f"Duplicate category {stripped!r}")
            seen.add(key)
            cleaned.append(stripped)
        return cleaned

    @field_validator("sources")
    @classmethod
    def _validate_unique_sources(cls, sources: list[SourceConfig]) -> list[SourceConfig]:
        seen: set[str] = set()
        for source in sources:
            if source.id in seen:
                raise ValueError(f"Duplicate source id {source.id!r}")
            seen.add(source.id)
        return sources

    def enabled_sources(self) -> list[SourceConfig]:
        """Return only enabled sources in profile declaration order."""
        return [source for source in self.sources if source.enabled]

    def rubric_hash(self) -> str:
        """Compute a deterministic 16-char hash of categories and editorial rubric."""
        payload = {
            "categories": self.categories,
            "editorial_rubric": self.editorial_rubric.model_dump(mode="json"),
        }
        canonical_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()[:16]


class EngagementMetrics(BaseModel):
    """Normalized community engagement counters."""

    model_config = ConfigDict(extra="forbid")

    points: int = Field(default=0, ge=0)
    comments: int = Field(default=0, ge=0)


class RawNewsItem(BaseModel):
    """Normalized item emitted by an ingestion collector."""

    model_config = ConfigDict(extra="forbid")

    id: str = ""
    profile_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    source_name: str = Field(min_length=1)
    source_channel: SourceChannel
    is_official_vendor: bool = False
    authority_weight: float = Field(default=1.0, ge=0.1, le=3.0)
    canonical_url: str
    raw_url: str = ""
    title: str = Field(min_length=1)
    content_excerpt: str = ""
    published_at: UtcDatetime
    fetched_at: UtcDatetime
    engagement: EngagementMetrics = Field(default_factory=EngagementMetrics)

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Title must not be empty")
        return stripped

    @model_validator(mode="after")
    def _normalize_urls_and_id(self) -> RawNewsItem:
        original_raw = self.raw_url.strip() or self.canonical_url.strip()
        normalized = canonicalize_url(self.canonical_url)
        expected_id = compute_item_id(self.profile_id, normalized)

        self.canonical_url = normalized
        self.raw_url = original_raw
        if not self.id:
            self.id = expected_id
        elif self.id != expected_id:
            raise ValueError(
                f"RawNewsItem.id {self.id!r} does not match deterministic id {expected_id!r}"
            )
        return self


class SieveResult(BaseModel):
    """Deterministic Stage 1 anti-fluff & relevance evaluation output."""

    model_config = ConfigDict(extra="forbid")

    item_id: str = Field(min_length=1)
    passed: bool
    relevance_score: float = Field(ge=0.0, le=1.0)
    fluff_score: float = Field(ge=0.0, le=1.0)
    reasons: list[str] = Field(default_factory=list)


class RelatedLink(BaseModel):
    """Corroborating non-canonical article or community thread."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1)
    url: str
    source_name: str = Field(min_length=1)

    @field_validator("url")
    @classmethod
    def _normalize_url(cls, value: str) -> str:
        return canonicalize_url(value)


class StoryCluster(BaseModel):
    """Deduplicated real-world event scoped to a profile and ISO week."""

    model_config = ConfigDict(extra="forbid")

    id: str = ""
    profile_id: str = Field(min_length=1)
    iso_week: IsoWeekStr
    canonical_url: str
    canonical_title: str = Field(min_length=1)
    primary_source_id: str = Field(min_length=1)
    primary_source_name: str = Field(min_length=1)
    is_official_vendor: bool = False
    published_at: UtcDatetime
    member_item_ids: list[str] = Field(min_length=1)
    related_links: list[RelatedLink] = Field(default_factory=list)
    outlet_count: int = Field(default=1, ge=1)
    community_points: int = Field(default=0, ge=0)
    community_comments: int = Field(default=0, ge=0)
    combined_excerpt: str = ""

    @field_validator("member_item_ids")
    @classmethod
    def _validate_unique_members(cls, member_ids: list[str]) -> list[str]:
        if len(set(member_ids)) != len(member_ids):
            raise ValueError("member_item_ids must contain unique IDs")
        return member_ids

    @model_validator(mode="after")
    def _normalize_url_and_id(self) -> StoryCluster:
        normalized = canonicalize_url(self.canonical_url)
        expected_id = compute_cluster_id(self.profile_id, self.iso_week, normalized)
        self.canonical_url = normalized
        if not self.id:
            self.id = expected_id
        elif self.id != expected_id:
            raise ValueError(
                f"StoryCluster.id {self.id!r} does not match deterministic id {expected_id!r}"
            )
        return self


class EditorialEvaluation(BaseModel):
    """Structured Stage 3 LLM editorial assessment of a StoryCluster."""

    model_config = ConfigDict(extra="forbid")

    story_id: str = Field(min_length=1)
    rubric_hash: str = Field(min_length=1)
    provider_name: LLMProviderName
    model_name: str = ""
    headline: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    why_it_matters: str = Field(min_length=1)
    category: str = Field(min_length=1)
    event_status: EventStatus = "new_event"
    related_prior_week: IsoWeekStr | None = None
    concreteness_score: float = Field(ge=0.0, le=1.0)
    impact_score: float = Field(ge=0.0, le=1.0)
    novelty_score: float = Field(ge=0.0, le=1.0)
    composite_score: float = Field(ge=0.0, le=1.0)
    is_fluff: bool = False
    evaluated_at: UtcDatetime


class PriorBriefingItem(BaseModel):
    """Compact summary of a previously published story for 4-week novelty memory."""

    model_config = ConfigDict(extra="forbid")

    iso_week: IsoWeekStr
    story_id: str = Field(min_length=1)
    headline: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    url: str
    primary_source: str = Field(min_length=1)

    @field_validator("url")
    @classmethod
    def _normalize_url(cls, value: str) -> str:
        return canonicalize_url(value)


def compute_eval_cache_key(rubric_hash: str, prior_memory: Sequence[PriorBriefingItem]) -> str:
    """Derive a deterministic 16-char cache key combining profile rubric and prior memory."""
    memory_fingerprint = [
        [item.iso_week, item.story_id, item.url]
        for item in sorted(prior_memory, key=lambda entry: (entry.iso_week, entry.story_id))
    ]
    payload = {"rubric_hash": rubric_hash, "prior_memory": memory_fingerprint}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def extract_prior_memory(briefings: Sequence[WeeklyBriefing]) -> list[PriorBriefingItem]:
    """Flatten recent prior ``WeeklyBriefing`` objects into compact novelty-memory entries."""
    items: list[PriorBriefingItem] = []
    for briefing in briefings:
        for entry in briefing.entries:
            items.append(
                PriorBriefingItem(
                    iso_week=briefing.iso_week,
                    story_id=entry.story_id,
                    headline=entry.headline,
                    summary=entry.summary,
                    url=entry.url,
                    primary_source=entry.primary_source,
                )
            )
    return items


class BriefingEntry(BaseModel):
    """Single ranked card inside a published WeeklyBriefing."""

    model_config = ConfigDict(extra="forbid")

    rank: int = Field(ge=1)
    story_id: str = Field(min_length=1)
    headline: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    why_it_matters: str = Field(min_length=1)
    category: str = Field(min_length=1)
    substance_score: float = Field(ge=0.0, le=1.0)
    outlet_count: int = Field(ge=1)
    primary_source: str = Field(min_length=1)
    is_official_vendor: bool = False
    url: str
    related_links: list[RelatedLink] = Field(default_factory=list)
    published_at: UtcDatetime

    @field_validator("url")
    @classmethod
    def _normalize_url(cls, value: str) -> str:
        return canonicalize_url(value)


class WeeklyBriefing(BaseModel):
    """Published Top-N weekly briefing snapshot for a profile and ISO week."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str = Field(min_length=1)
    profile_name: str = Field(min_length=1)
    iso_week: IsoWeekStr
    window_start: UtcDatetime
    window_end: UtcDatetime
    generated_at: UtcDatetime
    total_ingested: int = Field(ge=0)
    total_passed_sieve: int = Field(ge=0)
    total_clusters: int = Field(ge=0)
    entries: list[BriefingEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_window_order(self) -> WeeklyBriefing:
        if self.window_end < self.window_start:
            raise ValueError("window_end must be greater than or equal to window_start")
        return self


class SyncWatermark(BaseModel):
    """Per-(profile, source) ingestion watermark and health record."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    last_synced_at: UtcDatetime
    last_item_published_at: UtcDatetime | None = None
    items_fetched: int = Field(default=0, ge=0)
    last_status: SyncStatus = "ok"
    last_error: str | None = None


class ProfileSyncState(BaseModel):
    """Authoritative per-profile sync cursor for dynamic lookback windows."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str = Field(min_length=1)
    last_sync_at: UtcDatetime
    last_iso_week: IsoWeekStr
    last_mode: SyncMode = "sync"
    updated_at: UtcDatetime
