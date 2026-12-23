# ADR 0004: Operator CLI, Static JSON Export, Weekly Markdown Digests & Briefing Reader Web UI

## Status
Accepted (Implemented — Milestone 4 M4-T1, M4-T2 & M4-T3)

## Context
[ADR 0000](0000-overall-system-architecture.md)–[ADR 0003](0003-event-deduplication-llm-providers-and-editorial-ranker.md) completed the core domain contracts, SQLite persistence (`SCHEMA_VERSION = 2`), multi-channel ingestion collectors, Stage 1 deterministic sieve, Stage 2 hybrid deduplicator, pluggable LLM providers (`agy` default), and Stage 3 editorial ranker with 4-week novelty memory and Editor-in-Chief curation.

Milestone 4 delivers the end-to-end operator workflow and reader experience:
1. **End-to-End Pipeline Runner & Click + Rich CLI** (`src/pulse/pipeline/runner.py`, `src/pulse/presentation/cli.py`): `pulse sync`, `pulse export`, `pulse digest`, `pulse profiles`, and `pulse ui`.
2. **Static Multi-Week JSON Exporter** (`src/pulse/presentation/exporter.py`): atomic serialization of SQLite weekly archives into `web/public/pulse.json`.
3. **Weekly Markdown Digest Generator** (`src/pulse/presentation/markdown.py`): Jinja2-rendered digests in `reports/<profile>-<iso_week>.md`.
4. **Static Briefing Reader SPA** (`web/`): minimalist, editorial-styled Vite + React + TypeScript + Tailwind reader optimized for a 3-minute weekly scan across desktop and mobile, compatible with local dev, GitHub Pages (`/news-pulse/`), and offline release ZIP bundles.

---

## Architectural Decisions & Trade-Offs

### 1. End-to-End `pulse sync` Workflow & Offline Regeneration Commands
- **Decision:** Wire the full 3-stage pipeline into `PulsePipelineRunner` (`src/pulse/pipeline/runner.py`) invoked by `pulse sync`. By default, `pulse sync` persists to SQLite (`data/pulse.db`) **and** automatically exports both `web/public/pulse.json` and `reports/<profile>-<iso_week>.md` (suppressible via `--no-export`).
- **CLI Command Surface (`src/pulse/presentation/cli.py`):**

| Command | Options | Behavior |
| :--- | :--- | :--- |
| `pulse sync` | `--profile`, `--week`, `--provider`, `--mock`, `--force-reval`, `--no-export`, `--no-curation` | Runs Ingest → Stage 1 Sieve → Stage 2 Dedup (with prior URL suppression) → Stage 3 Rank (with 4-week memory & Editor-in-Chief pass) → SQLite save → auto-exports `pulse.json` + Markdown digest. Prints a Rich summary table. |
| `pulse export` | `--output` | Regenerates `web/public/pulse.json` offline from all briefings stored in SQLite (`data/pulse.db`) + profile metadata from `profiles/*.yaml`. |
| `pulse digest` | `--profile`, `--week`, `--output` | Regenerates `reports/<profile>-<iso_week>.md` offline from SQLite (defaulting to the latest published week for the profile). |
| `pulse profiles` | *(none)* | Discovers and validates all `profiles/*.yaml` files, printing a Rich table (`id`, `name`, `sources`, `top_n`, `lookback_days`, `rubric_hash`). Exits non-zero with clear error details on invalid profiles. |
| `pulse ui` | `--host` (`127.0.0.1`), `--port` (`5173`) | Starts the Vite dev server inside `web/` when `web/node_modules` is present, or falls back cleanly to serving `web/dist` via Python's stdlib HTTP server when prebuilt. |

- **Rationale:** One command (`uv run pulse sync --profile ai-sdlc`) updates the DB, web bundle, and Markdown report together with zero extra ritual, while `pulse export` and `pulse digest` keep artifact regeneration 100% offline and decoupled.

