# ADR 0006: Empirically Curated Source Catalog & Signal Calibration (AI SDLC & AppSec Profiles)

## Status
Accepted (Implemented — Milestone 6 M6-T2)

## Context
The initial starter feeds in [`profiles/ai-sdlc.yaml`](../../profiles/ai-sdlc.yaml) (12 sources) and [`profiles/appsec-pulse.yaml`](../../profiles/appsec-pulse.yaml) (10 sources) proved the end-to-end pipeline, but missed critical primary voices across the modern AI SDLC and AppSec ecosystems:
- **AI SDLC gaps:** Missing crisp product changelogs (GitHub Changelog, VS Code, GitLab Duo), frontier safety/open-weights labs (Google DeepMind, Hugging Face), leading LLM evaluation & testing voices (Hamel Husain, Addy Osmani, Eugene Yan, Datadog Engineering, Playwright, Promptfoo, Inspect AI), open-source coding agents (Gemini CLI, Cline, OpenHands), and practitioner link curation (Latent Space, Lobsters AI). Additionally, neither Anthropic's blog nor Cursor offers an official working RSS feed, requiring explicit community/newsletter coverage (`Latent Space` + expanded `hn-ai-sdlc` queries).
- **AppSec gaps:** Missing cloud & supply-chain security leaders (Wiz, Chainguard Unchained, Datadog Security Labs, Cloudflare Security, Snyk), supply-chain tooling changelogs (`google/osv-scanner`, `sigstore/cosign`), and fast-breaking breach/zero-day reporting (`BleepingComputer`, `The Hacker News`).

Per the Empirical Calibration Sanction in `AGENTS.md`, **50 candidate and starter feeds** were probed read-only on `2026-12-24` using `RssAtomCollector` and `GitHubReleasesCollector` against a 30-day recency window (`2026-11-24 .. 2026-12-24`).

---

## Empirical Probe Results & Selection Criteria

Every source accepted into a Topic Profile must satisfy four strict gates:
1. **Live Reachability & Parser Compatibility:** HTTP `200` and zero parse errors through our stdlib `RssAtomCollector` / `GitHubReleasesCollector` / `CommunityCollector`.
2. **Active Publishing Cadence:** At least `1` concrete item published within the trailing 30 days (eliminating dormant blogs and abandoned community mirrors).
3. **Bounded Signal-to-Noise:** Reject raw firehoses (e.g., MSRC Update Guide's `2,096` raw CVE entries/30d or Vercel's `100` micro-changelog entries/30d) that drown editorial substance.
4. **Canonical Authority Hierarchy:** Primary vendor advisories, release changelogs, and original research receive higher `authority_weight` (`1.25–1.35`) and `is_official_vendor: true` so Stage 2 deduplication elects primary links over secondary aggregators (`0.90–0.95`) while preserving breaking coverage as corroborating `related_links`.

### Empirically Rejected Candidates (Documented to Prevent Re-Addition)

| Candidate | Observed Probe Outcome (2026-12-24) | Reason Rejected |
| :--- | :--- | :--- |
| `anthropic-eng-rss` (community mirror) | `0` items in 30d | Stale/abandoned scraper; covered via `claude-code-releases`, `latent-space`, and `hn-ai-sdlc` (`"anthropic"`) |
| `cursor-changelog-anyfeeds` | `FeedParseError` (HTML root tag) | Broken third-party scraper; covered via `latent-space` and `hn-ai-sdlc` (`"cursor"`) |
| `langfuse-blog` / `mistral-news` | HTTP `404` | Dead RSS endpoints |
| `langchain-blog` / `msrc-blog` | `FeedParseError` (malformed XML) | Unrecoverable invalid XML payload |
| `vercel-blog` | `100` items in 30d | High-frequency micro-changelog noise relative to SDLC signal |
| `msrc-update-guide` | `2,096` items in 30d | Raw Patch Tuesday CVE firehose |
| `aider-releases`, `nuclei-releases`, `gitleaks-releases`, `hamel.substack.com`, `addyosmani.com`, `chip-huyen`, `thorsten-ball`, `wiz-cloud-threat` | `0` items in 30d | Dormant or superseded feed URLs (note: `hamel.dev/index.xml` and `addyo.substack.com/feed` *are* active and accepted!) |

---

## Curated Profile Catalogs

### 1. `profiles/ai-sdlc.yaml` — Balanced High-Signal Tier (`30` Sources)

| Tier | Count | Sources (`id` — `authority_weight`) |
| :--- | :---: | :--- |
| **Official Labs & Platforms (RSS)** | `10` | `github-blog` (1.30), `github-changelog` (1.30), `openai-news` (1.30), `google-developers-blog` (1.25), `deepmind-blog` (1.25), `vscode-blog` (1.30), `gitlab-blog` (1.25), `cloudflare-blog` (1.20), `jetbrains-blog` (1.20), `huggingface-blog` (1.20) |
| **Practitioner & Eval Leaders (RSS)** | `10` | `simon-willison` (1.25), `hamel-husain` (1.30 — `hamel.dev/index.xml`), `addy-osmani` (1.25 — `addyo.substack.com/feed`), `eugene-yan` (1.25), `latent-space` (1.20), `datadog-engineering` (1.20), `sourcegraph-blog` (1.20), `martin-fowler` (1.25), `pragmatic-engineer` (1.20), `infoq-ai-ml` (1.05) |
| **Coding Agent & Eval Releases (GitHub)** | `8` | `claude-code-releases` (1.30), `openai-codex-releases` (1.30), `gemini-cli-releases` (1.25), `playwright-releases` (1.25), `promptfoo-releases` (1.25), `inspect-ai-releases` (1.25), `cline-releases` (1.15), `openhands-releases` (1.15) |
| **Community Corroboration** | `2` | `hn-ai-sdlc` (0.90 — expanded queries: `"anthropic"`, `"cursor"`, `"claude code"`, `"github copilot"`, `"coding agent"`, `"mcp server"`, `"llm eval"`, `"windsurf"`), `lobsters-ai` (1.00 — `https://lobste.rs/t/ai.rss`) |

