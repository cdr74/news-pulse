# ADR 0002: Multi-Channel Product Ingestion & Stage 1 Deterministic Anti-Fluff Sieve

## Status
Accepted (Implemented — Milestone 2 M2-T1, M2-T2 & M2-T3)

## Context
[ADR 0000](0000-overall-system-architecture.md) and [ADR 0001](0001-core-schemas-profiles-and-sqlite-persistence.md) established the pure Pydantic v2 domain schemas, YAML Topic Profile loader, and SQLite repository (`data/pulse.db`).

Milestone 2 builds the top of the editorial funnel:
1. **Asynchronous Multi-Channel Collectors** (`src/pulse/ingestion/`) supporting three declarative source channels (`rss`, `github_releases`, `community`) with per-source fault isolation, bounded concurrency, polite timeouts/retries, and watermark tracking.
2. **Stage 1 Deterministic Anti-Fluff & Relevance Sieve** (`src/pulse/pipeline/sieve.py`) that filters off-topic noise, clickbait listicles, funding-only PR, and vague teasers purely from Topic Profile regex rules—without penalizing concrete official vendor product announcements.

### Empirical Calibration Probe Summary (`profiles/ai-sdlc.yaml`, 2026-12-23)
Per the Empirical Calibration Sanction in `AGENTS.md`, a non-mutating read-only HTTP probe was executed against all 10 enabled seed sources in [`profiles/ai-sdlc.yaml`](../../profiles/ai-sdlc.yaml):

| Observation | Root Cause | Design Consequence in ADR-0002 |
| :--- | :--- | :--- |
| All 9 RSS/Atom feeds returned HTTP 200 and parsed with stdlib `xml.etree.ElementTree` | Feeds follow standard RSS 2.0 or Atom 1.0 | Zero need for external `feedparser`; pure stdlib XML parser + lightweight entity/control-char sanitization fallback |
| `developers.googleblog.com` omits `<pubDate>` on `<item>` elements | Custom RSS generator emits only `<title>`, `<link>`, `<description>`, `<guid>` | Collector falls back to `fetched_at` (UTC) when no date tag exists; SQLite `upsert_raw_items` preserves first-seen `published_at` so items age out cleanly after `lookback_days` |
| `hn-ai-sdlc` returned `0` hits for `"a" OR "b" OR ...` | HN Algolia `search_by_date` treats `OR` as a literal token rather than boolean disjunction | Support `queries: list[str]` in `SourceConfig.query_params`, fan out sequentially/politely per query, apply `numericFilters` (`created_at_i`, `points`) + `restrictSearchableAttributes=title,url`, and deduplicate by `objectID` / canonical URL |
| HN `Ask HN` / `Tell HN` / `Show HN` self-posts return `url: null` | Discussion-only HN threads have no external URL | Fall back to `https://news.ycombinator.com/item?id={objectID}` |
| General vendor blogs (Cloudflare, JetBrains, GitHub, InfoQ) mix on-topic launches with unrelated engineering posts (BGP outages, founder interviews, office openings) | Broad engineering feeds publish across many product lines | Stage 1 evaluates `title` + HTML-stripped `content_excerpt` (up to 2,000 chars) against profile-defined `relevance_rules` (`required_any_patterns`, optional `required_all_patterns`, `negative_title_patterns`) and `fluff_rules.drop_patterns` |

---

## Architectural Decisions & Trade-Offs

### 1. Collector Protocol & Resilient Async Orchestration (`src/pulse/ingestion/`)
- **Decision:** Define a typed `BaseCollector(Protocol)` and a central `IngestionOrchestrator` accepting an injected `httpx.AsyncClient` (enabling 100% deterministic offline tests via `httpx.MockTransport`).
- **Interfaces:**
  - `CollectorOutcome(BaseModel)` (or frozen dataclass): `source_id`, `items: list[RawNewsItem]`, `status: SyncStatus` (`"ok"` | `"error"`), `error: str | None`, `latest_published_at: datetime | None`.
  - `BaseCollector.fetch(source: SourceConfig, profile_id: str, since: datetime, now: datetime, client: httpx.AsyncClient) -> list[RawNewsItem]`.
  - `IngestionOrchestrator.ingest_profile(profile: TopicProfile, since: datetime, now: datetime | None = None) -> IngestionBatch`:
    - Runs all `profile.enabled_sources()` concurrently bounded by `asyncio.Semaphore(max_concurrency)` (default `5`).
    - **Per-Source Fault Isolation:** Any `httpx.HTTPError`, timeout, XML parse failure, or malformed JSON payload on one source is caught, logged as a structured `CollectorOutcome(status="error", error=...)`, and recorded to `sync_watermarks`—never aborting the remaining sources in the weekly sync.
    - **Polite HTTP Policy:** Identify with `User-Agent: news-pulse/0.1 (+https://github.com/cdr74/news-pulse)`, enforce bounded timeout (`15.0s` default), follow redirects, and retry transient `429`/`502`/`503`/`504` responses up to 2 times with bounded exponential backoff (respecting `Retry-After` when present, disabled or zero-delay injectable in tests).
    - **Window Filtering:** Collectors filter out items strictly older than `since` (except dateless items falling back to `now`) so historical archives (e.g., `openai-news` with 1,490 RSS entries) do not flood `raw_items`.

