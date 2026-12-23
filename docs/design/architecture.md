# System Design & Architecture: News Pulse

## 1. System Overview

**News Pulse** is a domain-agnostic weekly product and engineering news briefing engine. Given a declarative **Topic Profile** (`profiles/<profile>.yaml`), it ingests recent announcements, changelogs, engineering posts, and community discussions, removes marketing fluff, deduplicates multi-outlet coverage of the same event within a rolling 7-day window, and ranks a **Top N Weekly Briefing** with concise actionable summaries and canonical source links.

---

## 2. Package & Component Boundaries

```text
src/pulse/
├── core/            # Pure Pydantic v2 models, TopicProfile schema, config, watermarks (zero DB/network imports)
├── db/              # Lightweight SQLite persistence layer & repository (data/pulse.db)
├── ingestion/       # Async collectors (RSS/Atom, GitHub Releases/Changelogs, HN Algolia) + BaseIngestor protocol
├── pipeline/        # 3-stage editorial pipeline (AntiFluffSieve, EventDeduplicator, EditorialRanker)
├── providers/       # Pluggable LLMProvider adapters (AgyCliProvider, GeminiProvider, OpenAICompatProvider, MockProvider)
└── presentation/    # Click + Rich CLI (`pulse`), JSON exporter (`pulse.json`), Markdown weekly digest generator
```

### Boundary Invariants
1. `src/pulse/core/` has **zero** imports from `db/`, `ingestion/`, `providers/`, or `presentation/`.
2. All domain knowledge (source feeds, category tags, hype/fluff regexes, LLM editorial rubric) lives in `profiles/*.yaml`, never hardcoded in `src/pulse/`.
3. `web/` is a strictly decoupled static SPA reading `web/public/pulse.json` with zero backend API runtime requirement.

---

## 3. Core Domain Schemas (Pydantic v2 Contracts)

| Schema | Role | Key Fields |
| :--- | :--- | :--- |
| `TopicProfile` | Declarative subject configuration loaded from `profiles/*.yaml` | `id`, `name`, `description`, `top_n` (default `10`), `lookback_days` (default `7`), `categories`, `sources`, `relevance_rules`, `fluff_rules`, `editorial_rubric` |
| `RawNewsItem` | Normalized item emitted by an ingestor | `id`, `profile_id`, `source_id`, `source_type`, `is_official_vendor`, `url`, `title`, `content_excerpt`, `published_at`, `engagement` (`points`, `comments`) |
| `SieveResult` | Output of Stage 1 deterministic anti-fluff filter | `item_id`, `passed`, `fluff_score` (`0..1`), `relevance_score` (`0..1`), `reasons` |
| `StoryCluster` | Deduplicated real-world event within a 7-day window | `id`, `profile_id`, `iso_week`, `canonical_url`, `canonical_title`, `primary_source_name`, `member_items`, `outlet_count`, `community_points` |
| `EditorialEvaluation` | Structured LLM assessment of a `StoryCluster` | `story_id`, `headline`, `summary` (2–3 sentences), `why_it_matters`, `category`, `concreteness_score`, `impact_score`, `novelty_score`, `composite_score`, `is_fluff` |
| `WeeklyBriefing` | Published Top-N weekly digest for a profile | `profile_id`, `profile_name`, `iso_week`, `generated_at`, `total_ingested`, `total_clusters`, `entries: list[BriefingEntry]` |

---

## 4. Editorial Scoring & Ranking Model (Baseline — To Be Calibrated in ADR-0003)

For each deduplicated `StoryCluster`:
- **Concreteness (`40%`):** Did something concrete ship (GA feature, model/API release, pricing/security/governance change, reproducible engineering post-mortem) vs. teaser/vaporware?
- **Day-to-Day Impact (`40%`):** Does this directly affect practitioner workflows, tooling decisions, team productivity, or enterprise risk?
- **Novelty (`20%`):** Genuine step-change vs. routine minor patch release?
- **Corroboration Boost:** Modest logarithmic bonus when multiple independent outlets + community discussions cover the same event, preventing both single-blog spam and echo-chamber over-weighting.
- **Top-N Selection:** Sort passing stories by final score descending (applying category diversity dampening if one vendor/subtopic dominates) and emit the **Top N** (configurable per profile, default `10`).

---

## 5. SQLite Persistence Schema (`data/pulse.db`)

- `raw_items`: Deduplicated by `(profile_id, url)` with fetch timestamp, source metadata, and Stage 1 pass/drop status.
- `story_clusters`: Rolling weekly clusters linking canonical URLs and member `raw_items`.
- `editorial_evaluations`: Persisted LLM scores, summaries, and category assignments per `story_id` (enabling idempotent re-ranking without redundant LLM calls).
- `weekly_briefings`: Published immutable/updatable snapshots keyed by `(profile_id, iso_week)`.
- `sync_watermarks`: Per-`(profile_id, source_id)` last-synced timestamps.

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
