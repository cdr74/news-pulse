# Product & Engineering Backlog: News Pulse

## Project Overview
- **Mission:** Lightweight, subject-agnostic weekly product & practitioner news briefing engine that filters fluff, deduplicates multi-outlet launch coverage, and delivers a crisp Top-N weekly summary via a static reader UI and Markdown digests.
- **Repository:** `https://github.com/cdr74/news-pulse`
- **Runtime & Persistence:** Python 3.12 (`uv`), embedded SQLite (`data/pulse.db`), Node.js 20+ (Vite + React + Tailwind static reader).
- **Reference Profile:** `profiles/ai-sdlc.yaml` (AI SDLC product announcements, changelogs, engineering blogs, and community discussions).

---

## Milestone 1: Repository Baseline, Profile Contracts & SQLite Persistence
**Goal:** Establish project scaffolding, CI parity, pure Pydantic v2 schemas, declarative YAML profile loader, and SQLite repository layer.

### Stories & Tasks
- [x] **M1-T1: Greenfield Scaffolding, Documentation Suite & CI Parity**
  - Establish `README.md`, `AGENTS.md` (with `GEMINI.md`/`CLAUDE.md` symlinks), `docs/adr/0000-overall-system-architecture.md`, `docs/design/architecture.md`, `docs/BACKLOG.md`, `docs/USER_GUIDE.md`, `profiles/ai-sdlc.yaml`.
  - Configure `pyproject.toml`, `uv.lock`, `ruff`, `mypy --strict`, `pytest`, `.github/workflows/` (`ci.yml`, `release.yml`, `pages.yml`), and Release Please configs.
  - *Acceptance Criteria:* `uv sync`, `ruff check`, `ruff format --check`, `mypy src tests`, and `pytest` pass cleanly; linked and pushed to `https://github.com/cdr74/news-pulse`.
- [x] **M1-T2: Core Schemas, Configuration & Topic Profile Loader (ADR-0001)**
  - Authored [ADR-0001](adr/0001-core-schemas-profiles-and-sqlite-persistence.md) locking Pydantic v2 domain contracts (`TopicProfile`, `RawNewsItem`, `StoryCluster`, `EditorialEvaluation`, `WeeklyBriefing`, `SyncWatermark`), URL canonicalization, and SQLite schema.
  - Implemented `src/pulse/core/models.py`, `src/pulse/core/urls.py`, `src/pulse/core/config.py`, and `src/pulse/core/profiles.py`.
  - *Acceptance Criteria:* Unit tests validate `profiles/ai-sdlc.yaml`, enforce zero cross-layer imports in `src/pulse/core/`, and reject malformed profiles, bad regexes, naive datetimes, and invalid ISO weeks cleanly.
- [x] **M1-T3: SQLite Persistence Layer & Watermark Store (ADR-0001)**
  - Implemented `src/pulse/db/schema.py` (`PRAGMA user_version` forward-only migrations) and `src/pulse/db/repository.py` with idempotent upserts for `raw_items`, `story_clusters`, `editorial_evaluations` (`(story_id, rubric_hash)` cache), `weekly_briefings`, `published_story_urls`, and `sync_watermarks`.
  - *Acceptance Criteria:* Hermetic unit tests using temporary SQLite files pass offline with `mypy --strict`.

---

## Milestone 2: Multi-Channel Product Ingestion & Stage 1 Anti-Fluff Sieve
**Goal:** Build resilient asynchronous collectors for vendor blogs, release feeds, and community discussions, plus a deterministic Stage 1 anti-fluff filter.

### Stories & Tasks
- [x] **M2-T1: Ingestion Architecture & Anti-Fluff Specification (ADR-0002)**
  - Authored [ADR-0002](adr/0002-multi-channel-ingestion-and-anti-fluff-sieve.md) specifying collector protocols, polite rate-limiting, official-vendor tagging, and empirically calibrated anti-fluff heuristic thresholds.
- [x] **M2-T2: RSS/Atom, GitHub Releases & HackerNews Algolia Collectors (ADR-0002)**
  - Implemented `src/pulse/ingestion/` (`base.py`, `rss.py`, `github_releases.py`, `community.py`, `orchestrator.py`) with per-source error isolation, transient retries, and watermark tracking.
  - *Acceptance Criteria:* Full offline unit tests via `httpx.MockTransport`.
- [x] **M2-T3: Stage 1 Deterministic Anti-Fluff & Relevance Sieve (ADR-0002)**
  - Implemented `src/pulse/pipeline/sieve.py` applying profile-driven word-boundary relevance rules (`required_any_patterns`, `required_all_patterns`, `negative_title_patterns`) and anti-fluff rules without penalizing concrete vendor launches.
  - *Acceptance Criteria:* Unit tests verify high precision and recall against curated real-world product announcements vs. marketing fluff and off-topic noise.

---

## Milestone 3: Event Deduplication, LLM Providers & Editorial Substance Ranker
**Goal:** Collapse multi-outlet launch coverage within a 7-day window and produce ranked Top-N weekly briefings using local `agy` CLI or pluggable LLM APIs.

### Stories & Tasks
- [x] **M3-T1: 3-Layer Deduplication, 4-Week Memory & Editorial Ranking Specification (ADR-0003)**
  - Authored [ADR-0003](adr/0003-event-deduplication-llm-providers-and-editorial-ranker.md) defining Layer 1 deterministic clustering, Layer 2 4-week novelty memory & `event_status` classification, Layer 3 Editor-in-Chief curation pass, LLM provider contracts, SQLite migration v2, and soft diversity dampening.
