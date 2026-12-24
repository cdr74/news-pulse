# AI SDLC Product Pulse — 2026-W51

- **Window:** 2026-12-14 – 2026-12-20
- **Generated:** 2026-12-24T09:45:50Z
- **Funnel:** 148 scanned → 105 sieved → 98 stories → **Top 10**

---

## 1. [Claude Code v2.1.352 Adds Stacked PR Reviews, Parameter-Scoped MCP Rules, and Enterprise Plugin Redirects](https://github.com/anthropics/claude-code/releases/tag/v2.1.352)

- **Category:** `Coding Agents & IDEs` · **Source:** Claude Code Releases *(Official)* · **Coverage:** 1 outlet · **Score:** `0.88` · **Published:** 2026-12-17

Anthropic released Claude Code v2.1.352 with `/code-review --stack` for reviewing stacked branches in a single pass—posting `--comment` findings to each branch's pull request—alongside multi-repository tabs in `/diff`. For enterprise governance, the release adds parameter-level `deny` and `ask` rules on MCP tools (e.g., scoping GitHub PR creation by repository pattern), `pluginRedirects` to move users to internally vetted marketplace plugins, and `OTEL_LOG_TOOL_NAMES` to log MCP, skill, and plugin names without tool inputs. It also introduces `sandbox.network.allowLocalPorts` for selective macOS localhost access, `/fast` mode on Anthropic-managed Google Cloud models (Opus 5.5 and the newest Fable), Rust SDK support in `/claude-api`, and `/doctor` diagnostics.

> **Why it matters:** Parameter-scoped MCP permission rules and managed plugin redirects give engineering leaders enforceable, fine-grained governance over agent tool usage and third-party extensions without stalling developer workflows. Native stacked-branch reviews and multi-repo diffing also remove friction for teams working across stacked PRs and multi-repository workspaces.

## 2. [JetBrains Ships Junie Local Preview Running Qwen4-35B-A3B at 500K Context on 12 GB GPUs](https://blog.jetbrains.com/junie/2026/12/qwen4-35b-junie-local)

- **Category:** `Coding Agents & IDEs` · **Source:** JetBrains Blog *(Official)* · **Coverage:** 1 outlet · **Score:** `0.85` · **Published:** 2026-12-17

JetBrains released an early preview in Junie Local enabling both Qwen4-35B-A3B and Inkling-2-Mini to run on 12 GB NVIDIA GPUs with up to a 500K-token context window and full FP8 coding quality. Powered by JetBrains' optimized Strata fork on NVIDIA GPUs and Splash on macOS, Qwen4-35B-A3B reaches up to 4,410 / 167 tok/s (prefill/decode) on a 12 GB RTX 4070 SUPER and up to 6,869 / 324 tok/s on a 16 GB RTX 5070 Ti while keeping system RAM under 20 GiB. The post also details how prioritizing hot Mixture-of-Experts weights in VRAM while offloading colder experts to system RAM over PCIe sustains long-context throughput when quantized model weights still exceed GPU memory.

> **Why it matters:** Running 500K-context coding models at 167+ decode tokens per second on 12 GB GPUs makes privacy-preserving, zero-API-cost local coding agents realistic on mainstream developer hardware. Engineering leaders operating in regulated or cost-sensitive environments can pilot high-throughput local agent workflows in Junie Local without procuring high-VRAM enterprise GPUs.

## 3. [GitLab 19.7 Releases GA Secret Scanning Engine With Validity Checks and Major Speed Gains](https://about.gitlab.com/blog/gitlab-secret-scanning)

- **Category:** `Security & Governance` · **Source:** GitLab Blog *(Official)* · **Coverage:** 1 outlet · **Score:** `0.84` · **Published:** 2026-12-17

GitLab 19.7 brings GitLab Secret Scanning to general availability for Ultimate customers across GitLab.com, Self-Managed, and Dedicated deployments, debuting as a new engine for pipeline secret detection. In GitLab's testing against its prior Gitleaks-based analyzer, the redesigned scanner ran 380% faster on average—cutting full Git history scans by up to 54%—while catching 180% more leaked credentials and reducing false positives by 86% through contextual filtering. The release also adds per-project confidence levels and validity checks to flag exposed secrets that are still active.

