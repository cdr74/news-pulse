# ADR 0005: Dynamic Lookback Windows, Multi-Week ISO Bucketing, Safe Auto-Publish & User/Dev CLI Separation

## Status
Accepted (Implemented — Milestone 6 M6-T1)

## Context
[ADR 0000](0000-overall-system-architecture.md)–[ADR 0004](0004-cli-exports-and-static-briefing-reader-ui.md) delivered a working weekly briefing engine anchored to fixed 7-day rolling lookback windows (`lookback_days: 7`) and single-week sync runs.

In real operator usage, three refinements are needed:
1. **Dynamic lookback from last run:** Operators may sync twice in one week or after a 14–21 day break. `pulse sync` should dynamically continue from the last sync point instead of defaulting to a rigid 7-day window.
2. **Dynamic ISO-week accumulation & multi-week backfill:** The Briefing Reader UI organizes archive issues by ISO week (`2026-W50`, `2026-W51`, `2026-W52`). Running twice in the same ISO week must **accumulate** newly fetched items into the current ISO week (reusing cached evaluations for earlier stories), while running over a longer timeframe (e.g., `pulse init --days 21` or syncing after a 14-day gap) must **dynamically create/update each spanned ISO week** in chronological order so cross-week novelty memory flows naturally from oldest week to newest.
3. **Operator vs. Developer workflow clarity:** Daily usage only needs two core commands—**initial load** (`pulse init`) and **dynamic sync + publish** (`pulse sync`)—plus `pulse profiles`, while local UI preview (`pulse ui`), offline mock runs, and `ruff`/`mypy`/`pytest` belong cleanly in a separate **Development** section.

---

## Architectural Decisions & Trade-Offs

### 1. Dynamic Lookback State (`profile_sync_state`, `SCHEMA_VERSION = 3`)
- **Decision:** Add SQLite table `profile_sync_state` via forward-only migration v3 (`PRAGMA user_version = 3`):
  - `profile_id TEXT PRIMARY KEY`
  - `last_sync_at TEXT NOT NULL` (UTC ISO-8601 `window_end` of the last completed `init` or `sync`)
  - `last_iso_week TEXT NOT NULL` (target ISO week of the last completed run)
  - `last_mode TEXT NOT NULL` (`'init'` | `'sync'`)
  - `updated_at TEXT NOT NULL`
- **Window Resolution Rules:**
  - **`pulse init`:** Accepts `--days N` (`1..90`), `--since YYYY-MM-DD`, or prompts interactively for timeframe (default `7` days), setting `ingest_since = run_now - timedelta(days=N)` (or UTC midnight of `--since`), `ingest_until = run_now`.
  - **`pulse sync` (Default Dynamic Mode):**
    1. Queries `repo.get_profile_sync_state(profile_id)`.
    2. **First-Run Guard:** If no prior sync state exists (and neither `--days` nor `--since` was explicitly supplied), fails fast with `SyncStateError` instructing the operator to run `uv run pulse init --profile <id>` first.
    3. **Overlap Buffer & Safety Ceiling:** Computes `raw_since = state.last_sync_at - timedelta(hours=2)` (2-hour overlap buffer catching RSS clock skew and slightly backdated `<pubDate>`s; SQLite `UNIQUE(profile_id, canonical_url)` prevents duplicates), clamped by `max(raw_since, run_now - timedelta(days=30))` (30-day default ceiling, overridable via `--days` / `--since`).
    4. Advances `profile_sync_state.last_sync_at = run_now` even on quiet runs with 0 new qualifying stories.

