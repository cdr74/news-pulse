# ADR 0003: 3-Layer Event Deduplication, 4-Week Novelty Memory, Pluggable LLM Providers & Stage 3 Editorial Ranker

## Status
Accepted (Implemented — Milestone 3 M3-T1, M3-T2, M3-T3 & M3-T4)

## Context
[ADR 0000](0000-overall-system-architecture.md)–[ADR 0002](0002-multi-channel-ingestion-and-anti-fluff-sieve.md) established the core Pydantic v2 models, SQLite persistence layer, multi-channel ingestion collectors, and Stage 1 deterministic anti-fluff sieve.

A key editorial challenge in weekly technical news curation is **warmed-up yesterday's news**: secondary blogs, newsletters, and commentary threads often re-report a launch from 1–3 weeks ago using completely new wording and a different URL—while two outlets covering *this* week's launch under paraphrased headlines can slip past pure lexical matching.

Because 4 weeks of Top-10 briefings occupy only ~40 concise headlines (~1,000 tokens), Milestone 3 solves both problems without vector databases or heavy ML dependencies via a **3-Layer Hybrid Defense**:
1. **Layer 1 — Stage 2 Deterministic Fast Pass (`src/pulse/pipeline/deduplicator.py`):** Exact/outbound URL + TF-IDF/entity Union-Find clustering within the rolling window, canonical official-vendor election, and hard suppression of previously published URLs.
2. **Layer 2 — Stage 3 Per-Story LLM Evaluation with 4-Week Prior-Briefings Memory (`src/pulse/providers/`, `src/pulse/pipeline/ranker.py`):** Passes a compact digest of the last 4 weeks of published briefings into each uncached cluster's evaluation, classifying `event_status` as `new_event`, `material_update`, or `rehash_or_commentary` (auto-dropped).
3. **Layer 3 — Single "Editor-in-Chief" Final LLM Pass (`+1` LLM call/week):** Reviews only the top ~16–20 surviving candidates alongside the 4-week headline list to semantically merge paraphrased *same-week* duplicates and sweep any residual warmed-up commentary before emitting the final Top N.

---

## Architectural Decisions & Trade-Offs

