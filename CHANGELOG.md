# Changelog

## [0.2.0](https://github.com/cdr74/news-pulse/compare/v0.1.0...v0.2.0) (2026-12-24)


### Features

* **cli,pipeline:** implement dynamic lookback, multi-week init/sync, safe auto-publish, and user/dev doc separation (Ref: ADR-0005, Backlog M6-T1) ([88ec4a1](https://github.com/cdr74/news-pulse/commit/88ec4a1de50d14b2524582fa1530c4bc7ba021e1))
* **cli,web:** implement pipeline runner, pulse CLI, exports, and Editorial Briefing Reader SPA (Ref: ADR-0004, Backlog M4-T1, M4-T2, M4-T3) ([8a835a8](https://github.com/cdr74/news-pulse/commit/8a835a86904b5cfc79056e39e66dc00a5160e32a))
* **cli:** default pulse init and pulse sync to all profiles with single-commit publish (Ref: ADR-0005, Backlog M6-T1) ([a2a7fd3](https://github.com/cdr74/news-pulse/commit/a2a7fd342aeb356bdaa756f4fee06eeea35e3f74))
* **core,db:** implement domain models, profile loader, and SQLite repository (Ref: ADR-0001, Backlog M1-T2, M1-T3) ([5c5dc64](https://github.com/cdr74/news-pulse/commit/5c5dc64521305fcb519f8fb949d3f0b8c8558eab))
* **ingestion,pipeline:** implement multi-channel collectors and Stage 1 anti-fluff sieve (Ref: ADR-0002, Backlog M2-T1, M2-T2, M2-T3) ([f5e9768](https://github.com/cdr74/news-pulse/commit/f5e97683cf3f133c15275c2629c0e75ec2e546ab))
* **pipeline,providers:** implement 3-layer deduplication, 4-week novelty memory, LLM providers, and Stage 3 ranker (Ref: ADR-0003, Backlog M3-T1, M3-T2, M3-T3, M3-T4) ([2523d6e](https://github.com/cdr74/news-pulse/commit/2523d6e57a8f774e05769b02b618119ce1bcc991))
* **profiles:** add Cybersecurity & AppSec profile and multi-profile portability tests (Ref: ADR-0000, Backlog M5-T2) ([ff51253](https://github.com/cdr74/news-pulse/commit/ff51253702e8d16f04dc76f2d5334d03b1168251))
* **profiles:** upgrade ai-sdlc and appsec-pulse with empirically curated feeds (Ref: ADR-0006, Backlog M6-T2) ([cacb3dc](https://github.com/cdr74/news-pulse/commit/cacb3dc22d7ffdcab421fc9c363a180c46e304ca))


### Bug Fixes

* **ci:** remove invalid job-level hashFiles expression and add configure-pages in pages.yml (Ref: Backlog M5-T1) ([fc16aff](https://github.com/cdr74/news-pulse/commit/fc16aff6068e5512ba89a227a99e7a4161d87ac0))
* **providers,cli:** pass agy prompt via --print flag, surface LLM errors, and publish 2026-W52 briefing (Ref: ADR-0003, ADR-0004) ([e87930e](https://github.com/cdr74/news-pulse/commit/e87930e0e4affecd835c179b9580d89b5ffff6c4))


### Documentation

* **backlog:** add Milestone 6 tasks for dynamic lookback and curated source expansion (Ref: Backlog M6-T1, M6-T2) ([f791899](https://github.com/cdr74/news-pulse/commit/f791899f677bd06178a73de69e91f790ef176e81))
* **backlog:** mark Milestone 5 live Pages and Release Please verification complete (Ref: Backlog M5-T1) ([20b3172](https://github.com/cdr74/news-pulse/commit/20b3172329221201c63d058cfd08b4232092fe40))

## Changelog

All notable changes to this project will be documented in this file.