### 2. Static JSON Bundle Contract (`web/public/pulse.json`)
- **Decision:** Define typed Pydantic v2 export models (`PulseExportBundle`, `ExportedProfile`, `ExportedWeek`, `ExportedEntry`) in `src/pulse/presentation/exporter.py` and write atomically via temp-file + `Path.replace()`.
- **Schema (`schema_version = "1.0"`):**
  ```json
  {
    "schema_version": "1.0",
    "generated_at": "2026-12-23T15:00:00Z",
    "profiles": [
      {
        "id": "ai-sdlc",
        "name": "AI SDLC Product Pulse",
        "description": "Weekly high-signal product launches...",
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
                "story_id": "abc123...",
                "headline": "Canonical Story Headline",
                "summary": "2-3 sentence summary of what shipped.",
                "why_it_matters": "Practical day-to-day engineering impact.",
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
- **Git & GitHub Pages Strategy:** Track `web/public/pulse.json` in git starting with a valid empty-archive stub (`"profiles": []`) so GitHub Pages and `npm run build` never 404 before the operator commits a real weekly briefing.

### 3. Weekly Markdown Digest (`src/pulse/presentation/markdown.py`)
- **Decision:** Render deterministic, readable GitHub-Flavored Markdown via Jinja2 (`autoescape=False`, trimmed blocks) writing atomically to `reports/<profile>-<iso_week>.md`.
- **Structure:**
  - Title (`# <Profile Name> — <ISO Week>`), window date range, generation timestamp, and pipeline funnel summary (`Scanned → Sieved → Clustered → Top N`).
  - Ranked entries (`## 1. [Headline](url)`) with category badge, primary source (`Official` marker when vendor), outlet count, substance score, summary paragraph, **`Why it matters:`** callout, and bulleted **Related Coverage** links (omitted when empty).

### 4. Editorial Briefing Reader Web UI (`web/`)
- **Decision:** Scaffold a clean, static **Vite 6 + React 18 + TypeScript 5.7 + Tailwind CSS v3.4 + lucide-react** SPA in `web/` pinned for **Node 20+ CI parity** (matching `.github/workflows/ci.yml`, `pages.yml`, and `release.yml`).
- **Portability Invariant (`base: "./"`):**
  - Configure `vite.config.ts` with `base: "./"` and load data via relative `fetch("./pulse.json")` so the compiled `web/dist` works identically on:
    1. Local dev (`http://localhost:5173/`)
    2. GitHub Pages subpath (`https://cdr74.github.io/news-pulse/`)
    3. Extracted offline release archives (`pulse-web-reader.zip` served locally).
- **Editorial Visual & Interaction Design:**
  - **Light-first Warm Paper Palette + Dark Mode Toggle:** Warm off-white background (`#fafaf8`), crisp white story cards with subtle borders (`#e7e5e0`), charcoal ink (`#171717`), muted metadata (`#57534e`), restrained indigo/emerald accents, and persistent Light/Dark toggle (`localStorage` + system fallback).
  - **Navigation & Filtering:**
    - Masthead with Profile switcher (when >1 profile exists), ISO Week archive selector (newest week default), and theme toggle.
    - Briefing summary strip showing date range and funnel stats (`Scanned / Stories / Top N`).
    - Interactive Category Filter Chips (`All` + per-category counts) and instant keyword filter across headlines, summaries, and sources.
  - **Scannable Story Cards:**
    - Monospace rank badge (`#1`..`#N`), category pill, `Official` vendor badge, corroboration badge (`N outlets`), and short publish date.
    - Outbound canonical headline link (`target="_blank" rel="noopener noreferrer"`).
    - Concise 2–3 sentence summary + subtle left-bordered **"Why it matters"** callout.
    - Collapsible **"Related coverage (N)"** drawer keeping secondary links out of the primary reading scan until expanded.
  - **Empty & Error States:** Clean empty-state card with `uv run pulse sync --profile ai-sdlc` instructions when `profiles` is empty; actionable banner on fetch/parse error.

---

## End-to-End Delivery Flow (Milestone 4)