> **Why it matters:** Higher volumes of agent-generated pull requests raise the risk of hard-coded credentials slipping past manual review, making automated pipeline detection an essential AI SDLC guardrail. Lowering false-positive noise and verifying whether leaked credentials remain active helps engineering and security teams triage real exposures faster without stalling CI queues.

## 4. [GitLab 19.7 Launches Skill Analyzer in Early Access to Detect Risky Agent SKILL.md Files](https://about.gitlab.com/blog/agent-skill-scanning)

- **Category:** `Security & Governance` · **Source:** GitLab Blog *(Official)* · **Coverage:** 1 outlet · **Score:** `0.83` · **Published:** 2026-12-17

GitLab has released Skill Analyzer in early access with GitLab 19.7 as an agentic flow on the GitLab Duo Agent Platform that scans repository-hosted SKILL.md files for prompt injection, credential exfiltration, and unsafe commands. Because it analyzes repositories directly rather than individual runtimes, one check covers skills consumed by GitLab Duo alongside external coding agents such as Claude Code, Codex, and Grok Build. Findings flow directly into GitLab's vulnerability report with verdicts (malicious, dangerous, suspicious, or risky), confidence scores, and rationales based on commands, URLs, file paths, and mismatches between a skill's stated purpose and its instructions.

> **Why it matters:** Shared SKILL.md files across multi-agent coding setups create a new supply-chain risk for secret theft and unsafe command execution. Routing agent skill scanning through existing merge-request governance and vulnerability triage lets engineering and security leaders enforce consistent guardrails without maintaining tool-specific controls for every coding agent.

## 5. [Claude Code v2.1.353 Brings GA MCP Skills, Multi-Turn JSON Output, and Enterprise Diagnostics](https://github.com/anthropics/claude-code/releases/tag/v2.1.353)

- **Category:** `Coding Agents & IDEs` · **Source:** Claude Code Releases *(Official)* · **Coverage:** 1 outlet · **Score:** `0.79` · **Published:** 2026-12-18

Anthropic released Claude Code v2.1.353, promoting Skills from MCP servers to general availability and adding an `earlier_results` field to `claude -p --output-format json` so headless callers capture earlier-turn answers when background work starts another turn. The update also adds `{ asApp: true }` to `$.mcp.call` for invoking model-hidden app-only MCP tools, surfaces Claude Opus 4.1 Bedrock retirement warnings (January 8, 2027), and expands `claude doctor` with organization policy and sandbox override checks. It further ships terminal UX enhancements for Ghostty and kitty alongside regression fixes for macOS managed sandboxes, plugin secret preservation during `pluginRedirects`, subagent working directories, and `--teleport` branch handling.

> **Why it matters:** GA MCP skills and multi-turn headless JSON output simplify standardizing Claude Code across automated pipelines and internal developer platforms. For teams governing enterprise rollouts, the added `claude doctor` policy diagnostics, Opus 4.1 retirement alerts, and fixes for managed sandbox and plugin migration regressions directly lower operational friction.

## 6. [Google DeepMind Launches Gemini Live 1 and Full-Duplex Gemini Live Duplex 1 for Developers](https://deepmind.google/blog/introducing-gemini-live-duplex-1-and-gemini-live-1)

- **Category:** `Models & APIs` · **Source:** Google DeepMind Blog *(Official)* · **Coverage:** 1 outlet · **Score:** `0.77` · **Published:** 2026-12-16

Google DeepMind introduced Gemini Live 1 and Gemini Live Duplex 1 via Google AI Studio, Vertex AI, and the Live Interactions API (WebRTC, WebSocket, and BidiGenerateContent). Gemini Live Duplex 1 is Google's first true full-duplex audio-visual model, processing continuous audio and live 1 FPS video streams simultaneously with barge-ins, active listening cues, a 64K context window, and per-second session billing plus separate token charges for background reasoning. Gemini Live 1 targets high-scale production turn-based voice agents with a 128K context window, multimodal inputs, and token-based pricing that includes a 95% implicit context caching discount.

> **Why it matters:** Teams building real-time voice or screen-sharing AI assistants now have production API options spanning low-cost token-metered agents and true full-duplex audio-visual interaction. For engineering and quality leaders, adopting full-duplex models introduces new architecture, cost-governance, and evaluation requirements—shifting test harnesses from turn-based text assertions to continuous-stream latency, interruption handling, and session-duration cost controls.