*(Total: **30** curated sources: 10 official platform blogs/changelogs + 10 practitioner/eval blogs + 8 official GitHub Releases + 2 community corroboration channels.)*

- **Stage 1 Sieve Alignment (`profiles/ai-sdlc.yaml`):**
  - Expand `relevance_rules.required_any_patterns` cleanly to recognize newly added SDLC/eval/testing anchors (`playwright`, `promptfoo`, `inspect`, `cline`, `openhands`, `gitlab duo`, `sourcegraph`, `vscode`, `benchmarks?`, `sandbox(?:es|ed|ing)?`, `harbor`) and plural/inflected forms (`llms?`, `agent(?:s|ic)?`) so concrete releases from all 30 sources pass Stage 1 while unrelated vendor posts (e.g., BGP outages, HR announcements) remain filtered.

### 2. `profiles/appsec-pulse.yaml` — Full High-Signal + Breaking Tier (`19` Sources)

| Tier | Count | Sources (`id` — `authority_weight`) |
| :--- | :---: | :--- |
| **Official Advisories & Primary Research (RSS)** | `8` | `cisa-advisories` (1.35), `project-zero` (1.35), `portswigger-research` (1.35), `datadog-security-labs` (1.30), `chainguard-unchained` (1.30), `github-security` (1.25), `wiz-blog` (1.25), `cloudflare-security` (1.25) |
| **Practitioner & Breaking Reporting (RSS)** | `6` | `trail-of-bits` (1.25), `krebs-on-security` (1.20), `snyk-blog` (1.15), `schneier-security` (1.10), `bleepingcomputer` (0.95), `the-hacker-news` (0.95) |
| **AppSec & Supply-Chain Releases (GitHub)** | `4` | `semgrep-releases` (1.25), `trivy-releases` (1.25), `osv-scanner-releases` (1.25), `cosign-releases` (1.25) |
| **Community Corroboration** | `1` | `hn-appsec` (0.90) |

- **Authority Calibration Rationale:** Setting `bleepingcomputer` and `the-hacker-news` to `is_official_vendor: false` and `authority_weight: 0.95` ensures breaking incidents are captured immediately, while Stage 2 deduplication automatically elects primary advisories/research (`CISA`, `Project Zero`, `Wiz`, `Chainguard`, `Datadog Security Labs`) as canonical URLs whenever both cover the same vulnerability.

---

## Operational & Rate-Limit Analysis

| Constraint | Impact | Mitigation |
| :--- | :--- | :--- |
| GitHub REST API unauthenticated limit (`60 req/hr`) | `ai-sdlc` uses `8` calls/sync; `appsec-pulse` uses `4` calls/sync (`12` total across both profiles) | Fits comfortably within `60/hr` for normal runs (~5× headroom); setting optional `GITHUB_TOKEN` raises limit to `5,000/hr` |
| Higher weekly raw-item volume (~200–400 items/week) | More items enter Stage 1/2 | Stage 1 regex sieve runs in <20 ms; Stage 2 deduplication collapses cross-outlet overlap; Stage 3 pre-ranking cap (`DEFAULT_MAX_CLUSTERS_TO_RANK = 30`) keeps local `agy` runtime bounded (~2–3 min cold, <30s incremental) |
| Single frequent-release repo (e.g., `claude-code`, `openhands`) | Could dominate Top 10 slots | Stage 3 soft source diversity dampening (`-0.06` after 2nd story per source) prevents any single feed from crowding out the briefing |

---

## Acceptance Criteria (Backlog M6-T2)

Implementation may be marked complete only when **all** of the following pass:

1. **Profile Schema Validation:**
   - `load_profile("ai-sdlc", Path("profiles"))` loads all `30` curated sources with unique IDs, valid URLs, and valid compiled regexes.
   - `load_profile("appsec-pulse", Path("profiles"))` loads all `19` curated sources with unique IDs, valid URLs, and valid compiled regexes.
   - `uv run pulse profiles` displays both upgraded profiles cleanly.
2. **Sieve Precision & Coverage Tests:**
   - Hermetic offline unit tests verify Stage 1 `AntiFluffSieve` passes representative items from the newly added sources (e.g., Hamel Husain benchmark critique, Addy Osmani agent testing, Datadog CI/CD AI measurement, Playwright/Promptfoo/Inspect AI releases, Chainguard PyPI compromise, Datadog Security Labs RCE, OSV-Scanner release) while still dropping fluff and off-topic posts.
   - Stage 2 deduplication test verifies primary security research (`Chainguard` / `Wiz`, weight `1.25–1.30`, official) beats breaking-news aggregators (`BleepingComputer` / `The Hacker News`, weight `0.95`) during canonical URL election.
3. **Quality & Doc Parity Gates:**
   - `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, `uv run pytest -v`, and `cd web && npm run build` all pass cleanly.
   - `docs/adr/0006-curated-source-catalog-and-signal-calibration.md` (`Status: Accepted`), `docs/BACKLOG.md`, `README.md`, and `docs/USER_GUIDE.md` are updated in sync before committing.