### 2. Stdlib XML RSS/Atom Collector (`src/pulse/ingestion/rss.py`)
- **Decision:** Parse RSS 2.0, RSS 1.0/RDF, and Atom 1.0 feeds using Python's standard library `xml.etree.ElementTree` + `email.utils.parsedate_to_datetime` + `datetime.fromisoformat`.
- **Parsing Rules:**
  - **XML Sanitization Fallback:** Attempt `ET.fromstring(xml_text)` first. If `ET.ParseError` occurs (e.g., unescaped `&` or stray control bytes in real-world feeds), strip illegal XML 1.0 control characters and escape bare `&` entities before retrying once; if still malformed, raise `FeedParseError` so the orchestrator isolates the source cleanly.
  - **Field Extraction:**
    - *RSS `<item>`:* `title`, `link` (fallback `guid` if valid HTTP(S) URL), excerpt preferring `<content:encoded>` then `<description>`, date checking `<pubDate>` then `<dc:date>` then `<atom:published>` / `<atom:updated>`.
    - *Atom `<entry>`:* `title`, `<link rel="alternate" href="..."/>` (fallback first `<link href="..."/>`), excerpt preferring `<summary>` or `<content>`, date checking `<published>` then `<updated>`.
  - **HTML Stripping & Excerpt Normalization:** Use stdlib `html.parser.HTMLParser` (plus `html.unescape`) to strip HTML tags/scripts/styles, collapse whitespace, and truncate cleanly to `2,000` characters.
  - **Date Handling:** Convert RFC-2822 or ISO-8601 dates to UTC-aware `datetime` (treating naive feed dates explicitly as UTC rather than crashing). If no date tag exists (e.g., `developers.googleblog.com`), fall back to `now` (`fetched_at`).
- **Trade-Off:** Zero external parsing dependencies and clean `mypy --strict` typing vs. slightly less tolerance for severely broken non-XML HTML pages pretending to be RSS (mitigated by per-source fault isolation).

### 3. GitHub Releases REST Collector (`src/pulse/ingestion/github_releases.py`)
- **Decision:** Query the GitHub REST API (`GET https://api.github.com/repos/{owner}/{repo}/releases` or the configured `source.url`) using `Accept: application/vnd.github+json` and optional `Authorization: Bearer <GITHUB_TOKEN>` when configured in `PulseSettings`.
- **Filtering & Normalization:**
  - Always skip `draft: true` releases.
  - Skip `prerelease: true` releases by default unless `source.query_params.get("include_prereleases") is True`.
  - Respect `per_page` (default `20`, capped `1..100`).
  - Title format: `"{source.name}: {release_name or tag_name}"` (avoiding redundant prefix if `release_name` already starts with the repo/product name).
  - Canonical URL: `html_url` of the release.
  - Excerpt: Markdown release body stripped/collapsed to `2,000` chars.
  - Published timestamp: `published_at` (fallback `created_at`), normalized to UTC.
  - Rate-limit awareness: Surface clear error message on HTTP `403`/`429` when `X-RateLimit-Remaining == "0"`, advising operators to configure `GITHUB_TOKEN`.

### 4. Community / HackerNews Algolia Collector (`src/pulse/ingestion/community.py`)
- **Decision:** Query HN Algolia `search_by_date` (or configured community API URL) supporting both single `query: str` and multi-query fan-out via `queries: list[str]` in `source.query_params`.
- **Schema Extension (Backward-Compatible Core Update):**
  - Extend `SourceConfig.query_params` in `src/pulse/core/models.py` from `dict[str, str | int | float | bool]` to `dict[str, str | int | float | bool | list[str]]` so declarative profiles can specify `queries: ["claude code", "github copilot", ...]` natively.
- **Query & Deduplication Rules:**
  - Pass server-side `tags` (default `"story"`), `hitsPerPage` (default `30`), `restrictSearchableAttributes=title,url`, `typoTolerance=false` (preventing fuzzy noise such as `"mcp"` matching `"mapped"`), and `numericFilters=created_at_i>{since_ts}` (plus `,points>={min_points}` when `min_points > 0`).
  - Deduplicate hits across fanned-out queries by `objectID` and canonical URL, retaining the highest `points`/`num_comments`.
  - For external-link stories (`hit["url"]` present), set `canonical_url = hit["url"]` and preserve HN discussion context (and HN permalink in excerpt/metadata if needed; Stage 2 deduplicator in Milestone 3 will also pair HN threads with matching official blog posts). For self-posts (`Ask HN`/`Show HN`/`Tell HN` where `url` is `null`/empty), set `canonical_url = f"https://news.ycombinator.com/item?id={object_id}"`.
  - Populate `EngagementMetrics(points=hit["points"], comments=hit["num_comments"])`.

