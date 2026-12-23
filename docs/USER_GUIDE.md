# News Pulse: User Guide & Operator Manual

## ⚡ Quick Reference Cheatsheet

| Workflow Intent | Command | Description |
| :--- | :--- | :--- |
| **1. Install & Verify** | `uv sync --all-extras --dev && uv run pytest -v` | Installs Python dependencies and runs the offline test suite. |
| **2. Weekly Sync (AI SDLC)** | `uv run pulse sync --profile ai-sdlc` | Fetches last 7 days of feeds, runs 3-stage pipeline via `agy`, updates SQLite, and exports `web/public/pulse.json` + `reports/ai-sdlc-YYYY-WXX.md`. |
| **3. Offline Smoke Test** | `uv run pulse sync --profile ai-sdlc --mock` | Runs the full pipeline deterministically with zero LLM calls (`--force-reval`, `--no-export`, `--no-curation`, `--week YYYY-WXX` also supported). |
| **4. Regenerate Exports** | `uv run pulse export && uv run pulse digest --profile ai-sdlc` | Rebuilds `web/public/pulse.json` and the latest Markdown digest offline from SQLite. |
| **5. Open Briefing Reader** | `cd web && npm ci && cd .. && uv run pulse ui` | Launches the Editorial Briefing Reader SPA on `http://127.0.0.1:5173`. |
| **6. List Topic Profiles** | `uv run pulse profiles` | Lists and validates all available `profiles/*.yaml` configurations. |

---

## 1. Environment Setup

```bash
git clone https://github.com/cdr74/news-pulse.git
cd news-pulse
uv sync --all-extras --dev
cp .env.example .env
```

### Configuration Variables (`.env`)

| Variable | Description | Default |
| :--- | :--- | :--- |
| `PULSE_DB_PATH` | Path to local SQLite database file | `data/pulse.db` |
| `PULSE_PROFILES_DIR` | Directory containing declarative `*.yaml` Topic Profiles | `profiles` |
| `PULSE_REPORTS_DIR` | Output directory for weekly Markdown digests | `reports` |
| `PULSE_EXPORT_PATH` | Output path for static reader JSON bundle | `web/public/pulse.json` |
| `PULSE_DEFAULT_PROFILE` | Default Topic Profile ID | `ai-sdlc` |
| `PULSE_LLM_PROVIDER` | Active LLM adapter (`agy`, `gemini`, `openai_compat`, `ollama`, `mock`) | `agy` |
| `PULSE_LLM_MAX_CONCURRENCY` | Max concurrent LLM requests during batch ranking (`1..32`) | `4` |
| `AGY_BINARY_PATH` | Path to local Antigravity CLI binary | `agy` |
| `AGY_MODEL_NAME` | Optional model override for `agy` (e.g. `gemini-4-hydrogen-low`) | *(default)* |
| `GEMINI_API_KEY` | Optional API key when using `PULSE_LLM_PROVIDER=gemini` (`SecretStr`) | *(unset)* |
| `OPENAI_API_KEY` | Optional API key for OpenAI-compatible providers (`SecretStr`) | *(unset)* |
| `OPENAI_BASE_URL` | Optional base URL for OpenAI-compatible or Ollama endpoints | *(unset)* |
| `OPENAI_MODEL_NAME` | Optional model name for OpenAI-compatible or Ollama providers | *(unset)* |
| `GITHUB_TOKEN` | Optional GitHub token for release-feed rate limits (`SecretStr`) | *(unset)* |

---

## 2. Authoring a New Topic Profile (`profiles/<name>.yaml`)

`news-pulse` is completely subject-agnostic and ships with two ready-to-run profiles: [`profiles/ai-sdlc.yaml`](../profiles/ai-sdlc.yaml) and [`profiles/appsec-pulse.yaml`](../profiles/appsec-pulse.yaml). To track any new domain (e.g., cloud security, Rust ecosystem, fintech engineering), copy either profile to `profiles/<your-topic>.yaml` and customize:

1. **Metadata:** `id`, `name`, `description`, `top_n` (default `10`), `lookback_days` (default `7`).
2. **Categories:** 4–6 concise area tags displayed as filter chips on the weekly cards.
3. **Sources:** RSS/Atom blogs (`channel: rss`), GitHub Releases REST feeds (`channel: github_releases`, supporting `per_page` and `include_prereleases`), and HackerNews Algolia search queries (`channel: community`, supporting `queries: [...]`, `tags`, and `min_points`)—marking official vendor feeds with `is_official_vendor: true` so deduplication prefers official announcements over secondary commentary.
4. **Sieve Rules:** Word-boundary relevance anchors (`required_any_patterns`, optional `required_all_patterns`, `negative_title_patterns`) and anti-fluff `drop_patterns`.
5. **Editorial Rubric:** Concise instructions telling the LLM ranker what constitutes high-substance, actionable news for your day-to-day role.

---

## 3. Editorial Scoring & Anti-Rehash Decision Gates (ADR-0003)

To prevent marketing fluff and "warmed-up yesterday's news" from crowding out genuine weekly launches, Stage 2 and Stage 3 enforce a **3-Layer Defense**:

| Gate / Signal | Rule | Effect |
| :--- | :--- | :--- |
| **Layer 1: Cross-Week URL Suppression** | Exact URL match or non-official link-post citing a URL published in a prior week (`iso_week < target_iso_week`) | Dropped deterministically before LLM calls |
| **Layer 2: 4-Week Prior Memory (`event_status`)** | LLM compares each story against the last 4 weeks of published briefings (`new_event` / `material_update` / `rehash_or_commentary`) | `rehash_or_commentary` is dropped; `material_update` requires `novelty_score >= 0.55` |
| **Concreteness & Fluff Gate** | `is_fluff == True` or `concreteness_score < 0.35` | Dropped |
| **Composite Substance Score** | `0.40 * concreteness + 0.40 * impact + 0.20 * novelty` + logarithmic corroboration (`<= +0.08`) & community (`<= +0.04`) boost | Ranks surviving stories |
| **Layer 3: Editor-in-Chief Pass** | Single final LLM pass over top `16–20` survivors | Merges paraphrased same-week duplicates (preserving official links) and sweeps residual rehashes |
| **Soft Diversity Dampening** | `-0.06` per extra story from the same source after 2; `-0.04` per extra story in the same category after 3 | Balances Top N without hard-dropping major launches |

---

## 4. Development & Quality Gates

Before committing or pushing any changes, run the full local validation suite:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest -v
cd web && npm ci && npm run build
```