```mermaid
flowchart LR
    CLI["pulse sync --profile ai-sdlc"] --> RUN["PulsePipelineRunner"]
    RUN --> DB[("SQLite data/pulse.db")]
    DB --> EXP["JsonExporter\n(pulse export)"]
    DB --> MD["MarkdownDigestRenderer\n(pulse digest)"]
    EXP --> JSON["web/public/pulse.json\n(Multi-Week Archive)"]
    MD --> RPT["reports/ai-sdlc-YYYY-WXX.md"]
    JSON --> SPA["Briefing Reader SPA (web/)\nVite + React + Tailwind\n(base: './')"]
    SPA --> PAGES["GitHub Pages / Local pulse ui / Release ZIP"]
```

---

## Failure Modes, Edge Cases & Mitigations

| Failure Mode / Edge Case | Mitigation |
| :--- | :--- |
| GitHub Pages served at subpath `/news-pulse/` breaks root-relative `/assets` or `/pulse.json` | Vite configured with `base: "./"` and SPA fetches `./pulse.json` relatively |
| `web/public/pulse.json` contains zero profiles before first live sync | Valid empty-archive stub committed in git; SPA renders clean empty-state quickstart card with zero console errors |
| Local Node is v24 while CI runs Node 20 | Pin Vite 6, React 18.3, Tailwind 3.4, TypeScript 5.7 (all Node 20 LTS compatible) and commit `web/package-lock.json` |
| Interrupted write during `pulse export` or `pulse digest` | Atomic temp-file write + `Path.replace()` guarantees valid JSON/Markdown on disk |
| `pulse digest` called for a profile with zero briefings in SQLite | Clean Click error message with exit code 1 instructing user to run `pulse sync` first |
| `pulse sync` run with `--mock` in offline smoke tests | Runs full pipeline + SQLite + JSON/Markdown export deterministically using injected `MockProvider` |

---

## Acceptance Criteria (Backlog M4-T1, M4-T2 & M4-T3)

Implementation may be marked complete only when **all** of the following pass:

1. **End-to-End Runner & CLI (`src/pulse/pipeline/runner.py`, `src/pulse/presentation/cli.py`):**
   - `pulse profiles` validates `profiles/ai-sdlc.yaml` cleanly and exits non-zero on malformed profiles.
   - `pulse sync --profile ai-sdlc --mock` executes the complete Ingest → Sieve → Dedup → Rank → SQLite → Export → Markdown flow cleanly (verified offline in integration/unit tests using `httpx.MockTransport` and `tmp_path` SQLite/output paths without mutating repository `data/` or `web/public/pulse.json`).
   - `pulse export` and `pulse digest` regenerate valid `pulse.json` and `reports/<profile>-<iso_week>.md` offline from SQLite.
2. **Exporter & Markdown Renderer (`src/pulse/presentation/exporter.py`, `markdown.py`):**
   - Unit tests verify exact `PulseExportBundle` schema compliance, multi-profile + multi-week chronological ordering, atomic writes, and Markdown rendering fidelity (including `Official` badge, `Why it matters`, and related links).
3. **Static Briefing Reader SPA (`web/`):**
   - `cd web && npm ci && npm run build` passes with zero TypeScript (`tsc --noEmit`) or Vite build errors.
   - `vite.config.ts` uses `base: "./"` and fetches `./pulse.json`.
   - Implements light-first warm paper editorial aesthetic + dark-mode toggle, profile switcher, week selector, category filter chips, keyword search, Top-N cards with `Why it matters` and collapsible `Related coverage`, and clean empty state.
   - Tracked `web/public/pulse.json` contains a valid empty-archive stub (`schema_version: "1.0"`, `profiles: []`).
4. **Quality & Doc Parity Gates:**
   - `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, `uv run pytest -v`, and `cd web && npm run build` all pass cleanly.
   - `docs/adr/0004-cli-exports-and-static-briefing-reader-ui.md` (`Status: Accepted`), `docs/design/architecture.md`, `docs/BACKLOG.md`, `docs/USER_GUIDE.md`, and `README.md` are updated atomically in the commit.