### 5. Stage 1 Deterministic Anti-Fluff & Relevance Sieve (`src/pulse/pipeline/sieve.py`)
- **Decision:** Build a fast, 100% profile-driven, deterministic Stage 1 filter (`AntiFluffSieve(profile: TopicProfile)`) emitting a `SieveResult` for every `RawNewsItem`.
- **Core Schema Refinement (Backward-Compatible):**
  - Add optional `required_all_patterns: list[str] = Field(default_factory=list)` to `RelevanceRules` in `src/pulse/core/models.py` (default empty, compiled-validated) so profiles can express both OR-group matching (`required_any_patterns`) and AND-group matching (`required_all_patterns`) declaratively.
- **Deterministic Evaluation Pipeline (Order of Rules):**
  1. **Hard Negative Title Reject (`relevance_rules.negative_title_patterns`):**
     - Matched case-insensitively against `item.title`. Any match sets `passed = False`, `fluff_score = 1.0`, and records reason `"negative_title:<pattern>"`.
  2. **Hard Anti-Fluff Drop (`fluff_rules.drop_patterns`):**
     - Matched case-insensitively against `f"{item.title}\n{item.content_excerpt}"`. Any match sets `passed = False`, `fluff_score = 1.0`, and records reason `"fluff_pattern:<pattern>"`.
  3. **Relevance Anchor Check (`relevance_rules.required_any_patterns` & `required_all_patterns`):**
     - Combined searchable text: `f"{item.title}\n{item.content_excerpt}"` (with title matches weighted higher than excerpt-only matches).
     - If `required_all_patterns` is non-empty, **every** pattern must match at least once; otherwise `passed = False`, `relevance_score = 0.0`, reason `"missing_required_all"`.
     - If `required_any_patterns` is non-empty, **at least one** pattern must match; otherwise `passed = False`, `relevance_score = 0.0`, reason `"no_relevance_match"`.
     - When relevance passes, compute deterministic `relevance_score` in `[0.35, 1.0]`:
       - Base `0.45` for matching excerpt + `0.25` bonus if any relevance pattern matches `item.title` + `0.15` bonus for multiple distinct pattern hits (scaled smoothly) + `0.15` bonus if `item.is_official_vendor` is `True` (clamped to `1.0`).
       - Note: Official vendor items are **never** penalized, and still obey `relevance_rules` + `fluff_rules` so unrelated blog posts from multi-product vendors (e.g., Cloudflare BGP outages, JetBrains founder interviews) are cleanly filtered out.
  4. **Soft Anti-Fluff Heuristics (Domain-Agnostic):**
     - Accumulate soft `fluff_score` in `[0.0, 1.0]` for universal clickbait/thin-teaser signals:
       - `+0.35` if title contains excessive exclamation/clickbait punctuation (`!{2,}` or `\?!`) or ALL-CAPS shouting (`>= 3` consecutive 4+ letter uppercase words).
       - `+0.35` if `content_excerpt` is empty AND title matches vague teaser framing (`\b(?:coming soon|stay tuned|sneak peek|waitlist now open)\b`).
       - Drop if `fluff_score >= 0.70` (reason `"soft_fluff_threshold"`).
- **Seed Profile Calibration (`profiles/ai-sdlc.yaml`):**
  - Update `hn-ai-sdlc` to use `queries: ["claude code", "github copilot", "coding agent", "cursor ide", "mcp server", "llm eval"]` (replacing the non-functional `OR` query string).
  - Add 2 concrete `github_releases` seed sources (e.g., `anthropics/claude-code` and `openai/codex`) to validate the GitHub Releases channel end-to-end.
  - Refine `relevance_rules` in `profiles/ai-sdlc.yaml` based on the empirical probe (ensuring `anthropic`, `junie`, `gemma`, `harness`, `sandbox`, `benchmark`, `coding agent` are recognized, and corporate PR like `"opening an? .* office"` is excluded in `negative_title_patterns`).

---

## Component Flow (Milestone 2)

