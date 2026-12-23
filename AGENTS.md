# AGENTS.md - Project Directives & Verification Standards

## 1. Execution Protocol & Phase Gates

### Phase 1: Architectural Deliberation & Specification
- When exploring, planning, or designing, deliverables are strictly limited to documentation: Architecture Decision Records in `docs/adr/`, architecture design updates in `docs/design/`, or task specifications in `docs/BACKLOG.md`.
- **Constraint:** Do not create or edit files in `src/`, `tests/`, or `web/` during Phase 1. Wait for explicit user confirmation (e.g., `"ADR approved"`, `"Proceed"`) before writing implementation code.
- **Empirical Calibration Sanction:** Before locking numerical thresholds, filter rules, or ranking weights in an ADR, run non-mutating, read-only probes against real feed samples or local SQLite snapshots to ground decisions in observed distributions.

### Phase 2: Autonomous Implementation
- Once an ADR or specification is explicitly approved, execute implementation with full autonomy across code and test suites.
- Adhere strictly to the data contracts, interfaces, and module boundaries specified in the referenced ADR.
- Run linters, strict type checks, and tests continuously until all checks pass cleanly.

---

## 2. Essential Commands & Workflows

### Backend (Python via `uv`)
- **Environment Sync:** `uv sync --all-extras --dev`
- **Lint & Auto-format:** `uv run ruff check --fix . && uv run ruff format .`
- **Format Check (CI Parity):** `uv run ruff format --check .`
- **Strict Type Check:** `uv run mypy src tests`
- **Test Suite:** `uv run pytest -v`
- **CLI Check:** `uv run pulse --version`

### Frontend (`web/` via `npm`, once initialized in Milestone 4)
- **Install Dependencies:** `cd web && npm ci`
- **Type Check & Build:** `cd web && npm run build`

---

## 3. Engineering Constraints & Invariants

- **Domain-Agnostic Core:** Core code in `src/pulse/` must never hardcode a specific subject (such as AI SDLC). All feeds, keywords, anti-fluff rules, category tags, and editorial prompt rubrics must load dynamically from YAML Topic Profiles in `profiles/*.yaml`.
- **Zero-Container Local Persistence:** Persistence in `src/pulse/db/` must use embedded **SQLite** (via standard `sqlite3` or async `aiosqlite` / SQLAlchemy 2.0) with no external database container requirement.
- **Core Decoupling:** Domain models in `src/pulse/core/` must remain pure Pydantic v2 models with zero imports from `src/pulse/db/` or `src/pulse/providers/`.
- **Type Rigor:** Full compliance with `mypy --strict`. No untyped public functions, bare `Any` types, or silenced `# type: ignore` comments without documented justification.
- **Hermetic Offline Tests:** All unit and integration tests must run deterministically offline without external network calls or live LLM invocations. Use `httpx.MockTransport`, temporary SQLite databases, and non-degenerate deterministic mock providers.
- **Subprocess Safety (`agy` CLI):** Any CLI-backed LLM provider must isolate its working directory (`cwd=tempfile.gettempdir()`) and pass `--disable-slash-commands` so scraped web content can never mutate repository files or trigger slash commands.
- **Traceable Conventional Commits:** Every commit must follow Conventional Commits and reference the corresponding ADR and Backlog task ID:
  `feat(pipeline): implement 7-day event deduplication (Ref: ADR-0003, Backlog M3-T2)`
- **CI-Driven Releases Only:** Never tag or cut releases manually from local workstations; releases are driven exclusively by Release Please via GitHub Actions.

---

## 4. Pre-Commit & Release Documentation Parity Gate (Hard Block)

Before executing **any** `git commit`, `git push`, or release merge, complete all four steps in order:

1. **Validation Suite Pass:** Confirm `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, `uv run pytest -v` (and `cd web && npm run build` once `web/` exists) all pass cleanly.
2. **Mandatory Documentation Parity Audit:** Inspect `git diff --stat` and audit **every** living Markdown document affected by the changes—explicitly including late UI, CLI, or behavioral tweaks made during review:
   - `README.md` (capabilities, commands, test counts, ADR & milestone indexes)
   - `docs/USER_GUIDE.md` (CLI flags/commands, `.env` variables, profile schema, UI views, scoring rubric)
   - `docs/design/architecture.md` (pipeline stages, schemas, SQLite tables, `pulse.json` contract)
   - `docs/BACKLOG.md` (task descriptions and completion status)
   - Active `docs/adr/XXXX-*.md` (entire body, Mermaid diagrams, and trade-offs—never just the top summary)
3. **Working-Tree & Artifact Integrity:** Verify `git status` contains zero unintended mutations, stray local DB files (`data/*.db`), or test-clobbered static export bundles.
4. **Atomic Commit Discipline:** Stage and commit all required documentation updates **in the same commit (or strictly prior to pushing/releasing)**—never push a feature or release commit first and patch docs afterward.
