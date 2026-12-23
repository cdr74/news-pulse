# System Design & Architecture: News Pulse

## 1. System Overview

**News Pulse** is a domain-agnostic weekly product and engineering news briefing engine. Given a declarative **Topic Profile** (`profiles/<profile>.yaml`), it ingests recent announcements, changelogs, engineering posts, and community discussions, removes marketing fluff, deduplicates multi-outlet coverage of the same event within a rolling 7-day window, and ranks a **Top N Weekly Briefing** with concise actionable summaries and canonical source links.

---

## 2. Package & Component Boundaries

```text
src/pulse/
├── core/            # Pure Pydantic v2 models (`models.py`), URL canonicalizer (`urls.py`), `PulseSettings` (`config.py`), YAML loader (`profiles.py`)
├── db/              # Stdlib `sqlite3` persistence layer (`schema.py` with `PRAGMA user_version` migrations, `repository.py`)
├── ingestion/       # Async collectors (`base.py`, `rss.py`, `github_releases.py`, `community.py`) + fault-isolated `orchestrator.py`
├── pipeline/        # 3-stage editorial pipeline (Stage 1 `sieve.py`; Stage 2/3 in Milestone 3)
├── providers/       # Pluggable LLMProvider adapters (AgyCliProvider, GeminiProvider, OpenAICompatProvider, MockProvider)
└── presentation/    # Click + Rich CLI (`pulse`), JSON exporter (`pulse.json`), Markdown weekly digest generator
```

### Boundary Invariants
1. `src/pulse/core/` has **zero** imports from `db/`, `ingestion/`, `providers/`, or `presentation/`.
2. All domain knowledge (source feeds, category tags, hype/fluff regexes, LLM editorial rubric) lives in `profiles/*.yaml`, never hardcoded in `src/pulse/`.
3. `web/` is a strictly decoupled static SPA reading `web/public/pulse.json` with zero backend API runtime requirement.

---

## 3. Core Domain Schemas (Pydantic v2 Contracts — Locked in ADR-0001)

| Schema | Role | Key Fields |
| :--- | :--- | :--- |
| `TopicProfile` | Declarative subject configuration loaded from `profiles/<id>.yaml` (`extra="forbid"`) | `version`, `id`, `name`, `description`, `top_n` (`10`), `lookback_days` (`7`), `categories`, `sources`, `relevance_rules`, `fluff_rules`, `editorial_rubric`, `rubric_hash()` |
| `RawNewsItem` | Normalized item emitted by an ingestor | `id` (128-bit SHA-256 of `(profile_id, canonical_url)`), `profile_id`, `source_id`, `source_name`, `source_channel`, `is_official_vendor`, `authority_weight`, `canonical_url`, `raw_url`, `title`, `content_excerpt`, `published_at`, `fetched_at`, `engagement` |
| `SieveResult` | Output of Stage 1 deterministic anti-fluff filter | `item_id`, `passed`, `relevance_score` (`0..1`), `fluff_score` (`0..1`), `reasons` |
| `StoryCluster` | Deduplicated real-world event scoped to `(profile_id, iso_week)` | `id`, `profile_id`, `iso_week`, `canonical_url`, `canonical_title`, `primary_source_id`, `primary_source_name`, `is_official_vendor`, `published_at`, `member_item_ids`, `related_links`, `outlet_count`, `community_points`, `community_comments`, `combined_excerpt` |
| `EditorialEvaluation` | Structured LLM assessment cached by `(story_id, rubric_hash)` | `story_id`, `rubric_hash`, `provider_name`, `model_name`, `headline`, `summary`, `why_it_matters`, `category`, `concreteness_score`, `impact_score`, `novelty_score`, `composite_score`, `is_fluff`, `evaluated_at` |
| `WeeklyBriefing` | Published Top-N weekly digest upserted per `(profile_id, iso_week)` | `profile_id`, `profile_name`, `iso_week`, `window_start`, `window_end`, `generated_at`, `total_ingested`, `total_passed_sieve`, `total_clusters`, `entries: list[BriefingEntry]` |
| `SyncWatermark` | Per-`(profile_id, source_id)` ingestion watermark & status | `profile_id`, `source_id`, `last_synced_at`, `last_item_published_at`, `items_fetched`, `last_status`, `last_error` |

---

## 4. Editorial Scoring & Ranking Model (Baseline — To Be Calibrated in ADR-0003)

For each deduplicated `StoryCluster`:
- **Concreteness (`40%`):** Did something concrete ship (GA feature, model/API release, pricing/security/governance change, reproducible engineering post-mortem) vs. teaser/vaporware?
- **Day-to-Day Impact (`40%`):** Does this directly affect practitioner workflows, tooling decisions, team productivity, or enterprise risk?
- **Novelty (`20%`):** Genuine step-change vs. routine minor patch release?
- **Corroboration Boost:** Modest logarithmic bonus when multiple independent outlets + community discussions cover the same event, preventing both single-blog spam and echo-chamber over-weighting.
- **Top-N Selection:** Sort passing stories by final score descending (applying category diversity dampening if one vendor/subtopic dominates) and emit the **Top N** (configurable per profile, default `10`).

---

## 5. SQLite Persistence Schema (`data/pulse.db` — Locked in ADR-0001)

Managed via Python standard-library `sqlite3` (WAL mode, foreign keys enforced) and forward-only `PRAGMA user_version` migrations (`SCHEMA_VERSION = 1`):

- `raw_items`: Deduplicated by `UNIQUE(profile_id, canonical_url)` with UTC timestamps, engagement counters, and preserved Stage 1 sieve columns.
- `story_clusters`: Rolling weekly clusters keyed by deterministic `(profile_id, iso_week, canonical_url)` IDs with member item IDs and corroborating links.
- `editorial_evaluations`: Persisted LLM scores, summaries, and category assignments keyed by `(story_id, rubric_hash)` (FK cascade from `story_clusters`) so mid-week re-syncs hit cache while rubric edits invalidate cleanly.
- `weekly_briefings`: Upsertable weekly Top-N snapshots keyed by `(profile_id, iso_week)`.
- `published_story_urls`: Normalized index of canonical + corroborating URLs per `(profile_id, iso_week)` (FK cascade from `weekly_briefings`) supporting `iso_week < target_iso_week` cross-week suppression.
- `sync_watermarks`: Per-`(profile_id, source_id)` last-synced timestamps, fetched counts, and health status.

---

## 6. Static Presentation Contract (`web/public/pulse.json`)

```json
{
  "generated_at": "2026-12-23T15:00:00Z",
  "profiles": [
    {
      "id": "ai-sdlc",
      "name": "AI SDLC Product Pulse",
      "description": "Weekly product launches and practical engineering news across AI-assisted software delivery.",
      "weeks": [
        {
          "iso_week": "2026-W52",
          "date_range": "2026-12-21 – 2026-12-27",
          "total_scanned": 184,
          "total_stories": 62,
          "entries": [
            {
              "rank": 1,
              "headline": "Example: Canonical Story Headline",
              "summary": "2-3 sentence summary of what shipped and why it matters day-to-day.",
              "category": "Coding Agents",
              "substance_score": 0.91,
              "outlet_count": 4,
              "primary_source": "Vendor Blog",
              "url": "https://example.com/announcement",
              "related_links": [
                { "title": "HN Discussion", "url": "https://news.ycombinator.com/item?id=12345" }
              ],
              "published_at": "2026-12-22T14:00:00Z"
            }
          ]
        }
      ]
    }
  ]
}
```
