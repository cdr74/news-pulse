"""Static multi-week JSON bundle exporter for the Briefing Reader SPA (``pulse.json``)."""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from pulse.core.models import TopicProfile, WeeklyBriefing, format_utc_iso
from pulse.core.profiles import ProfileLoadError, discover_profiles
from pulse.db.repository import PulseRepository

EXPORT_SCHEMA_VERSION = "1.0"


class ExportedLink(BaseModel):
    """Corroborating link serialized into ``pulse.json``."""

    model_config = ConfigDict(extra="forbid")

    title: str
    url: str
    source_name: str


class ExportedEntry(BaseModel):
    """Single ranked briefing card serialized into ``pulse.json``."""

    model_config = ConfigDict(extra="forbid")

    rank: int
    story_id: str
    headline: str
    summary: str
    why_it_matters: str
    category: str
    substance_score: float
    outlet_count: int
    primary_source: str
    is_official_vendor: bool
    url: str
    related_links: list[ExportedLink] = Field(default_factory=list)
    published_at: str


class ExportedWeek(BaseModel):
    """Single weekly briefing snapshot serialized into ``pulse.json``."""

    model_config = ConfigDict(extra="forbid")

    iso_week: str
    date_range: str
    generated_at: str
    total_scanned: int
    total_passed_sieve: int
    total_stories: int
    entries: list[ExportedEntry] = Field(default_factory=list)


class ExportedProfile(BaseModel):
    """Profile archive grouping all published weekly briefings."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    description: str
    categories: list[str] = Field(default_factory=list)
    weeks: list[ExportedWeek] = Field(default_factory=list)


class PulseExportBundle(BaseModel):
    """Top-level ``web/public/pulse.json`` static contract."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = EXPORT_SCHEMA_VERSION
    generated_at: str
    profiles: list[ExportedProfile] = Field(default_factory=list)


def _briefing_to_exported_week(briefing: WeeklyBriefing) -> ExportedWeek:
    date_range = (
        f"{briefing.window_start.strftime('%Y-%m-%d')} – {briefing.window_end.strftime('%Y-%m-%d')}"
    )
    entries = [
        ExportedEntry(
            rank=entry.rank,
            story_id=entry.story_id,
            headline=entry.headline,
            summary=entry.summary,
            why_it_matters=entry.why_it_matters,
            category=entry.category,
            substance_score=entry.substance_score,
            outlet_count=entry.outlet_count,
            primary_source=entry.primary_source,
            is_official_vendor=entry.is_official_vendor,
            url=entry.url,
            related_links=[
                ExportedLink(
                    title=link.title,
                    url=link.url,
                    source_name=link.source_name,
                )
                for link in entry.related_links
            ],
            published_at=format_utc_iso(entry.published_at),
        )
        for entry in briefing.entries
    ]
    return ExportedWeek(
        iso_week=briefing.iso_week,
        date_range=date_range,
        generated_at=format_utc_iso(briefing.generated_at),
        total_scanned=briefing.total_ingested,
        total_passed_sieve=briefing.total_passed_sieve,
        total_stories=briefing.total_clusters,
        entries=entries,
    )


def build_export_bundle(
    repo: PulseRepository,
    profiles_dir: Path,
    *,
    generated_at: datetime | None = None,
) -> PulseExportBundle:
    """Build a complete ``PulseExportBundle`` from SQLite weekly briefings and YAML profiles."""
    now_utc = (generated_at or datetime.now(tz=UTC)).astimezone(UTC)

    discovered_by_id: dict[str, TopicProfile] = {}
    if profiles_dir.is_dir():
        try:
            for profile in discover_profiles(profiles_dir):
                discovered_by_id[profile.id] = profile
        except ProfileLoadError:
            pass

    # Discover all profile IDs that have stored briefings in SQLite
    profile_ids = list(discovered_by_id.keys())
    for db_profile_id in repo.list_briefing_profile_ids():
        if db_profile_id not in discovered_by_id:
            profile_ids.append(db_profile_id)

    exported_profiles: list[ExportedProfile] = []
    for profile_id in sorted(profile_ids):
        briefings = repo.list_weekly_briefings(profile_id)
        if not briefings:
            continue
        profile_meta = discovered_by_id.get(profile_id)
        if profile_meta is not None:
            name = profile_meta.name
            description = profile_meta.description
            categories = list(profile_meta.categories)
        else:
            name = briefings[0].profile_name
            description = ""
            seen_cats: list[str] = []
            for briefing in briefings:
                for entry in briefing.entries:
                    if entry.category not in seen_cats:
                        seen_cats.append(entry.category)
            categories = seen_cats

        exported_profiles.append(
            ExportedProfile(
                id=profile_id,
                name=name,
                description=description,
                categories=categories,
                weeks=[_briefing_to_exported_week(b) for b in briefings],
            )
        )

    return PulseExportBundle(
        schema_version=EXPORT_SCHEMA_VERSION,
        generated_at=format_utc_iso(now_utc),
        profiles=exported_profiles,
    )


def atomic_write_text(output_path: Path, content: str) -> Path:
    """Atomically write UTF-8 text via a sibling temporary file + ``Path.replace``."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(output_path.parent),
        prefix=f".{output_path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        tmp_path.replace(output_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return output_path


def export_pulse_bundle(
    repo: PulseRepository,
    profiles_dir: Path,
    output_path: Path,
    *,
    generated_at: datetime | None = None,
) -> Path:
    """Serialize ``PulseExportBundle`` atomically to ``output_path``."""
    bundle = build_export_bundle(repo, profiles_dir, generated_at=generated_at)
    payload = bundle.model_dump_json(indent=2) + "\n"
    return atomic_write_text(output_path, payload)