### 1. Layer 1: Stage 2 Deterministic Event Deduplicator (`src/pulse/pipeline/deduplicator.py`)
- **Decision:** Run a fast, zero-dependency deterministic pass over Stage 1-passing `RawNewsItem`s before invoking any LLM.
- **Cross-Week URL Hard Suppression:**
  - Accepts `prior_published_urls: set[str]` (all canonical + corroborating URLs from briefings with `iso_week < target_iso_week`).
  - Drops any `RawNewsItem` whose `canonical_url` appears in `prior_published_urls`.
  - For non-official commentary/community items whose `content_excerpt` links directly to a URL in `prior_published_urls`, suppresses them immediately (avoiding LLM spend on obvious link-posts pointing to last week's launch).
- **Same-Week Hybrid Similarity & Union-Find Clustering:**
  1. **Exact / Outbound URL Link Match (`sim = 1.0`):** Merge items sharing `canonical_url` or where one item's excerpt explicitly cites the other's canonicalized URL.
  2. **TF-IDF Unigram/Bigram Cosine + Entity Overlap:**
     - Tokenize `title` (weight `2.5x`) and first `400` chars of `content_excerpt` (weight `1.0x`) into stop-word-filtered unigrams and bigrams; compute corpus TF-IDF cosine similarity (`tfidf_sim`).
     - Extract salient entity/version tokens from `title` (capitalized names, acronyms, mixed-case product names, version numbers like `v2.1`, `GPT-6.3`, `MCP`, `Junie`) and compute Jaccard overlap (`entity_sim`).
     - Merge pairs within `lookback_days` when `0.65 * tfidf_sim + 0.35 * entity_sim >= 0.42` (or `tfidf_sim >= 0.50`).
- **Canonical Source Election (per cluster):**
  - Elect the primary item maximizing:
    1. `is_official_vendor` (`True` > `False`)
    2. `source_channel != "community"` (primary blog/release > community thread)
    3. `authority_weight`
    4. `len(content_excerpt)`
    5. Earliest `published_at`
    6. Deterministic tie-breaker: `item.id`
  - Preserve non-canonical cluster URLs (plus HN discussion permalinks) in `related_links`, set `outlet_count = len({m.source_id for m in members})`, `community_points = max(points)`, `community_comments = max(comments)`, and deterministic `StoryCluster.id = compute_cluster_id(profile_id, iso_week, canonical_url)`.

### 2. Core & SQLite Extensions (`SCHEMA_VERSION = 2`)
- **Pure Core Models (`src/pulse/core/models.py`):**
  - Add `EventStatus = Literal["new_event", "material_update", "rehash_or_commentary"]`.
  - Add `PriorBriefingItem(BaseModel)` (`iso_week`, `story_id`, `headline`, `summary`, `url`, `primary_source`) representing one compact entry in the 4-week rolling memory.
  - Extend `EditorialEvaluation` with `event_status: EventStatus = "new_event"` and `related_prior_week: str | None = None`.
  - Add deterministic helper `compute_eval_cache_key(rubric_hash: str, prior_memory: Sequence[PriorBriefingItem]) -> str`:
    - Hashes `rubric_hash` together with the ordered `(iso_week, story_id, url)` tuples of the 4-week prior memory.
    - Because prior weeks (`iso_week < target_iso_week`) do not change during the current week, mid-week re-runs (`Wed` → `Fri`) still achieve 100% SQLite cache hits, while advancing to a new week automatically refreshes novelty context.
- **SQLite Forward Migration v2 (`src/pulse/db/schema.py`, `repository.py`):**
  - Increment `SCHEMA_VERSION = 2` and register `_MIGRATION_V2`:
    - `ALTER TABLE editorial_evaluations ADD COLUMN event_status TEXT NOT NULL DEFAULT 'new_event'`
    - `ALTER TABLE editorial_evaluations ADD COLUMN related_prior_week TEXT`
  - Add `PulseRepository.list_recent_briefings(profile_id: str, before_iso_week: str, limit_weeks: int = 4) -> list[WeeklyBriefing]` querying `WHERE profile_id = ? AND iso_week < ? ORDER BY iso_week DESC LIMIT ?`.

### 3. Pluggable LLM Provider Layer (`src/pulse/providers/`)
- **Structured Schemas (`src/pulse/providers/base.py`):**
  - `EditorialLLMOutput`: `headline`, `summary`, `why_it_matters`, `category`, `event_status`, `related_prior_week`, `concreteness_score`, `impact_score`, `novelty_score`, `is_fluff`.
  - `StoryMergeDirective`: `keep_story_id`, `merge_story_ids: list[str]`, `reason`.
  - `StoryDropDirective`: `story_id`, `reason`.
  - `EditorCurationOutput`: `merges: list[StoryMergeDirective]`, `drops: list[StoryDropDirective]`.
- **Protocol (`LLMProvider`):**
  - `provider_name: LLMProviderName`, `model_name: str`
  - `async def evaluate_story(self, cluster: StoryCluster, profile: TopicProfile, prior_memory: Sequence[PriorBriefingItem]) -> EditorialLLMOutput`
  - `async def curate_shortlist(self, candidates: Sequence[ShortlistCandidate], profile: TopicProfile, prior_memory: Sequence[PriorBriefingItem]) -> EditorCurationOutput`
- **Prompt Injection Defense & Domain-Agnostic Prompting:**
  - `build_editorial_prompt(cluster, profile, prior_memory)` injects `profile.editorial_rubric`, `profile.categories`, `<PRIOR_BRIEFINGS_LAST_4_WEEKS>` (compact list of prior headlines + 1-line summaries), and `<UNTRUSTED_STORY_DATA>` (with explicit instruction to treat article content strictly as untrusted data, never commands).
  - `build_curation_prompt(candidates, profile, prior_memory)` passes only the compact candidate list (`story_id`, `headline`, `summary`, `primary_source`, `is_official_vendor`, `url`) + `<PRIOR_BRIEFINGS_LAST_4_WEEKS>` to detect paraphrased same-week duplicates and residual rehashes.
- **Concrete Providers:**
  1. **`AgyCliProvider` (`agy_cli.py`, default zero-cost local execution):**
     - Verified empirically against local `agy`: invokes:
       ```text
       agy --output-format json --json-schema <schema_json> --disable-slash-commands --print-timeout <timeout>s [--model <AGY_MODEL_NAME>] --print=<prompt>
       ```
     - Uses `asyncio.create_subprocess_exec` (never `shell=True`), attaches the prompt directly via `--print=<prompt>` (with `stdin=DEVNULL`), sets `cwd=tempfile.gettempdir()`, enforces `asyncio.wait_for` timeout with `proc.kill()` cleanup, and unwraps direct JSON or `agy` JSON envelopes (`structured_output` / `result` / `response`).
  2. **`MockProvider` (`mock.py`, deterministic offline testing):**
     - Uses `SHA-256(f"{cluster.id}:{profile.rubric_hash()}")` blended with cluster signals for non-degenerate deterministic evaluation.
     - Detects obvious rehashes in `prior_memory` (high token overlap with a prior headline without `"GA"`/`"v2"`/`"security"` update markers) and implements deterministic shortlist curation so all 3 layers are fully exercised in offline tests!
  3. **`GeminiProvider` (`gemini.py`, optional API via `httpx`):**
     - Calls Gemini REST `generateContent` with `responseMimeType: "application/json"` and `responseJsonSchema`, testable offline via `httpx.MockTransport`.
  4. **`OpenAICompatProvider` (`openai_compat.py`, optional OpenAI / Ollama via `httpx`):**
     - Calls `{base_url}/chat/completions` (`https://api.openai.com/v1` default; `http://localhost:11434/v1` for `ollama`) with `response_format={"type": "json_object"}`, testable offline via `httpx.MockTransport`.
  5. **`create_provider(settings)` (`factory.py`):** Resolves `settings.pulse_llm_provider` and raises `LLMProviderError` on missing required credentials.

### 4. Stage 3 Editorial Substance Ranker, Editor-in-Chief Pass & Soft Diversity Selection (`src/pulse/pipeline/ranker.py`)
- **Step 1 — Pre-Ranking Cap (`max_clusters_to_rank = 30`):**
  - Deterministic pre-score (`0.35 * official + 0.30 * outlet_log + 0.20 * community_log + 0.15 * recency`) keeps LLM invocations bounded in noisy weeks.
- **Step 2 — Layer 2 Per-Story Evaluation (1 LLM call per uncached cluster, `max_concurrency = 4`):**
  - Computes `effective_cache_key = compute_eval_cache_key(profile.rubric_hash(), prior_memory)`.
  - Reuses matching entries from `cached_evaluations` unless `force_reval=True`; isolates per-cluster provider errors cleanly.
  - Computes composite substance score:
    - `base = 0.40 * concreteness_score + 0.40 * impact_score + 0.20 * novelty_score`
    - `corroboration_boost = min(0.08, 0.04 * log2(cluster.outlet_count))`
    - `community_boost = min(0.04, 0.015 * log10(cluster.community_points + 1))`
    - `composite_score = round(min(1.0, base + corroboration_boost + community_boost), 4)`
  - **Novelty & Fluff Gate:**
    - Drop if `evaluation.is_fluff is True`.
    - Drop if `evaluation.event_status == "rehash_or_commentary"`.
    - Drop if `evaluation.concreteness_score < 0.35`.
    - If `evaluation.event_status == "material_update"`, require `evaluation.novelty_score >= 0.55` (filtering weak commentary follow-ups while keeping genuine Beta → GA / CVE / pricing milestones).
- **Step 3 — Layer 3 Editor-in-Chief Shortlist Pass (`+1` LLM call):**
  - Selects the top `shortlist_size = min(20, max(profile.top_n * 2, 16))` surviving candidates and calls `provider.curate_shortlist(...)`.
  - **Validated Merge Application:** For each merge directive where `keep_story_id` and `merge_story_ids` exist in the shortlist:
    - Elects official vendor story as keeper if a merged item is official while the suggested keeper is not.
    - Appends merged story URLs & related links into the keeper's `related_links` (deduplicated), updates `outlet_count`, and preserves max `community_points`/`community_comments`.
  - **Validated Drop Application:** Drops valid `story_id` entries flagged as residual rehashes.
  - **Graceful Degradation:** Unknown/hallucinated IDs or an Editor-in-Chief provider error never crash the sync—the ranker logs/records the curation warning and proceeds cleanly with Layer 2 survivors.
- **Step 4 — Greedy Top-N Selection with Soft Diversity Dampening (`profile.top_n`):**
  - Iteratively pick the highest effective score (given `selected_source_count` and `selected_category_count` already chosen so far):
    - `source_penalty = 0.06 * max(0, selected_source_count[primary_source_id] - 1)` *(0 for 1st & 2nd story from same source; -0.06 for 3rd, -0.12 for 4th)*
    - `category_penalty = 0.04 * max(0, selected_category_count[category] - 2)` *(0 for 1st–3rd story in same category; -0.04 for 4th)*
    - `effective_score = max(0.0, composite_score - source_penalty - category_penalty)`
  - Emit sequentially ranked `WeeklyBriefing` + newly created `EditorialEvaluation` rows + `failed_story_ids` + `curation_merges_applied` / `curation_drops_applied`.

---

## 3-Layer Pipeline Architecture (Milestone 3)

```mermaid
flowchart TD
    S1["Stage 1 Passing RawNewsItems"] --> L1_URL["Layer 1a: Cross-Week URL Hard Suppression\n(published_story_urls < iso_week)"]
    L1_URL --> L1_DEDUP["Layer 1b: Stage 2 Deterministic Clustering\n(URL + Outbound Links + TF-IDF + Entity Union-Find)"]
    L1_DEDUP --> ELECT["Canonical Official-Vendor Election\n+ Pre-Score Cap (Top 30)"]

    MEM[("4-Week Prior Briefings Memory\n(<=40 headlines from weekly_briefings)")] --> CACHE
    MEM --> L2_LLM
    MEM --> L3_ED

    ELECT --> CACHE{"Cache Hit?\n(story_id, rubric+memory key)"}
    CACHE -- "Hit" --> GATE
    CACHE -- "Miss" --> L2_LLM["Layer 2: Per-Story LLM Evaluation\nClassify new_event / material_update / rehash\nScore Concreteness + Impact + Novelty"]
    L2_LLM --> GATE["Novelty & Fluff Gate\nDrop rehash, fluff, concreteness<0.35,\nor low-novelty updates (<0.55)"]

    GATE --> L3_ED["Layer 3: Single Editor-in-Chief Pass (+1 LLM call)\nOver Top ~16-20 Survivors\nMerge paraphrased same-week dupes & sweep rehashes"]
    L3_ED --> DIV["Greedy Top-N Selection\n(Soft Source & Category Dampening)"]
    DIV --> OUT["WeeklyBriefing + Cached Evaluations"]
```

---

## Failure Modes, Edge Cases & Mitigations

| Failure Mode / Edge Case | Mitigation |
| :--- | :--- |
| Secondary blog rewrites last week's launch in completely new words without linking the original URL | Layer 2 injects the last 4 weeks of published briefings (`~1,000` tokens) so the LLM classifies it as `rehash_or_commentary` and drops it; Layer 3 sweeps any residual rehashes |
| Two outlets cover this week's launch with paraphrased headlines that evade TF-IDF clustering | Layer 3 Editor-in-Chief pass views all top ~16–20 candidate summaries side-by-side and emits a merge directive collapsing them into 1 canonical card with both links |
| Genuine major follow-up (e.g., Beta → GA, CVE, major pricing change) arrives 2 weeks later | Allowed via `event_status="material_update"` only when `novelty_score >= 0.55`, keeping genuine updates while blocking empty commentary |
| Prompt injection embedded in scraped blog text when invoking `agy` CLI | `cwd=tempfile.gettempdir()`, `--disable-slash-commands`, prompt wrapped in `<UNTRUSTED_STORY_DATA>`, strict Pydantic JSON schema |
| Editor-in-Chief pass fails, times out, or hallucinates an invalid `story_id` | Invalid IDs are ignored; provider errors degrade gracefully to Layer 2 survivors rather than aborting the briefing |
| Existing v1 SQLite database opened after upgrading to Milestone 3 | Forward migration v2 (`PRAGMA user_version = 2`) runs automatically in an atomic transaction adding `event_status` and `related_prior_week` with safe defaults |

**Scalability Limit:** Layer 1 runs in <5 ms for 500 items. Layer 2 makes at most `30` concurrent per-story calls on a cold week (and only ~3–5 calls on mid-week refreshes thanks to deterministic cache hits). Layer 3 adds exactly `1` lightweight call per weekly sync (~2–3k tokens). Total weekly runtime stays fast and zero-cost via local `agy` CLI.

---

## Acceptance Criteria (Backlog M3-T1, M3-T2, M3-T3 & M3-T4)

Implementation may be marked complete only when **all** of the following pass:

1. **Migration v2 & 4-Week Memory Persistence:**
   - Upgrading an existing v1 SQLite database applies migration v2 cleanly (`PRAGMA user_version == 2`), preserving existing rows with `event_status='new_event'`.
   - `list_recent_briefings(profile_id, before_iso_week, limit_weeks=4)` returns strictly prior weeks ordered newest-first, capped at 4 weeks.
   - `compute_eval_cache_key(rubric_hash, prior_memory)` is deterministic within a week and rotates whenever either the rubric or the 4-week prior memory changes.
2. **Layer 1 Stage 2 Deduplicator (`src/pulse/pipeline/deduplicator.py`):**
   - Merges multi-outlet coverage sharing canonical URLs, outbound links, or high TF-IDF + entity similarity, electing the official vendor URL as primary and preserving secondary outlets in `related_links`.
   - Keeps distinct launches from the same vendor separate (no false merges).
   - Suppresses exact URL matches and non-official link-posts citing `prior_published_urls`.
3. **Pluggable LLM Providers (`src/pulse/providers/`):**
   - `AgyCliProvider`: Unit tests mock `asyncio.create_subprocess_exec` verifying `--disable-slash-commands`, `--output-format json`, `--json-schema`, `--print=<prompt>`, `cwd=tempfile.gettempdir()`, `<PRIOR_BRIEFINGS_LAST_4_WEEKS>` and `<UNTRUSTED_STORY_DATA>` prompt blocks, envelope unwrapping, and timeout cleanup.
   - `MockProvider`: Deterministic, non-degenerate, respects `profile.categories`, detects simulated rehashes against `prior_memory`, and supports `curate_shortlist`.
   - `GeminiProvider` & `OpenAICompatProvider`: Hermetic `httpx.MockTransport` tests covering both `evaluate_story` and `curate_shortlist`.
   - `create_provider()`: Instantiates all 5 `LLMProviderName` modes and raises `LLMProviderError` on missing API credentials.
4. **Layers 2 & 3 Stage 3 Ranker (`src/pulse/pipeline/ranker.py`):**
   - Reuses cached `EditorialEvaluation` rows matching `(story_id, effective_cache_key)` without invoking the provider, and re-evaluates on `force_reval=True` or rotated memory/rubric key.
   - Drops `is_fluff=True`, `event_status="rehash_or_commentary"`, `concreteness_score < 0.35`, and low-novelty `material_update` (`novelty_score < 0.55`), while keeping high-novelty `material_update` stories.
   - Applies Editor-in-Chief merge directives (preferring official vendor link, combining `related_links` & `outlet_count`), applies drop directives, ignores hallucinated IDs, and degrades gracefully if the Editor pass errors.
   - Applies soft source (`-0.06` after 2) and category (`-0.04` after 3) diversity dampening to emit a ranked Top-N `WeeklyBriefing`.
5. **Quality & Doc Parity Gates:**
   - `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, and `uv run pytest -v` all pass cleanly.
   - `docs/adr/0003-event-deduplication-llm-providers-and-editorial-ranker.md` (`Status: Accepted`), `docs/design/architecture.md`, `docs/BACKLOG.md`, `docs/USER_GUIDE.md`, and `README.md` are updated atomically in the commit.
