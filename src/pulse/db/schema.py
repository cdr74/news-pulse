"""SQLite DDL schema definitions and forward-only PRAGMA user_version migrations."""

from __future__ import annotations

import sqlite3

SCHEMA_VERSION: int = 3


class DatabaseMigrationError(Exception):
    """Raised when SQLite schema version checks or migrations fail."""


_MIGRATION_V1: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS raw_items (
        id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        source_name TEXT NOT NULL,
        source_channel TEXT NOT NULL,
        is_official_vendor INTEGER NOT NULL DEFAULT 0,
        authority_weight REAL NOT NULL DEFAULT 1.0,
        canonical_url TEXT NOT NULL,
        raw_url TEXT NOT NULL,
        title TEXT NOT NULL,
        content_excerpt TEXT NOT NULL DEFAULT '',
        published_at TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        engagement_points INTEGER NOT NULL DEFAULT 0,
        engagement_comments INTEGER NOT NULL DEFAULT 0,
        sieve_passed INTEGER,
        sieve_relevance_score REAL,
        sieve_fluff_score REAL,
        sieve_reasons_json TEXT,
        UNIQUE(profile_id, canonical_url)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_raw_items_profile_published
        ON raw_items(profile_id, published_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS story_clusters (
        id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        iso_week TEXT NOT NULL,
        canonical_url TEXT NOT NULL,
        canonical_title TEXT NOT NULL,
        primary_source_id TEXT NOT NULL,
        primary_source_name TEXT NOT NULL,
        is_official_vendor INTEGER NOT NULL DEFAULT 0,
        published_at TEXT NOT NULL,
        member_item_ids_json TEXT NOT NULL,
        related_links_json TEXT NOT NULL,
        outlet_count INTEGER NOT NULL,
        community_points INTEGER NOT NULL DEFAULT 0,
        community_comments INTEGER NOT NULL DEFAULT 0,
        combined_excerpt TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        UNIQUE(profile_id, iso_week, canonical_url)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_story_clusters_profile_week
        ON story_clusters(profile_id, iso_week)
    """,
    """
    CREATE TABLE IF NOT EXISTS editorial_evaluations (
        story_id TEXT NOT NULL,
        rubric_hash TEXT NOT NULL,
        provider_name TEXT NOT NULL,
        model_name TEXT NOT NULL DEFAULT '',
        headline TEXT NOT NULL,
        summary TEXT NOT NULL,
        why_it_matters TEXT NOT NULL,
        category TEXT NOT NULL,
        concreteness_score REAL NOT NULL,
        impact_score REAL NOT NULL,
        novelty_score REAL NOT NULL,
        composite_score REAL NOT NULL,
        is_fluff INTEGER NOT NULL DEFAULT 0,
        evaluated_at TEXT NOT NULL,
        PRIMARY KEY (story_id, rubric_hash),
        FOREIGN KEY (story_id) REFERENCES story_clusters(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS weekly_briefings (
        profile_id TEXT NOT NULL,
        iso_week TEXT NOT NULL,
        profile_name TEXT NOT NULL,
        window_start TEXT NOT NULL,
        window_end TEXT NOT NULL,
        generated_at TEXT NOT NULL,
        total_ingested INTEGER NOT NULL,
        total_passed_sieve INTEGER NOT NULL,
        total_clusters INTEGER NOT NULL,
        entries_json TEXT NOT NULL,
        PRIMARY KEY (profile_id, iso_week)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS published_story_urls (
        profile_id TEXT NOT NULL,
        iso_week TEXT NOT NULL,
        canonical_url TEXT NOT NULL,
        story_id TEXT NOT NULL,
        PRIMARY KEY (profile_id, iso_week, canonical_url),
        FOREIGN KEY (profile_id, iso_week)
            REFERENCES weekly_briefings(profile_id, iso_week) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_published_story_urls_lookup
        ON published_story_urls(profile_id, canonical_url, iso_week)
    """,
    """
    CREATE TABLE IF NOT EXISTS sync_watermarks (
        profile_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        last_synced_at TEXT NOT NULL,
        last_item_published_at TEXT,
        items_fetched INTEGER NOT NULL DEFAULT 0,
        last_status TEXT NOT NULL DEFAULT 'ok',
        last_error TEXT,
        PRIMARY KEY (profile_id, source_id)
    )
    """,
)

_MIGRATION_V2: tuple[str, ...] = (
    "ALTER TABLE editorial_evaluations ADD COLUMN event_status TEXT NOT NULL DEFAULT 'new_event'",
    "ALTER TABLE editorial_evaluations ADD COLUMN related_prior_week TEXT",
)

_MIGRATION_V3: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS profile_sync_state (
        profile_id TEXT PRIMARY KEY,
        last_sync_at TEXT NOT NULL,
        last_iso_week TEXT NOT NULL,
        last_mode TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
)

MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (1, _MIGRATION_V1),
    (2, _MIGRATION_V2),
    (3, _MIGRATION_V3),
)


def get_schema_version(conn: sqlite3.Connection) -> int:
    """Return the current SQLite PRAGMA user_version integer."""
    row = conn.execute("PRAGMA user_version").fetchone()
    if row is None:
        return 0
    return int(row[0])


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Apply pending forward-only SQLite migrations up to ``SCHEMA_VERSION``."""
    current = get_schema_version(conn)
    if current > SCHEMA_VERSION:
        raise DatabaseMigrationError(
            f"Database schema version {current} is newer than supported version {SCHEMA_VERSION}. "
            "Upgrade news-pulse before opening this database."
        )

    for target_version, statements in MIGRATIONS:
        if target_version <= current:
            continue
        conn.execute("BEGIN")
        try:
            for statement in statements:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {target_version}")
            conn.execute("COMMIT")
        except Exception as exc:
            conn.execute("ROLLBACK")
            raise DatabaseMigrationError(
                f"Failed applying migration v{target_version}: {exc}"
            ) from exc
        current = target_version

    return current