- [x] **M3-T2: Pluggable LLM Providers (`AgyCliProvider`, `GeminiProvider`, `OpenAICompatProvider`, `MockProvider`) (ADR-0003)**
  - Implemented `src/pulse/providers/` (`base.py`, `agy_cli.py`, `mock.py`, `gemini.py`, `openai_compat.py`, `factory.py`) with `cwd=tempfile.gettempdir()`, `--disable-slash-commands`, `--print=<prompt>`, and deterministic mock responses.
- [x] **M3-T3: Stage 2 7-Day Event Deduplicator & SQLite Migration v2 (ADR-0003)**
  - Implemented `src/pulse/pipeline/deduplicator.py` collapsing overlapping coverage into `StoryCluster` entities, electing official vendor URLs, and suppressing prior published URLs, plus SQLite v2 migration (`event_status`, `related_prior_week`, `list_recent_briefings`).
- [x] **M3-T4: Stage 3 Editorial Substance Ranker & Editor-in-Chief Pass (ADR-0003)**
  - Implemented `src/pulse/pipeline/ranker.py` with rubric+memory cache reuse, novelty/fluff gating, Layer 3 semantic merge/drop curation with graceful degradation, and soft source/category diversity dampening.

---

## Milestone 4: CLI Operations, Markdown Digests & Static Briefing Reader UI
**Goal:** Deliver a zero-friction weekly operator workflow (`pulse sync`, `pulse digest`, `pulse ui`) and a clean, scannable web reader.

### Stories & Tasks
- [x] **M4-T1: Reader UI & Export Specification (ADR-0004)**
  - Authored [ADR-0004](adr/0004-cli-exports-and-static-briefing-reader-ui.md) specifying `pulse.json` schema (`schema_version: "1.0"`), Editorial Briefing Reader UX (warm paper light/dark toggle, profile & week selectors, category chips, keyword filter, Top-N cards with `Why it matters` & collapsible related links), and CLI ergonomics.
- [x] **M4-T2: CLI Commands (`pulse sync`, `pulse digest`, `pulse export`, `pulse profiles`, `pulse ui`) (ADR-0004)**
  - Implemented `src/pulse/pipeline/runner.py`, `src/pulse/presentation/cli.py`, `exporter.py`, and `markdown.py` with full offline integration tests.
- [x] **M4-T3: Static Briefing Reader Web App (`web/`) (ADR-0004)**
  - Built Vite 6 + React 18 + TypeScript 5.7 + Tailwind CSS 3.4 reader SPA (`base: "./"`) consuming `./pulse.json`, with tracked empty-archive stub in `web/public/pulse.json`.
  - *Acceptance Criteria:* `cd web && npm ci && npm run build` passes with zero TypeScript errors; responsive across desktop and mobile viewports.

---

## Milestone 5: Continuous Delivery, GitHub Pages & Additional Profiles
**Goal:** Automate live GitHub Pages publishing of weekly briefings and validate multi-profile portability.

### Stories & Tasks
- [x] **M5-T1: Live GitHub Pages Deployment & Offline Release Bundles**
  - Verified `.github/workflows/ci.yml`, `.github/workflows/pages.yml` (live at `https://cdr74.github.io/news-pulse/`), and `.github/workflows/release.yml` (Release Please PR #1 for `0.2.0`) all pass cleanly.
- [x] **M5-T2: Second Topic Profile Validation**
  - Authored `profiles/appsec-pulse.yaml` (Cybersecurity & AppSec Pulse with 10 verified RSS, GitHub Releases, and HN sources) and offline multi-profile portability tests (`tests/integration/test_multi_profile_portability.py`) proving 100% subject-agnosticism across backend, `pulse.json` export, Markdown digests, and reader UI.

---

## Milestone 6: Dynamic Lookback & Curated Source Expansion
**Goal:** Adapt sync windows dynamically to actual run cadence and strengthen source coverage across Topic Profiles.

### Stories & Tasks
- [x] **M6-T1: Dynamic Lookback Timeframe Based on Last Run & User/Dev CLI Cleanup (ADR-0005)**
  - Authored [ADR-0005](adr/0005-dynamic-lookback-init-sync-publish-workflow.md) and implemented SQLite migration v3 (`profile_sync_state`, `purge_profile`), `pulse init` (timeframe prompt + scoped topic sweep + multi-week chronological backfill), dynamic `pulse sync` (`last_sync_at - 2h` overlap, 30d cap, same-week accumulation & multi-week creation), safe Git auto-publish (`src/pulse/presentation/publisher.py`), and separated Usage vs. Development commands across CLI, `README.md`, and `docs/USER_GUIDE.md`.
- [x] **M6-T2: Deep Source Research & Profile Feed Curation (ADR-0006)**
  - Conducted a 50-feed empirical read-only probe, authored [ADR-0006](adr/0006-curated-source-catalog-and-signal-calibration.md), upgraded `profiles/ai-sdlc.yaml` to 30 active curated sources (10 labs/platforms, 10 engineering & eval leaders, 8 agent/eval GitHub Releases, 2 community channels) and `profiles/appsec-pulse.yaml` to 19 active sources (including primary research authority hierarchy over breaking aggregators), and verified sieve/dedup precision offline.
