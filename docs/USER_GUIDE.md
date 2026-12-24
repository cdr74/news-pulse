# News Pulse: User Guide & Operator Manual

---

## 1. Usage Commands (Operator Workflow)

Daily and weekly operation requires only two core commands—**initial load** (`pulse init`) and **dynamic sync & publish** (`pulse sync`). Both automatically update `web/public/pulse.json` and `reports/<profile>-YYYY-WXX.md` and publish cleanly to GitHub Pages (`https://cdr74.github.io/news-pulse/`) when your git working tree has no unrelated dirty edits.

| Workflow | Command | What It Does |
| :--- | :--- | :--- |
| **Initial Load (All Topics)** | `uv run pulse init` | Prompts once for lookback timeframe (e.g. `7`, `14`, or `30` days), confirms sweeping any pre-existing data, backfills all spanned ISO weeks for **every** profile in `profiles/*.yaml`, and publishes in one commit. *(Target one topic: `--profile ai-sdlc`; non-interactive: `--days 14 --yes`, `--since YYYY-MM-DD`, `--no-publish`.)* |
| **Incremental Sync & Publish** | `uv run pulse sync` | Continues dynamically from each initialized profile's last `init` or `sync` timestamp (2-hour overlap buffer, 30-day cap), adds newly arrived stories to the current ISO week (reusing cached evaluations) or creates new ISO weeks across multi-week gaps, and publishes all updated topics in one commit. *(Target one topic: `--profile ai-sdlc`; overrides: `--days N`, `--since YYYY-MM-DD`, `--no-publish`.)* |
| **List Topic Profiles** | `uv run pulse profiles` | Lists and validates all `profiles/*.yaml` configurations along with each profile's last sync timestamp. |

### How Dynamic Lookback & Publishing Work
- **Same-week re-runs:** Running `pulse sync` twice inside the same ISO week fetches only the delta since the last run, merges the new stories into the current ISO week alongside earlier stories (with cache hits on already-evaluated clusters), and republishes.
- **Multi-week timeframes:** Running `pulse init --days 21` or syncing after a 14-day break dynamically partitions items into each spanned ISO week (`W50 → W51 → W52`) in chronological order so cross-week novelty memory flows oldest → newest.
- **Safe auto-publish guard:** Auto-publish commits and pushes **only** `web/public/pulse.json` and `reports/<profile>-*.md`. If unrelated code or doc files have uncommitted edits, auto-publish aborts safely without touching git history (leaving your local exports intact).

---

## 2. Authoring a New Topic Profile (`profiles/<name>.yaml`)

`news-pulse` is completely subject-agnostic and ships with two ready-to-run profiles: [`profiles/ai-sdlc.yaml`](../profiles/ai-sdlc.yaml) and [`profiles/appsec-pulse.yaml`](../profiles/appsec-pulse.yaml). To track any new domain (e.g., cloud security, Rust ecosystem, fintech engineering), copy either profile to `profiles/<your-topic>.yaml` and customize:

1. **Metadata:** `id` (must match filename stem), `name`, `description`, `top_n` (default `10`), `lookback_days` (default prompt suggestion for `pulse init`, `7`).
2. **Categories:** 4–6 concise area tags displayed as filter chips on the weekly cards.
3. **Sources:** RSS/Atom blogs (`channel: rss`), GitHub Releases REST feeds (`channel: github_releases`, supporting `per_page` and `include_prereleases`), and HackerNews Algolia search queries (`channel: community`, supporting `queries: [...]`, `tags`, and `min_points`)—marking official vendor feeds with `is_official_vendor: true` so deduplication prefers official announcements over secondary commentary.
4. **Sieve Rules:** Word-boundary relevance anchors (`required_any_patterns`, optional `required_all_patterns`, `negative_title_patterns`) and anti-fluff `drop_patterns`.
5. **Editorial Rubric:** Concise instructions telling the LLM ranker what constitutes high-substance, actionable news for your day-to-day role.

---

## 3. Editorial Scoring & Anti-Rehash Decision Gates (ADR-0003)

To prevent marketing fluff and "warmed-up yesterday's news" from crowding out genuine launches, Stage 2 and Stage 3 enforce a **3-Layer Defense**:

| Gate / Signal | Rule | Effect |
| :--- | :--- | :--- |
| **Layer 1: Cross-Week URL Suppression** | Exact URL match or non-official link-post citing a URL published in a prior week (`iso_week < target_iso_week`) | Dropped deterministically before LLM calls |
| **Layer 2: 4-Week Prior Memory (`event_status`)** | LLM compares each story against the last 4 weeks of published briefings (`new_event` / `material_update` / `rehash_or_commentary`) | `rehash_or_commentary` is dropped; `material_update` requires `novelty_score >= 0.55` |
| **Concreteness & Fluff Gate** | `is_fluff == True` or `concreteness_score < 0.35` | Dropped |
| **Composite Substance Score** | `0.40 * concreteness + 0.40 * impact + 0.20 * novelty` + logarithmic corroboration (`<= +0.08`) & community (`<= +0.04`) boost | Ranks surviving stories |
| **Layer 3: Editor-in-Chief Pass** | Single final LLM pass over top `16–20` survivors | Merges paraphrased same-week duplicates (preserving official links) and sweeps residual rehashes |
| **Soft Diversity Dampening** | `-0.06` per extra story from the same source after 2; `-0.04` per extra story in the same category after 3 | Balances Top N without hard-dropping major launches |

---

## 4. Development Commands & Local Preview

The commands below are for contributors, local testing, debugging, and CI parity (not needed for normal weekly usage).

### Setup & Local Reader Preview

| Intent | Command | Description |
| :--- | :--- | :--- |
| **Install Python Environment** | `uv sync --all-extras --dev && cp .env.example .env` | Installs backend runtime, linters, type checker, and pytest suite. |
| **Preview Reader UI Locally** | `cd web && npm ci && cd .. && uv run pulse ui` | Launches the local Briefing Reader SPA on `http://127.0.0.1:5173`. |
| **Offline Mock Smoke Test** | `uv run pulse init --profile ai-sdlc --days 7 --yes --mock` | Runs the full pipeline deterministically with `MockProvider` (auto-disables git publish). |
| **Regenerate `pulse.json` Offline** | `uv run pulse export` | Rebuilds `web/public/pulse.json` directly from local SQLite (`data/pulse.db`). |
| **Regenerate Markdown Digest** | `uv run pulse digest --profile ai-sdlc [--week YYYY-WXX]` | Re-renders a weekly Markdown report offline from SQLite. |

### Quality Gates (CI Parity)

Before committing or pushing any code changes, run the full local validation suite:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest -v
cd web && npm ci && npm run build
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