### 2. Dynamic ISO-Week Accumulation & Multi-Week Partitioning
- **Decision:** Keep the clean ISO-week archive model (`YYYY-WXX`, preserving `web/public/pulse.json` `schema_version = "1.0"` and the Reader UI's `WXX` week selector) and dynamically map the ingestion window `[ingest_since .. run_now]` to all affected ISO weeks (`iter_iso_weeks(ingest_since, run_now)`) in **strict chronological order** (oldest → newest):
  - **Same-Week Additive Sync (e.g., running `pulse sync` Mon & Thu in `2026-W52`):**
    - Network ingestion fetches ONLY `[last_sync_at - 2h .. now]` (fast delta).
    - Stage 1/2/3 for `2026-W52` queries all persisted `raw_items` whose `published_at` falls within `2026-W52`'s full UTC calendar bounds (`[Mon 00:00:00Z .. min(run_now, Sun 23:59:59Z)]`).
    - Earlier stories from Monday remain in `2026-W52` and hit 100% SQLite evaluation cache, while newly arrived Tue–Thu stories are evaluated and ranked alongside them into an updated `2026-W52` Top N!
    - `briefing.window_start` preserves `min(existing_briefing.window_start, week_effective_start)` and updates `window_end = min(run_now, week_end_utc)`.
  - **Multi-Week Backfill (e.g., `pulse init --days 21` or returning from a 14-day hiatus):**
    - Partitions persisted `raw_items` cleanly by ISO week (`W50` → `W51` → `W52`).
    - Processes weeks **chronologically oldest-first**:
      - Each week `W` loads `prior_urls` (`iso_week < W`) and `recent_briefings` (`iso_week < W`, up to 4 prior weeks), so `W51` automatically suppresses/deduplicates stories already published in `W50`, and `W52` suppresses `W50`+`W51`!
      - Older historical weeks with `0` ingested items (e.g., if RSS feeds only retain recent posts) are skipped rather than creating empty ghost weeks; the latest/current ISO week is always recorded.
    - Writes `reports/<profile>-<iso_week>.md` for every created/updated week and exports the full multi-week archive to `web/public/pulse.json`.
- **Rationale:** Preserves the clean `2026-WXX` UI archive experience while handling both rapid multi-runs within a week and multi-week backfills seamlessly without losing earlier stories or breaking cross-week novelty memory.

### 3. Profile-Scoped `pulse init` & All-Profiles Default
- **Decision:** When `--profile` is omitted, `pulse init` targets **all** configured profiles in `profiles/*.yaml` (and `pulse sync` targets **all** initialized profiles, warning cleanly on any uninitialized profile), publishing all updated profiles together in a single atomic commit. Passing `--profile <id>` (repeatable) scopes the run strictly to the specified profile(s).
- **`pulse init` Sequence:**
  1. Prompts interactively once for lookback days (default `7`) unless `--days` or `--since` is provided.
  2. Checks `repo.has_profile_data(profile_id)` and existing `reports/<profile>-*.md` across targeted profiles; if pre-existing data exists and `--yes` is not passed, prompts for explicit confirmation before sweeping.
  3. Calls `repo.purge_profile(profile_id)` (atomically deleting all rows for each targeted profile across `story_clusters`, `weekly_briefings`, `raw_items`, `sync_watermarks`, and `profile_sync_state`—leaving **untargeted profiles untouched**) and deletes matching `reports/<profile>-*.md`.
  4. Runs the dynamic multi-week pipeline over `[ingest_since .. now]`, records `profile_sync_state(last_mode='init')`, exports `web/public/pulse.json` + Markdown digests, and triggers a single safe auto-publish commit (unless `--no-publish` or `--mock`).

### 4. Safe Auto-Publish to GitHub Pages (`src/pulse/presentation/publisher.py`)
- **Decision:** Both `pulse init` and `pulse sync` auto-publish by default (`--no-publish` to keep local; automatically skipped when `--mock` or `--no-export` is active):
  1. Verifies valid git worktree on a named branch (not detached HEAD).
  2. Inspects `git status --porcelain`: **every** dirty/staged/untracked path must match `web/public/pulse.json` or `reports/<profile_id>-*.md`.
  3. **Dirty-Tree Hard Block:** If any unrelated file (`src/`, `tests/`, `docs/`, `web/src/`, `profiles/`, etc.) is modified or staged, raises `PublishError` listing the blocking paths without touching git index or commits.
  4. Stages allowlisted briefing artifacts, skips cleanly if `git diff --cached --quiet`, commits with a Conventional Commit message (`chore(briefing): initialize|publish <profile_id> (<weeks>)`), and runs `git push origin HEAD` to trigger GitHub Pages deployment.

### 5. Clean User vs. Developer CLI & Documentation Separation
- **Decision:** Separate **Usage** from **Development** across [`README.md`](../../README.md), [`docs/USER_GUIDE.md`](../USER_GUIDE.md), and CLI help text:
  - **Operator Usage Commands:**
    - `uv run pulse init [--profile <id>]` — Initial load (all profiles by default; prompts timeframe, sweeps existing topic content, backfills weeks, publishes page in 1 commit).
    - `uv run pulse sync [--profile <id>]` — Incremental sync (all initialized profiles by default; continues dynamically from last sync/init, adds to current week or creates new weeks, publishes page in 1 commit).
    - `uv run pulse profiles` — Lists and validates configured Topic Profiles.
  - **Developer Commands:**
    - Setup & quality gates: `uv sync --all-extras --dev`, `ruff`, `mypy`, `pytest`, `cd web && npm ci && npm run build`.
    - Local UI preview: `uv run pulse ui` *(explicitly categorized as a developer command)*.
    - Offline debugging & artifact tools: `uv run pulse sync --mock --no-publish`, `uv run pulse export`, `uv run pulse digest`, `--no-curation`, `--force-reval`.

---

## Dynamic Multi-Week Sync & Publish Flow

```mermaid
flowchart TD
    INIT["pulse init --profile <id>\n(Prompt timeframe + confirm sweep)"] --> PURGE["Purge profile in SQLite\n& old reports/<id>-*.md"]
    PURGE --> INGEST

    SYNC["pulse sync --profile <id>"] --> CHECK{"profile_sync_state\nexists?"}
    CHECK -- "No" --> ERR["Fail Fast:\nRun `pulse init --profile <id>` first"]
    CHECK -- "Yes" --> WIN["Dynamic Lookback:\nmax(last_sync_at - 2h, now - 30d) .. now"]
    WIN --> INGEST

    INGEST["Async Multi-Channel Ingestion\n+ Upsert raw_items & watermarks"] --> PART["Partition Window into Spanned ISO Weeks\n(Chronological: oldest -> newest)"]
    PART --> LOOP["For each ISO week W:\nQuery full week W items in SQLite\n(adds new items to existing week W)\nRun Sieve -> 3-Layer Dedup/Rank -> Save W"]
    LOOP --> STATE["Update profile_sync_state\n(last_sync_at = now)"]
    STATE --> EXP["Export web/public/pulse.json\n+ reports/<id>-<W>.md for updated weeks"]
    EXP --> PUB{"Auto-Publish?\n(not --no-publish & not --mock)"}
    PUB -- "No" --> DONE["Local Artifacts Ready"]
    PUB -- "Yes" --> GUARD{"Git Status Guard:\nOnly pulse.json & reports/<id>-*.md?"}
    GUARD -- "Dirty Code" --> ABORT["Abort Publish Safely\n(Keep local exports)"]
    GUARD -- "Clean" --> PUSH["git add + commit + push origin HEAD\n(Triggers GitHub Pages)"]
```

---

## Failure Modes, Edge Cases & Mitigations

| Failure Mode / Edge Case | Mitigation |
| :--- | :--- |
| Running `pulse sync` before `pulse init` | Fails fast with exit code 1 and explicit `uv run pulse init --profile <id>` hint |
| Running `pulse sync` twice in the same ISO week | Ingests only delta since `last_sync_at - 2h`, re-evaluates full ISO week from SQLite (reusing cached evaluations for earlier stories), adding new items cleanly without clobbering earlier ones |
| Running `pulse init --days 21` or syncing after a 14-day break | Partitions into `W50 → W51 → W52` chronologically so older weeks backfill into the UI week selector and feed prior-week novelty memory into newer weeks |
| RSS feed backdates `<pubDate>` by 1 hour after last sync | 2-hour overlap buffer (`last_sync_at - 2h`) captures it; SQLite `UNIQUE(profile_id, canonical_url)` prevents duplicates |
| Accidental `pulse init` on a populated profile | Prompts confirmation before sweeping unless `--yes` is passed; other profiles remain completely untouched |
| Uncommitted code edits during `pulse sync` | Git allowlist guard refuses to commit/push, reporting dirty paths cleanly while leaving local exports intact |
| Running `--mock` smoke tests | Automatically disables auto-publish so mock entries never push to GitHub Pages |
| Existing v2 SQLite DB opened after upgrading | Forward migration v3 (`PRAGMA user_version = 3`) creates `profile_sync_state` atomically |

---

## Acceptance Criteria (Backlog M6-T1)

Implementation may be marked complete only when **all** of the following pass:

1. **SQLite Migration v3 & Profile Purge (`src/pulse/db/`):**
   - Upgrading a v2 database applies migration v3 cleanly (`PRAGMA user_version == 3`) creating `profile_sync_state`.
   - `upsert_profile_sync_state()` / `get_profile_sync_state()` round-trip accurately.
   - `purge_profile(profile_id)` removes all data for the target profile across all 7 tables while leaving a second profile's data 100% intact.
2. **Dynamic Lookback, Same-Week Accumulation & Multi-Week Backfill (`src/pulse/pipeline/runner.py`):**
   - `run_init(...)` sweeps existing profile DB rows + `reports/<profile>-*.md`, dynamically partitions multi-week ranges (`e.g. 21 days`) chronologically into multiple `WeeklyBriefing` rows, and records `profile_sync_state(last_mode='init')`.
   - `run_sync(...)` fails fast with `SyncStateError` when no prior sync state exists (without explicit `--days`/`--since`), computes `max(last_sync_at - 2h, now - 30d)` when state exists, **adds new items into the current ISO week** when run twice in the same week (preserving earlier stories and hitting evaluation cache), and creates/updates multiple ISO weeks chronologically when spanning week boundaries.
3. **Safe Auto-Publish (`src/pulse/presentation/publisher.py`):**
   - Hermetic unit tests in a temporary git repo (`tmp_path` + local bare remote) verify:
     - Clean repo with modified `web/public/pulse.json` + `reports/<profile>-*.md` (including deleted swept reports) commits and pushes cleanly.
     - Repo with any dirty unrelated file (e.g., `src/foo.py`) raises `PublishError` without creating a commit or pushing.
     - No-op diff skips commit/push gracefully.
4. **CLI Surface (`src/pulse/presentation/cli.py`):**
   - `pulse init` prompts interactively for timeframe & sweep confirmation (and supports `--days`, `--since`, `--yes`, `--no-publish`, `--mock`).
   - `pulse sync` uses dynamic lookback by default and auto-publishes (with `--no-publish`, `--days`, `--since`, `--mock`).
5. **User vs. Developer Docs Parity & Quality Gates:**
   - `README.md` and `docs/USER_GUIDE.md` cleanly separate **Usage Commands** (`pulse init`, `pulse sync`, `pulse profiles`) from **Development Commands** (`uv sync`, `ruff`, `mypy`, `pytest`, `pulse ui`, `pulse export`, `pulse digest`, `--mock`).
   - `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, `uv run pytest -v`, and `cd web && npm run build` all pass cleanly, and all living docs are committed in sync.
