# System Design & Architecture: News Pulse

## 1. System Overview

**News Pulse** is a domain-agnostic weekly product and engineering news briefing engine. Given a declarative **Topic Profile** (`profiles/<profile>.yaml`), it ingests recent announcements, changelogs, engineering posts, and community discussions, removes marketing fluff, deduplicates multi-outlet coverage of the same event within a rolling 7-day window, and ranks a **Top N Weekly Briefing** with concise actionable summaries and canonical source links.

---

## 2. Package & Component Boundaries

```text
src/pulse/
├── core/            # Pure Pydantic v2 models (`models.py`), URL canonicalizer (`urls.py`), `PulseSettings` (`config.py`), YAML loader (`profiles.py`)
├── db/              # Stdlib `sqlite3` persistence layer (`schema.py` v3 `PRAGMA user_version` migrations, `repository.py`)
├── ingestion/       # Async collectors (`base.py`, `rss.py`, `github_releases.py`, `community.py`) + fault-isolated `orchestrator.py`
├── pipeline/        # 3-stage editorial pipeline (`sieve.py`, `deduplicator.py`, `ranker.py`) + dynamic multi-week `runner.py`
├── providers/       # Pluggable LLMProvider adapters (`base.py`, `agy_cli.py`, `mock.py`, `gemini.py`, `openai_compat.py`, `factory.py`)
└── presentation/    # Click + Rich CLI (`cli.py`), atomic JSON exporter (`exporter.py`), Jinja2 Markdown renderer (`markdown.py`), safe Git publisher (`publisher.py`)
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
| `EditorialEvaluation` | Structured LLM assessment cached by `(story_id, rubric_hash)` | `story_id`, `rubric_hash` (rubric + 4-week memory key), `provider_name`, `model_name`, `headline`, `summary`, `why_it_matters`, `category`, `event_status`, `related_prior_week`, `concreteness_score`, `impact_score`, `novelty_score`, `composite_score`, `is_fluff`, `evaluated_at` |
| `PriorBriefingItem` | Compact entry from the last 4 weeks of briefings for novelty memory | `iso_week`, `story_id`, `headline`, `summary`, `url`, `primary_source` |
| `WeeklyBriefing` | Published Top-N weekly digest upserted per `(profile_id, iso_week)` | `profile_id`, `profile_name`, `iso_week`, `window_start`, `window_end`, `generated_at`, `total_ingested`, `total_passed_sieve`, `total_clusters`, `entries: list[BriefingEntry]` |
| `SyncWatermark` | Per-`(profile_id, source_id)` ingestion watermark & status | `profile_id`, `source_id`, `last_synced_at`, `last_item_published_at`, `items_fetched`, `last_status`, `last_error` |
| `ProfileSyncState` | Per-profile authoritative dynamic lookback cursor (ADR-0005) | `profile_id`, `last_sync_at`, `last_iso_week`, `last_mode` (`init` \| `sync`), `updated_at` |

---

## 4. Editorial Scoring, 3-Layer Anti-Rehash & Ranking Model (Locked in ADR-0003)

1. **Layer 1 (Stage 2 Deterministic Deduplicator):** Hard-suppresses prior published URLs (and non-official link-posts citing them), then clusters same-week coverage via outbound URL citations + TF-IDF unigram/bigram cosine + title entity Jaccard (Union-Find), electing the official vendor URL as primary.
2. **Layer 2 (Stage 3 Per-Story Evaluation with 4-Week Prior Memory):**
   - Evaluates up to top `30` pre-scored uncached clusters concurrently (`concurrency = 4`), injecting up to 4 weeks of compact prior headlines/summaries (`PriorBriefingItem`) into the prompt.
   - **Composite Substance Score:**
     - **Concreteness (`40%`)** + **Day-to-Day Impact (`40%`)** + **Novelty (`20%`)**
     - **Corroboration Boost:** `min(0.08, 0.04 * log2(outlet_count))`
     - **Community Boost:** `min(0.04, 0.015 * log10(community_points + 1))`
   - **Novelty & Fluff Gate:** Drops `is_fluff=True`, `event_status="rehash_or_commentary"`, `concreteness_score < 0.35`, and `material_update` stories with `novelty_score < 0.55`.
3. **Layer 3 (Single Editor-in-Chief Final Pass, `+1` LLM call/week):**
   - Reviews top `16–20` surviving candidates side-by-side with the 4-week memory to semantically merge paraphrased *same-week* duplicates (promoting official links and appending merged URLs to `related_links`) and sweep residual rehashes—degrading gracefully on errors.
4. **Top-N Diverse Selection:** Greedy selection applying soft dampening (`-0.06` per extra story from the same source after 2; `-0.04` per extra story in the same category after 3) to emit Top `profile.top_n`.

---

## 5. SQLite Persistence Schema (`data/pulse.db` — Locked in ADR-0001, ADR-0003 & ADR-0005)

Managed via Python standard-library `sqlite3` (WAL mode, foreign keys enforced) and forward-only `PRAGMA user_version` migrations (`SCHEMA_VERSION = 3`):

- `raw_items`: Deduplicated by `UNIQUE(profile_id, canonical_url)` with UTC timestamps, engagement counters, and preserved Stage 1 sieve columns.
- `story_clusters`: Rolling weekly clusters keyed by deterministic `(profile_id, iso_week, canonical_url)` IDs with member item IDs and corroborating links.
- `editorial_evaluations`: Persisted LLM scores, summaries, `event_status`, `related_prior_week`, and category assignments keyed by `(story_id, rubric_hash)` where `rubric_hash` combines the profile rubric and 4-week prior memory fingerprint (FK cascade from `story_clusters`).
- `weekly_briefings`: Upsertable weekly Top-N snapshots keyed by `(profile_id, iso_week)` (queried via `list_recent_briefings(..., limit_weeks=4)` to build 4-week novelty memory).
- `published_story_urls`: Normalized index of canonical + corroborating URLs per `(profile_id, iso_week)` (FK cascade from `weekly_briefings`) supporting `iso_week < target_iso_week` cross-week URL suppression.
- `sync_watermarks`: Per-`(profile_id, source_id)` last-synced timestamps, fetched counts, and health status.
- `profile_sync_state`: Authoritative per-`profile_id` dynamic lookback cursor (`last_sync_at`, `last_iso_week`, `last_mode`) supporting `pulse init` scoped purges and dynamic multi-week `pulse sync` continuation.

---

## 6. Static Presentation Contract (`web/public/pulse.json` — Locked in ADR-0004)

```json
{
  "schema_version": "1.0",
  "generated_at": "2026-12-23T15:00:00Z",
  "profiles": [
    {
      "id": "ai-sdlc",
      "name": "AI SDLC Product Pulse",
      "description": "Weekly product launches and practical engineering news across AI-assisted software delivery.",
      "categories": ["Coding Agents & IDEs", "Models & APIs"],
      "weeks": [
        {
          "iso_week": "2026-W52",
          "date_range": "2026-12-16 – 2026-12-23",
          "generated_at": "2026-12-23T15:00:00Z",
          "total_scanned": 184,
          "total_passed_sieve": 78,
          "total_stories": 42,
          "entries": [
            {
              "rank": 1,
              "story_id": "abc123def456...",
              "headline": "Example: Canonical Story Headline",
              "summary": "2-3 sentence summary of what shipped.",
              "why_it_matters": "Practical day-to-day impact for engineering teams.",
              "category": "Coding Agents & IDEs",
              "substance_score": 0.91,
              "outlet_count": 4,
              "primary_source": "Vendor Blog",
              "is_official_vendor": true,
              "url": "https://example.com/announcement",
              "related_links": [
                {
                  "title": "HN Discussion",
                  "url": "https://news.ycombinator.com/item?id=12345",
                  "source_name": "HackerNews"
                }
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
