# News Pulse

[![CI Pipeline](https://github.com/cdr74/news-pulse/actions/workflows/ci.yml/badge.svg)](https://github.com/cdr74/news-pulse/actions/workflows/ci.yml)
[![Live Briefing Reader](https://img.shields.io/badge/reader-GitHub%20Pages-indigo)](https://cdr74.github.io/news-pulse/)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![Type Checked: mypy](https://img.shields.io/badge/type%20checked-mypy-blue.svg)](https://mypy-lang.org/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-green.svg)](LICENSE)

A lightweight, local-first, **subject-agnostic weekly product and practitioner news briefing engine**. Powered by declarative YAML **Topic Profiles** (`profiles/*.yaml`), `news-pulse` scans vendor announcements, release changelogs, engineering blogs, and community discussions, strips out marketing fluff and duplicate coverage, and distills each week into a crisp **Top N Briefing**—with a clear headline, a short practical summary (*what shipped & why it matters*), category tag, and canonical source link.

---

## 🎯 Why News Pulse?

Staying on top of fast-moving domains (such as **AI SDLC tooling**, cloud infrastructure, or security engineering) without drowning in hype, teasers, and 10 blog posts re-reporting the same announcement requires a purpose-built editorial pipeline:

- **Product-First, Not Paper-First:** Official product launches, GA releases, pricing/API shifts, and practitioner write-ups are first-class signals.
- **Anti-Fluff, Not Anti-Vendor:** Cuts out vague teasers, funding-only PR, clickbait listicles, and superficial wrappers while surfacing concrete shipped capabilities.
- **7-Day Event Deduplication:** Collapses multi-outlet coverage of the same launch (official blog + HackerNews + engineering blogs) into **1 canonical story**, keeping the official link primary and using coverage breadth as a corroboration signal.
- **Pluggable Topic Profiles:** Switch or add subjects (e.g., `ai-sdlc`, `cloud-platform`, `finops`) purely via YAML configuration—zero core code changes required.
- **Zero-Container Footprint:** Persists state in a single local **SQLite** file (`data/pulse.db`) and runs on-demand via local **`agy` CLI** (or Gemini / OpenAI-compatible / Ollama / deterministic Mock providers).

---

## 🏛️ High-Level Architecture

```mermaid
flowchart TD
    PROF["Topic Profile\n(profiles/ai-sdlc.yaml)"] --> ING

    subgraph Ingestion ["1. Multi-Channel Ingestion (Last 7 Days / Delta)"]
        ING["RSS / Atom / Changelogs / HN Algolia"]
    end

    subgraph Storage ["2. Zero-Container Persistence"]
        DB[("SQLite\n(data/pulse.db)")]
    end

    subgraph Pipeline ["3. 3-Stage Editorial Pipeline"]
        ING --> S1["Stage 1: Anti-Fluff Sieve\n(Drop teasers, clickbait, off-topic noise)"]
        S1 --> S2["Stage 2: 7-Day Event Deduplicator\n(Collapse multi-outlet coverage -> 1 StoryCluster)"]
        S2 --> S3["Stage 3: Editorial Substance Ranker\n(Concreteness + Impact + Novelty -> Top N)"]
    end

    ING -.-> DB
    S2 -.-> DB
    S3 -.-> DB

    subgraph Delivery ["4. Briefing Delivery"]
        S3 --> JSON["Static Bundle\n(web/public/pulse.json)"]
        S3 --> MD["Weekly Markdown Digest\n(reports/YYYY-WXX.md)"]
        JSON --> WEB["Briefing Reader Web UI\n(Weekly Archive + Top N Cards)"]
    end
```

---

## ⚡ Quickstart

### Prerequisites
- **Python 3.12+** managed via [`uv`](https://astral.sh/uv)
- Local **`agy` CLI** (default zero-cost LLM provider; optional `GEMINI_API_KEY` / Ollama / `mock`)
- **Node.js 20+** *(only needed for local frontend development & preview)*

### Usage (Operator Workflow)
```bash
# 1. Inspect available Topic Profiles and last sync timestamps
uv run pulse profiles

# 2. Initial load: prompts for timeframe, sweeps prior topic data, backfills ISO weeks & publishes
uv run pulse init --profile ai-sdlc

# 3. Ongoing sync: dynamically continues from last sync/init & publishes to GitHub Pages
uv run pulse sync --profile ai-sdlc
```
Published briefings are live at **[https://cdr74.github.io/news-pulse/](https://cdr74.github.io/news-pulse/)**.

### Development & Local Preview
```bash
git clone https://github.com/cdr74/news-pulse.git
cd news-pulse
uv sync --all-extras --dev
cp .env.example .env

# Local Briefing Reader preview (dev-only)
cd web && npm ci && npm run build && cd ..
uv run pulse ui

# Verification & CI parity checks
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest -v
```

---

## 📚 Documentation Index

| Document | Purpose |
| :--- | :--- |
| **[System Architecture ADR (ADR-0000)](docs/adr/0000-overall-system-architecture.md)** | Macro topology, SQLite vs. Postgres rationale, failure modes, and scalability limits. |
| **[Core Schemas, Profiles & SQLite ADR (ADR-0001)](docs/adr/0001-core-schemas-profiles-and-sqlite-persistence.md)** | Pydantic v2 domain contracts, URL canonicalization, profile validation, and `sqlite3` persistence with `PRAGMA user_version` migrations. |
| **[Ingestion & Anti-Fluff Sieve ADR (ADR-0002)](docs/adr/0002-multi-channel-ingestion-and-anti-fluff-sieve.md)** | Stdlib XML RSS/Atom, GitHub Releases REST, HN Algolia multi-query collectors, fault-isolated orchestration, and Stage 1 deterministic sieve. |
| **[3-Layer Deduplication, Providers & Ranker ADR (ADR-0003)](docs/adr/0003-event-deduplication-llm-providers-and-editorial-ranker.md)** | Layer 1 hybrid deduplication, 4-week novelty memory, hardened `agy` CLI & API providers, Editor-in-Chief curation pass, and soft diversity ranking. |
| **[CLI, Exports & Briefing Reader UI ADR (ADR-0004)](docs/adr/0004-cli-exports-and-static-briefing-reader-ui.md)** | End-to-end `pulse` CLI, atomic `pulse.json` archive export, Jinja2 Markdown digests, and Editorial Briefing Reader SPA (`web/`). |
| **[Dynamic Lookback, Init & Auto-Publish ADR (ADR-0005)](docs/adr/0005-dynamic-lookback-init-sync-publish-workflow.md)** | Dynamic lookback cursors (`profile_sync_state`), multi-week ISO bucketing, profile-scoped `pulse init`, safe Git Pages publishing, and User/Dev CLI separation. |
| **[Curated Source Catalog & Calibration ADR (ADR-0006)](docs/adr/0006-curated-source-catalog-and-signal-calibration.md)** | 50-feed empirical probe, selection/rejection gates, and curated catalogs (`30` AI SDLC sources, `19` AppSec sources). |
| **[System Design & Contracts](docs/design/architecture.md)** | Component boundaries, Pydantic v2 data schemas, SQLite tables, and `pulse.json` contract. |
| **[Product & Engineering Backlog](docs/BACKLOG.md)** | Structured milestones (M1–M5) and actionable stories. |
| **[User Guide & Operator Manual](docs/USER_GUIDE.md)** | CLI workflows, creating custom Topic Profiles, and scoring rubric guide. |
| **[Reference Profile: AI SDLC](profiles/ai-sdlc.yaml)** | 30 empirically curated labs, changelogs, eval/engineering leaders, agent releases, and HN/Lobsters feeds for AI SDLC news. |
| **[Second Profile: Cybersecurity & AppSec](profiles/appsec-pulse.yaml)** | 19 empirically curated advisories, security research labs, breaking feeds, and AppSec tooling releases proving subject-agnosticism. |
| **[Project Directives (AGENTS.md)](AGENTS.md)** | Two-phase protocol, local verification commands, and pre-commit documentation parity gate. |

---

## 🗺️ Roadmap Milestones

- [x] **Milestone 1:** Repository Baseline, Core Schemas, Profile Loader & SQLite Layer *(ADR-0001 Complete)*
- [x] **Milestone 2:** Multi-Channel Ingestion (RSS/Atom, GitHub Releases, HN Algolia) & Stage 1 Anti-Fluff Sieve *(ADR-0002 Complete)*
- [x] **Milestone 3:** Pluggable LLM Providers (`agy`, `gemini`, `openai_compat`, `ollama`, `mock`), 3-Layer Event Deduplication & Editorial Ranker *(ADR-0003 Complete)*
- [x] **Milestone 4:** CLI (`pulse sync`, `pulse digest`, `pulse export`, `pulse profiles`, `pulse ui`), Markdown Reports & Editorial Briefing Reader Web UI *(ADR-0004 Complete)*
- [x] **Milestone 5:** GitHub Pages Deployment (`https://cdr74.github.io/news-pulse/`), Multi-Profile Switching & Automated Releases *(Complete)*
- [x] **Milestone 6:** Dynamic Lookback (`pulse init` / `pulse sync` + Auto-Publish) & Curated Source Expansion *(ADR-0005 & ADR-0006 Complete — 62 tests passing)*

---

## 📄 License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) for details.