## 7. [GitLab 19.7 Adds Beta Cross-Project Standard Code Review With Optional Claude Opus 5.5](https://about.gitlab.com/blog/code-review-lite-and-standard)

- **Category:** `CI/CD & DevOps` · **Source:** GitLab Blog *(Official)* · **Coverage:** 1 outlet · **Score:** `0.82` · **Published:** 2026-12-17

GitLab 19.7 introduces Standard review in beta for Code Review Flow, an agentic review tier that starts from the merge request diff and dynamically inspects callers, file history, and related projects accessible to the requester. Unlike the default flat-rate Lite review, Standard decides what additional context to fetch as it runs and surfaced up to 70% more code-level findings per merge request on GitLab's own projects. Top-level group Owners and instance administrators can also switch Standard reviews from Claude Sonnet 5.5 to Claude Opus 5.5 for business-critical services, shared APIs, and multi-project dependencies.

> **Why it matters:** As AI coding agents drive higher daily merge request volume, diff-only AI reviews frequently miss breaking changes in downstream callers, shared libraries, and cross-repository policies. Engineering and QA leaders can target Standard review—with permission-scoped cross-project context and optional Opus 5.5 escalation—specifically at production-critical repos while keeping flat-rate Lite review as the baseline elsewhere.

## 8. [OpenAI Models Build and Optimize Kimi-K3 Inference Kernel on Etched Chips in 28 Hours](https://openai.com/index/faster-inference-with-etched)

- **Category:** `Models & APIs` · **Source:** OpenAI News *(Official)* · **Coverage:** 1 outlet · **Score:** `0.68` · **Published:** 2026-12-18

OpenAI published an engineering showcase with Etched detailing how OpenAI models accelerated inference on Etched chips. Over 28 hours, the models built and optimized a Kimi-K3 inference kernel to reach 97% of its estimated performance ceiling.

> **Why it matters:** Reaching near-ceiling kernel performance in 28 hours demonstrates that AI-assisted coding can now handle specialized low-level performance engineering, not just routine application code. For engineering leaders, automated kernel bring-up on alternative inference silicon also signals faster hardware portability and potential serving-cost reductions as custom accelerators mature.

## 9. [OpenAI Launches GPT-Live-1.2 Bringing Real-Time Full-Duplex Video to ChatGPT and the API](https://openai.com/index/introducing-gpt-live-1-2)

- **Category:** `Models & APIs` · **Source:** OpenAI News *(Official)* · **Coverage:** 1 outlet · **Score:** `0.68` · **Published:** 2026-12-18

OpenAI has released GPT-Live-1.2, bringing full-duplex video capabilities to both ChatGPT and the OpenAI API. The model can observe shared visual streams while simultaneously listening and responding to users in real time.

> **Why it matters:** API access to real-time full-duplex video enables interactive workflows such as live screen-shared debugging, visual QA walkthroughs, and real-time incident assistance. Engineering leaders should review latency, cost, and enterprise privacy controls before adopting continuous video streaming in developer or product workflows.

## 10. [GitLab Adds Daily AI Credit Caps and Per-Capability Spend Controls for Duo Agent Platform](https://about.gitlab.com/blog/gitlab-credits-cost-controls)

- **Category:** `Security & Governance` · **Source:** GitLab Blog *(Official)* · **Coverage:** 1 outlet · **Score:** `0.78` · **Published:** 2026-12-17

GitLab launched daily AI credit caps for Premium and Ultimate customers on GitLab.com, with Self-Managed and Dedicated support slated for an upcoming release. Admins can enforce subscription-wide daily limits that reset at 00:00 UTC alongside monthly caps—blocking GitLab Duo Agent Platform access once either threshold is reached—while applying per-user overrides individually or via CSV. For GitLab Flex customers, new per-capability spend controls also bound how far usage of credit-based products such as Duo Agent Platform or GitLab Orbit can exceed reserved credits.

> **Why it matters:** Agentic coding workloads are highly bursty, meaning a single developer running a large refactor can drain a shared monthly credit pool and leave the rest of the org blocked. Daily pacing, CSV-managed overrides for heavy users like migration leads, and per-capability overage limits give engineering leaders predictable budget guardrails for enterprise agent rollouts.
