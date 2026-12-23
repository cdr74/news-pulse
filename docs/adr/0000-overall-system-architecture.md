# ADR 0000: Macro System Architecture & Profile-Driven Editorial Pipeline

## Status
Accepted (Baseline Architectural Charter)

## Context
Professionals working in fast-moving technical domains (starting with **AI-assisted SDLC tooling**) face daily information overload across official vendor announcements, release changelogs, engineering blogs, and community aggregators (HackerNews, Lobsters). Existing long-horizon technology radars optimize for 6–18 month adoption rigor (academic benchmarks, open-source star maturity, anti-vendor penalties) and deliberately penalize product launch announcements.

`news-pulse` addresses the complementary **tactical weekly briefing** problem:
- Scan product announcements, changelogs, engineering blogs, and community feeds for a configurable subject.
- Weed out marketing fluff, vague teasers, clickbait listicles, and repackaged commentary.
- Collapse multi-outlet coverage of the same launch into **one canonical story** within a 7-day window.
- Deliver a crisp **Top N of the Week** briefing (headline, concise practical summary, category tag, and canonical source link) via a static reader web UI and weekly Markdown digest.

Critically, the platform must be **subject-agnostic**: AI SDLC is the initial reference profile (`profiles/ai-sdlc.yaml`), while any other subject can be tracked by adding a new YAML profile without changing core Python or frontend code.

---

## Architectural Decisions & Trade-Offs

### 1. Standalone Repository & Zero-Container SQLite Persistence
- **Decision:** Build `news-pulse` as an independent lightweight repository backed by embedded **SQLite** (`data/pulse.db`) rather than PostgreSQL + `pgvector`.
- **Rationale:**
  - Weekly news stories have a short 7-day clustering window (~100–500 raw items/week), where in-memory cosine similarity over lightweight normalized vectors (or hybrid lexical/concept feature hashing) executes in milliseconds without requiring a vector database daemon.
  - Eliminates Podman/Docker startup friction so weekly runs (`pulse sync`) work identically on Linux, WSL2, macOS, and CI runners.
- **Trade-Off / Limit:** Not designed for million-row historical vector search across multi-year corpora. If corpus scale ever exceeds ~100k items, SQLite FTS5 or an optional external vector store can be introduced behind the repository protocol.

### 2. Declarative YAML Topic Profiles (`profiles/*.yaml`)
- **Decision:** Externalize all domain-specific feeds, inclusion/exclusion rules, anti-fluff indicators, category taxonomies, and LLM editorial scoring criteria into declarative profile files validated by Pydantic v2 (`TopicProfile`).
- **Rationale:** Keeps `src/pulse/` 100% generic so operators can run `pulse sync --profile ai-sdlc` or `pulse sync --profile cloud-infra` from the same installation.
- **Trade-Off:** Requires a strict schema contract and validation command so malformed profile YAML fails fast with actionable error messages.

### 3. Purpose-Built 3-Stage Editorial Pipeline
Unlike long-horizon technology radars, product announcements are primary signals rather than noise:

```mermaid
flowchart TD
    PROFILE["Topic Profile YAML\n(profiles/<name>.yaml)"] --> FETCH

    subgraph S0["Ingestion (Watermark / 7-Day Window)"]
        FETCH["Async Collectors\n(RSS / Atom / Changelogs / HN Algolia)"]
    end

    subgraph S1["Stage 1: Deterministic Anti-Fluff Sieve"]
        SIEVE["Token-Boundary Relevance + Anti-Fluff Rules\nDrop teasers, funding-only PR, clickbait listicles\nKeep concrete launches & practitioner reports"]
    end

    subgraph S2["Stage 2: 7-Day Event Deduplication"]
        DEDUP["Story Clustering within Rolling 7-Day Window\nCollapse N outlets -> 1 StoryCluster\nElect Official Source as Canonical Link\nTrack Independent Outlet Count as Buzz Signal"]
    end

    subgraph S3["Stage 3: Editorial Substance Ranker (Pluggable LLM)"]
        RANK["Evaluate Concreteness + Day-to-Day Impact + Novelty\nSynthesize Subject + 2-3 Sentence Practical Summary\nSelect Top N (default 7-10) per ISO Week"]
    end

    subgraph OUT["Presentation & Archive"]
        JSON["web/public/pulse.json\n(Multi-Week Archive by Profile)"]
        MD["reports/<profile>-YYYY-WXX.md"]
        UI["Static Briefing Reader SPA (web/)"]
    end

    FETCH --> SIEVE --> DEDUP --> RANK --> JSON & MD
    JSON --> UI
```

### 4. Local-First On-Demand Execution via `agy` CLI (Pluggable LLM Adapters)
- **Decision:** Define a clean `LLMProvider` protocol supporting:
  1. `AgyCliProvider` (default local zero-cost execution via `agy -p --output-format json --json-schema`, hardened with `--disable-slash-commands`, bounded concurrency semaphore, and `cwd=tempfile.gettempdir()`).
  2. `GeminiProvider` / `OpenAICompatProvider` (optional API/Ollama/CI-cron execution).
  3. `MockProvider` (deterministic offline testing with non-degenerate pseudo-entropy).
- **Trade-Off:** Local `agy` CLI execution runs on-demand when the operator invokes `pulse sync`, rather than on an unattended remote cron—matching the operator's preferred weekly workflow while leaving CI cron cleanly possible later via API providers.

### 5. Reader-First Static Presentation (`web/` + Markdown)
- **Decision:** Export evaluated weekly briefings to a self-contained static JSON bundle (`web/public/pulse.json`) consumed by a minimalist, mobile-friendly **Briefing Reader SPA** (Vite + React + Tailwind) alongside weekly Markdown digests (`reports/`).
- **Rationale:** News consumption prioritizes rapid 3-minute scanning (week selector, profile switcher, Top N ranked cards with headline, 2–3 line summary, category badge, corroborating coverage links, and direct outbound link) over analytical charts.

---

## Failure Modes & Mitigations

| Failure Mode | Impact | Mitigation |
| :--- | :--- | :--- |
| Same major product launch covered by 10 feeds | Top 10 list filled with duplicates of 1 event | Stage 2 7-day event deduplication clusters by title/entity/embedding similarity and elects the official vendor URL as primary |
| Vendor marketing fluff / vaporware teasers crowd out real releases | Low signal-to-noise ratio | Stage 1 heuristic anti-fluff filter + Stage 3 LLM Concreteness rubric penalizing unshipped teasers and vague hype |
| Feed URL changes, HTTP 403/429, or broken XML | Partial or failing weekly sync | Per-source error isolation with bounded timeouts/retries; one broken feed never aborts the weekly sync |
| Prompt injection in scraped blog posts when using `agy` CLI | Malicious instructions or unintended workspace writes | Subprocess runs with `cwd=tempfile.gettempdir()`, `--disable-slash-commands`, and strict Pydantic JSON-schema validation |

---

## Consequences

### Positive
- Clean architectural separation from long-horizon technology evaluation radars.
- Zero container dependencies; fast setup and hermetic offline tests.
- Reusable across arbitrary subjects via declarative `profiles/*.yaml`.

### Negative
- Concrete pipeline stages (ingestion, deduplication thresholds, editorial scoring weights, and web UI) must be formally specified in dedicated ADRs (ADR-0001+) before implementation.
