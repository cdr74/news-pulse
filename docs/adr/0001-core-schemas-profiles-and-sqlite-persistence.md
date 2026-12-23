# ADR 0001: Core Domain Schemas, Topic Profile Loader & SQLite Persistence Layer

## Status
Accepted (Implemented — Milestone 1 M1-T2 & M1-T3)

## Context
[ADR 0000](0000-overall-system-architecture.md) established the macro architecture for `news-pulse`: a subject-agnostic weekly product and practitioner news briefing engine backed by declarative YAML Topic Profiles (`profiles/*.yaml`) and embedded SQLite (`data/pulse.db`).

Before building ingestion collectors (Milestone 2) or the 3-stage editorial pipeline (Milestone 3), we must lock the foundational contracts:
1. **Pure Pydantic v2 domain schemas** in `src/pulse/core/models.py` (with zero imports from `db/`, `ingestion/`, `providers/`, or `presentation/`).
2. **Deterministic URL canonicalization and ID derivation** in `src/pulse/core/urls.py` so multi-channel ingestion and mid-week re-syncs remain idempotent.
3. **Runtime settings and secret hygiene** in `src/pulse/core/config.py`.
4. **Fail-fast Topic Profile loader & validator** in `src/pulse/core/profiles.py`.
5. **Embedded SQLite persistence, forward-only schema migrations, and repository API** in `src/pulse/db/schema.py` and `src/pulse/db/repository.py`.

---

## Architectural Decisions & Trade-Offs