```mermaid
flowchart LR
    PROF["TopicProfile YAML"] --> ORCH["IngestionOrchestrator\n(Bounded Async Semaphore)"]
    ORCH --> RSS["RssAtomCollector\n(stdlib ElementTree)"]
    ORCH --> GH["GitHubReleasesCollector\n(GitHub REST API)"]
    ORCH --> HN["CommunityCollector\n(HN Algolia Multi-Query)"]

    RSS & GH & HN --> ITEMS["Normalized RawNewsItems\n(UTC + Canonical URL + Deterministic ID)"]
    ORCH --> WM["SyncWatermarks\n(ok / error isolation)"]

    ITEMS --> SIEVE["Stage 1: AntiFluffSieve\n(Profile Regex + Soft Fluff Score)"]
    SIEVE --> DB[("SQLite PulseRepository\nraw_items + sync_watermarks")]
    WM --> DB
```

---

## Failure Modes, Edge Cases & Mitigations

| Failure Mode / Edge Case | Mitigation |
| :--- | :--- |
| Feed URL returns HTTP 403/404/500 or times out | Bounded retry on transient 429/5xx; per-source exception isolation writes `last_status="error"` watermark and continues remaining sources |
| Real-world RSS XML has unescaped `&` or stray control chars | Sanitization fallback retries XML parse once before failing the single source cleanly |
| Feed omits `<pubDate>` (observed on `developers.googleblog.com`) | Collector assigns `published_at = fetched_at`; SQLite upsert preserves original `published_at` on subsequent syncs |
| Feed contains 1,000+ historical items (observed on `openai-news`) | Collector discards entries with `published_at < since` prior to returning `RawNewsItem`s |
| GitHub REST API hits unauthenticated 60 req/hr limit | Optional `GITHUB_TOKEN` bearer header + explicit rate-limit error diagnostic in watermark |
| HN Algolia returns `url: null` for self-posts or fuzzy off-topic hits | Fallback permalink `news.ycombinator.com/item?id=...`, `typoTolerance=false`, `restrictSearchableAttributes=title,url`, plus Stage 1 word-boundary sieve |
| Multi-product vendor blog publishes off-topic post (BGP outage, HR/office PR) | Official vendor items still run through `relevance_rules` and `negative_title_patterns` without anti-vendor penalty |

**Scalability Limit:** Bounded concurrency (`5` sources in parallel) with `15s` per-request timeout completes a 12-source profile sync in ~2–5 seconds. Stage 1 regex evaluation processes 1,000 items in <20 ms with precompiled patterns.

---

## Acceptance Criteria (Backlog M2-T1, M2-T2 & M2-T3)

Implementation may be marked complete only when **all** of the following pass:

1. **Core Schema Updates:**
   - `SourceConfig.query_params` accepts `list[str]` values alongside scalar primitives; `RelevanceRules` supports optional `required_all_patterns` with load-time regex validation.
   - `src/pulse/core/` retains zero imports from downstream layers.
2. **Hermetic Collector Tests (`httpx.MockTransport` — zero live network calls):**
   - **RSS/Atom (`rss.py`):** Parses RSS 2.0 (`<content:encoded>`, `<description>`, `<pubDate>`, `<dc:date>`), Atom 1.0 (`<link rel="alternate">`, `<published>`, `<updated>`), dateless items (`fetched_at` fallback), HTML stripping, window filtering (`since`), and malformed-XML sanitization fallback.
   - **GitHub Releases (`github_releases.py`):** Parses GitHub REST JSON, skips drafts and prereleases (unless `include_prereleases: true`), attaches `Authorization: Bearer` when `github_token` is supplied, and surfaces clear rate-limit errors.
   - **Community / HN Algolia (`community.py`):** Fans out `queries: list[str]`, applies `numericFilters` (`created_at_i`, `points`) and `typoTolerance=false`, deduplicates overlapping hits keeping max engagement, and handles `url: null` self-posts via HN item permalink.
   - **Orchestrator (`orchestrator.py`):** Verifies per-source fault isolation (one failing/500/timeout source produces an `error` watermark while healthy sources still succeed), bounded concurrency, and retry on HTTP 429/503.
3. **Stage 1 Anti-Fluff Sieve (`src/pulse/pipeline/sieve.py`):**
   - Deterministic, domain-agnostic (zero hardcoded AI SDLC keywords in `src/pulse/`).
   - Unit tests against curated realistic samples (drawn from the live probe: concrete vendor launches, practitioner reports, off-topic vendor posts, corporate office/funding PR, clickbait listicles, vague teasers) achieve high precision and recall.
4. **Calibrated Seed Profile (`profiles/ai-sdlc.yaml`):**
   - Loads cleanly via `load_profile("ai-sdlc", Path("profiles"))` with updated HN `queries` list, GitHub Releases sources, and calibrated sieve patterns.
5. **Quality & Doc Parity Gates:**
   - `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, and `uv run pytest -v` all pass cleanly.
   - `docs/adr/0002-multi-channel-ingestion-and-anti-fluff-sieve.md` (`Status: Accepted`), `docs/design/architecture.md`, `docs/BACKLOG.md`, `docs/USER_GUIDE.md`, and `README.md` are updated atomically in the commit.