### 1. Pure Pydantic v2 Core Contracts & Strict UTC/URL Normalization
- **Decision:** Model all domain entities (`TopicProfile`, `SourceConfig`, `RelevanceRules`, `FluffRules`, `EditorialRubric`, `EngagementMetrics`, `RawNewsItem`, `SieveResult`, `RelatedLink`, `StoryCluster`, `EditorialEvaluation`, `BriefingEntry`, `WeeklyBriefing`, `SyncWatermark`) as strict Pydantic v2 `BaseModel` classes in `src/pulse/core/models.py`.
- **Invariants:**
  - **Strict Profile Schema (`extra="forbid"`):** Unknown keys in `profiles/*.yaml` fail immediately with clear field-level validation errors instead of silently ignoring typos.
  - **Compiled Regex Validation:** All patterns in `relevance_rules` and `fluff_rules` are compiled via `re.compile()` during model validation so malformed regexes fail at profile load time, not mid-pipeline.
  - **UTC-Only Timestamps:** All `datetime` fields require timezone-aware input and normalize to `datetime.timezone.utc` (naive datetimes are rejected with `ValueError`). In SQLite, timestamps serialize as ISO-8601 UTC strings (`YYYY-MM-DDTHH:MM:SSZ`), guaranteeing lexicographical sortability.
  - **ISO Week Validation:** `iso_week` fields validate format (`^\d{4}-W(?:0[1-9]|[1-4]\d|5[0-3])$`) and calendar existence via `datetime.date.fromisocalendar(year, week, 1)` (rejecting invalid weeks such as `2025-W53`).
  - **URL Canonicalization (`src/pulse/core/urls.py`):**
    - Require `http` or `https` scheme; lowercase scheme and hostname; strip default ports (`:80` / `:443`).
    - Strip URL fragments (`#...`) and common tracking parameters (`utm_*`, `ref`, `source`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`, `igshid`, `si`, `s`).
    - Sort remaining meaningful query parameters (e.g., `?id=12345`, `?v=...`) deterministically.
    - Strip trailing slash on non-root paths (`/blog/post/` -> `/blog/post`).
  - **Deterministic IDs:**
    - `RawNewsItem.id`: 32-char lowercase hex prefix (128-bit) of `SHA-256(f"{profile_id}\n{canonical_url}")`.
    - `StoryCluster.id`: 32-char lowercase hex prefix (128-bit) of `SHA-256(f"{profile_id}\n{iso_week}\n{canonical_url}")`.
- **Rationale:** Deterministic IDs keyed on canonical URLs make repeated `pulse sync` executions completely idempotent across RSS and community feeds, and keep `StoryCluster.id` stable across mid-week re-runs so cached LLM evaluations hit reliably.
- **Alternative Considered:** Random UUID4 primary keys with raw verbatim URLs. Rejected because duplicate tracking URLs (`?utm_source=rss` vs bare URL) would pollute `raw_items` and break LLM cache lookups on mid-week re-syncs.

### 2. Fail-Fast Declarative Topic Profile Loader (`src/pulse/core/profiles.py`)
- **Decision:** Provide `load_profile(profile_id, profiles_dir)`, `load_profile_file(path)`, and `discover_profiles(profiles_dir)` raising a typed `ProfileLoadError` on missing files, malformed YAML, Pydantic validation errors, or filename/ID mismatches.
- **Rules:**
  - Every `profiles/<id>.yaml` (or `.yml`) must satisfy `profile.id == path.stem` so CLI profile lookup (`--profile ai-sdlc`) is unambiguous.
  - `sources` must contain unique `source.id` values and at least one source entry.
  - `categories` must contain at least one unique non-empty category string.
  - `TopicProfile.rubric_hash()` computes a deterministic 16-char SHA-256 hex digest over canonical JSON of `(categories, editorial_rubric)` (including `editorial_rubric.prompt_version`), serving as the LLM evaluation cache key.
- **Trade-Off:** Enforcing `profile.id == path.stem` forbids naming a file `custom.yaml` with `id: ai-sdlc`, which prevents subtle shadowing bugs at the cost of a trivial naming convention.

### 3. Runtime Configuration & Secret Hygiene (`src/pulse/core/config.py`)
- **Decision:** Implement `PulseSettings(BaseSettings)` backed by `.env` and environment variables (`case_sensitive=False`, `extra="ignore"`), aligned with `.env.example`:
  - Paths: `pulse_db_path` (`data/pulse.db`), `pulse_profiles_dir` (`profiles`), `pulse_reports_dir` (`reports`), `pulse_export_path` (`web/public/pulse.json`).
  - Execution: `pulse_default_profile` (`ai-sdlc`), `pulse_llm_provider` (`agy` | `gemini` | `openai_compat` | `ollama` | `mock`), `pulse_llm_max_concurrency` (`4`, bounded `1..32`).
  - Provider settings: `agy_binary_path` (`agy`), `agy_model_name`, `openai_base_url`, `openai_model_name`.
  - Secrets wrapped in Pydantic `SecretStr`: `gemini_api_key`, `openai_api_key`, `github_token` so credentials never leak into `repr()`, tracebacks, or logs.

### 4. Pure Stdlib `sqlite3` Persistence & `PRAGMA user_version` Migrations (`src/pulse/db/`)
- **Decision:** Implement `PulseRepository` using Python's standard library `sqlite3` module (synchronous API, zero external DB/ORM dependencies) with embedded forward-only SQL migrations managed via SQLite's native `PRAGMA user_version`.
- **Connection Hardening:**
  - Automatically create parent directories for `db_path` (unless `:memory:`).
  - Apply per-connection PRAGMAs: `journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000`, `synchronous=NORMAL`.
  - Use `sqlite3.Row` factory and strictly parameterized queries (`?` placeholders) everywhere—never string-interpolated SQL values.
  - Support context-manager lifecycle (`with PulseRepository(db_path) as repo:`) and explicit `close()`.
- **Migration Strategy:**
  - Maintain an ordered registry `MIGRATIONS: list[tuple[int, tuple[str, ...]]]` and constant `SCHEMA_VERSION = 1`.
  - On `initialize()`, inspect `PRAGMA user_version`. If `current > SCHEMA_VERSION`, raise `DatabaseMigrationError` (fail fast rather than corrupting a newer database). For each version `v` where `current < v <= SCHEMA_VERSION`, execute all DDL statements and `PRAGMA user_version = v` inside a single atomic transaction.
- **Trade-Offs vs. Alternatives:**
  - *vs. `aiosqlite`:* Adds an external thread-pool wrapper dependency for local SQLite operations that complete in sub-millisecond time (~100–500 rows/week). Synchronous `sqlite3` keeps `mypy --strict` clean and tests trivially deterministic.
  - *vs. SQLAlchemy 2.0 + Alembic:* Excessive dependency and boilerplate overhead for 6 relational tables in a local single-user CLI tool.

### 5. Rolling `lookback_days` Weekly Window & Cross-Week Suppression
- **Decision:** Map each `pulse sync` run's rolling `lookback_days` window (default 7 days ending at `window_end`, defaulting to current UTC time) to the target ISO week (default: UTC ISO week of `window_end`, overridable via `--week YYYY-WXX`).
- **Cross-Week Deduplication Rule:**
  - Maintain a normalized `published_story_urls` table keyed by `(profile_id, iso_week, canonical_url)` updated atomically whenever `save_weekly_briefing()` runs.
  - Provide `get_prior_published_urls(profile_id, before_iso_week)` returning all canonical URLs (and canonicalized corroborating URLs) published in any briefing with `iso_week < before_iso_week`.
  - Because `YYYY-WXX` strings sort chronologically, mid-week re-runs within the **same** `iso_week` do **not** suppress stories published earlier that same week, whereas next week's sync automatically suppresses stories already featured in prior weeks' briefings.
- **Trade-Off:** Running `pulse sync` mid-week produces a full 7-day rolling briefing rather than a sparse 2-day Monday–Tuesday slice, while preventing the same viral story from occupying Top-N slots two weeks in a row.

### 6. Rubric-Hashed Evaluation Cache & Upsert Weekly Briefings
- **Decision:**
  - Key `editorial_evaluations` by composite primary key `(story_id, rubric_hash)` with `FOREIGN KEY (story_id) REFERENCES story_clusters(id) ON DELETE CASCADE`.
  - Key `weekly_briefings` by composite primary key `(profile_id, iso_week)` using atomic `INSERT ... ON CONFLICT DO UPDATE`.
- **Rationale:**
  - Re-running `pulse sync` mid-week reuses cached LLM evaluations for unchanged clusters (zero wasted `agy`/API calls) while updating the current week's Top-N briefing if newer higher-impact stories arrived.
  - Editing `categories` or `editorial_rubric` in `profiles/<id>.yaml` automatically produces a new `rubric_hash`, triggering fresh evaluations cleanly without requiring manual DB wipes.

---

## Entity-Relationship & SQLite Schema (`SCHEMA_VERSION = 1`)

```mermaid
erDiagram
    raw_items {
        TEXT id PK
        TEXT profile_id
        TEXT source_id
        TEXT canonical_url
        TEXT title
        TEXT published_at
        INTEGER sieve_passed
    }

    story_clusters {
        TEXT id PK
        TEXT profile_id
        TEXT iso_week
        TEXT canonical_url
        TEXT canonical_title
        INTEGER outlet_count
        TEXT member_item_ids_json
    }

    editorial_evaluations {
        TEXT story_id PK,FK
        TEXT rubric_hash PK
        TEXT provider_name
        TEXT category
        REAL composite_score
        INTEGER is_fluff
    }

    weekly_briefings {
        TEXT profile_id PK
        TEXT iso_week PK
        TEXT window_start
        TEXT window_end
        INTEGER total_ingested
        TEXT entries_json
    }

    published_story_urls {
        TEXT profile_id PK,FK
        TEXT iso_week PK,FK
        TEXT canonical_url PK
        TEXT story_id
    }

    sync_watermarks {
        TEXT profile_id PK
        TEXT source_id PK
        TEXT last_synced_at
        TEXT last_status
    }

    story_clusters ||--o{ editorial_evaluations : "cached by rubric_hash"
    weekly_briefings ||--o{ published_story_urls : "tracks cross-week URLs"
```

### Table Definitions (v1)
1. **`raw_items`**:
   - Primary key: `id TEXT PRIMARY KEY`
   - Unique constraint: `UNIQUE(profile_id, canonical_url)`
   - Columns: `profile_id`, `source_id`, `source_name`, `source_channel`, `is_official_vendor`, `authority_weight`, `canonical_url`, `raw_url`, `title`, `content_excerpt`, `published_at`, `fetched_at`, `engagement_points`, `engagement_comments`, `sieve_passed` (nullable `0`/`1`), `sieve_relevance_score`, `sieve_fluff_score`, `sieve_reasons_json`.
   - Upsert semantics: `ON CONFLICT(profile_id, canonical_url)` updates `title`, `content_excerpt`, `fetched_at`, `engagement_points`, `engagement_comments`, `authority_weight`, `is_official_vendor`, while preserving existing `sieve_*` columns (explicitly updated via `save_sieve_results`).
   - Index: `idx_raw_items_profile_published ON raw_items(profile_id, published_at DESC)`.
2. **`story_clusters`**:
   - Primary key: `id TEXT PRIMARY KEY`
   - Unique constraint: `UNIQUE(profile_id, iso_week, canonical_url)`
   - Columns: `profile_id`, `iso_week`, `canonical_url`, `canonical_title`, `primary_source_id`, `primary_source_name`, `is_official_vendor`, `published_at`, `member_item_ids_json`, `related_links_json`, `outlet_count`, `community_points`, `community_comments`, `combined_excerpt`, `updated_at`.
   - Index: `idx_story_clusters_profile_week ON story_clusters(profile_id, iso_week)`.
3. **`editorial_evaluations`**:
   - Primary key: `PRIMARY KEY (story_id, rubric_hash)`
   - Foreign key: `FOREIGN KEY (story_id) REFERENCES story_clusters(id) ON DELETE CASCADE`
   - Columns: `provider_name`, `model_name`, `headline`, `summary`, `why_it_matters`, `category`, `concreteness_score`, `impact_score`, `novelty_score`, `composite_score`, `is_fluff`, `evaluated_at`.
4. **`weekly_briefings`**:
   - Primary key: `PRIMARY KEY (profile_id, iso_week)`
   - Columns: `profile_name`, `window_start`, `window_end`, `generated_at`, `total_ingested`, `total_passed_sieve`, `total_clusters`, `entries_json`.
5. **`published_story_urls`**:
   - Primary key: `PRIMARY KEY (profile_id, iso_week, canonical_url)`
   - Foreign key: `FOREIGN KEY (profile_id, iso_week) REFERENCES weekly_briefings(profile_id, iso_week) ON DELETE CASCADE`
   - Columns: `story_id`.
   - Index: `idx_published_story_urls_lookup ON published_story_urls(profile_id, canonical_url, iso_week)`.
6. **`sync_watermarks`**:
   - Primary key: `PRIMARY KEY (profile_id, source_id)`
   - Columns: `last_synced_at`, `last_item_published_at`, `items_fetched`, `last_status`, `last_error`.

### Repository Public Contract (`src/pulse/db/repository.py`)
- Lifecycle: `initialize()`, `schema_version()`, `close()`, context manager (`__enter__` / `__exit__`).
- Raw items & sieve: `upsert_raw_items()`, `save_sieve_results()`, `list_raw_items(profile_id, since, until=None, passed_only=False)`, `get_raw_item(item_id)`, `get_sieve_result(item_id)`.
- Clusters: `upsert_story_clusters()`, `list_story_clusters(profile_id, iso_week)`.
- Evaluations: `upsert_evaluation()`, `get_evaluation(story_id, rubric_hash)`, `get_evaluations_for_week(profile_id, iso_week, rubric_hash)`.
- Briefings & cross-week suppression: `save_weekly_briefing()` (atomically refreshes `weekly_briefings` and `published_story_urls`), `get_weekly_briefing(profile_id, iso_week)`, `list_weekly_briefings(profile_id)`, `get_prior_published_urls(profile_id, before_iso_week)`.
- Watermarks: `upsert_watermark()`, `get_watermark(profile_id, source_id)`, `list_watermarks(profile_id)`.

---

## Failure Modes, Edge Cases & Scalability Limits

| Failure Mode / Edge Case | Mitigation |
| :--- | :--- |
| Typo or broken regex in `profiles/*.yaml` | `ConfigDict(extra="forbid")` + `re.compile()` validation raises `ProfileLoadError` immediately before any network or DB work |
| Same article arrives via RSS (`?utm_source=rss`) and HN (bare URL) | `canonicalize_url()` strips tracking params & fragments; `RawNewsItem.id` collides intentionally and upserts cleanly |
| Naive datetime emitted by a broken feed parser | Core model validator rejects naive `datetime` objects rather than silently treating local time as UTC |
| Mid-week `pulse sync` refresh vs. next week's sync | `published_story_urls` filters with `iso_week < target_iso_week`: same-week refreshes keep this week's stories eligible while next week suppresses prior briefings |
| Database created by a newer version of `news-pulse` | `initialize()` compares `PRAGMA user_version > SCHEMA_VERSION` and raises `DatabaseMigrationError` |
| Concurrent CLI invocation locking SQLite | `journal_mode=WAL` + `busy_timeout=5000` handles short concurrent reads/writes cleanly |

**Scalability Limit:** Designed for ~100–1,000 raw items/week across 1–10 profiles (~50k rows/year, <50 MB SQLite file). JSON-serialized `entries_json` and `member_item_ids_json` keep reads single-query fast without join fan-out. If multi-year full-text search across >100k items is ever needed, an SQLite FTS5 virtual table can be added in migration v2 without altering core domain models.

---

## Acceptance Criteria (Backlog M1-T2 & M1-T3)

Implementation may be marked complete only when **all** of the following pass:

1. **Core Boundary Invariant:** `src/pulse/core/` (`models.py`, `urls.py`, `config.py`, `profiles.py`) has zero imports from `pulse.db`, `pulse.ingestion`, `pulse.pipeline`, `pulse.providers`, or `pulse.presentation`.
2. **Profile Validation Coverage:**
   - `load_profile("ai-sdlc", Path("profiles"))` and `discover_profiles(Path("profiles"))` load [`profiles/ai-sdlc.yaml`](../../profiles/ai-sdlc.yaml) cleanly.
   - Malformed YAML, unknown keys (`extra="forbid"`), invalid regexes, duplicate `source.id`, invalid `iso_week`, or filename/ID mismatches raise `ProfileLoadError` with actionable messages.
   - `TopicProfile.rubric_hash()` is deterministic and changes whenever `categories` or `editorial_rubric` changes.
3. **URL & Timezone Rigor:**
   - Unit tests verify tracking-param stripping, query-param sorting, default-port removal, fragment removal, trailing-slash normalization, deterministic ID generation, and rejection of non-HTTP(S) URLs and naive datetimes.
4. **Configuration & Secrets:**
   - `PulseSettings` loads defaults and overrides from environment variables; secret fields (`gemini_api_key`, `openai_api_key`, `github_token`) use `SecretStr` and do not expose raw values in `str()` / `repr()`.
5. **SQLite Persistence & Migrations:**
   - Hermetic unit tests using `tmp_path` SQLite files verify `PRAGMA user_version == 1`, idempotent re-initialization, rejection of future schema versions (`user_version > SCHEMA_VERSION`), foreign-key cascade behavior, and round-trip fidelity for every repository method.
   - Idempotent `upsert_raw_items()` preserves existing sieve status while updating engagement metrics.
   - `editorial_evaluations` caches strictly by `(story_id, rubric_hash)` and misses cleanly when `rubric_hash` rotates.
   - `save_weekly_briefing()` atomically upserts `weekly_briefings` and `published_story_urls`; `get_prior_published_urls(profile_id, before_iso_week)` returns prior weeks' URLs while excluding `before_iso_week` itself.
6. **Quality & Doc Parity Gates:**
   - `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, and `uv run pytest -v` all pass with zero warnings/errors.
   - `docs/design/architecture.md`, `docs/BACKLOG.md`, `docs/USER_GUIDE.md`, `README.md`, and this ADR (`Status: Accepted`) are updated in sync before committing.
