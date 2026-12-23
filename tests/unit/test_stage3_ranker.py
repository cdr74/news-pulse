"""Hermetic unit tests for Stage 3 EditorialRanker (Layers 2 & 3 + soft diversity)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pulse.core.models import (
    EditorialEvaluation,
    EventStatus,
    LLMProviderName,
    PriorBriefingItem,
    StoryCluster,
    TopicProfile,
    compute_eval_cache_key,
)
from pulse.core.profiles import load_profile
from pulse.pipeline import EditorialRanker
from pulse.providers import (
    EditorCurationOutput,
    EditorialLLMOutput,
    LLMProviderError,
    ShortlistCandidate,
    StoryDropDirective,
    StoryMergeDirective,
)

NOW = datetime(2026, 12, 23, 14, 0, 0, tzinfo=UTC)
WINDOW_START = NOW - timedelta(days=7)


def _cluster(
    slug: str,
    *,
    source_id: str = "vendor-a",
    source_name: str = "Vendor A",
    is_official: bool = True,
    outlet_count: int = 1,
    points: int = 0,
    hours_ago: int = 12,
) -> StoryCluster:
    return StoryCluster(
        profile_id="ai-sdlc",
        iso_week="2026-W52",
        canonical_url=f"https://{source_id}.example.com/{slug}",
        canonical_title=f"Story {slug}",
        primary_source_id=source_id,
        primary_source_name=source_name,
        is_official_vendor=is_official,
        published_at=NOW - timedelta(hours=hours_ago),
        member_item_ids=[f"item-{slug}"],
        outlet_count=outlet_count,
        community_points=points,
        combined_excerpt=f"Concrete release notes for {slug}.",
    )


class _ScriptedProvider:
    def __init__(
        self,
        outputs: dict[str, EditorialLLMOutput | Exception],
        curation: EditorCurationOutput | Exception | None = None,
    ) -> None:
        self._outputs = outputs
        self._curation = curation or EditorCurationOutput()
        self.eval_calls: list[str] = []
        self.curation_calls: int = 0

    @property
    def provider_name(self) -> LLMProviderName:
        return "mock"

    @property
    def model_name(self) -> str:
        return "scripted-v1"

    async def evaluate_story(
        self,
        cluster: StoryCluster,
        profile: TopicProfile,
        prior_memory: Sequence[PriorBriefingItem] = (),
    ) -> EditorialLLMOutput:
        del profile, prior_memory
        self.eval_calls.append(cluster.id)
        item = self._outputs[cluster.id]
        if isinstance(item, Exception):
            raise item
        return item

    async def curate_shortlist(
        self,
        candidates: Sequence[ShortlistCandidate],
        profile: TopicProfile,
        prior_memory: Sequence[PriorBriefingItem] = (),
    ) -> EditorCurationOutput:
        del candidates, profile, prior_memory
        self.curation_calls += 1
        if isinstance(self._curation, Exception):
            raise self._curation
        return self._curation


def _eval_out(
    headline: str,
    *,
    category: str = "Coding Agents & IDEs",
    event_status: EventStatus = "new_event",
    concreteness: float = 0.85,
    impact: float = 0.85,
    novelty: float = 0.80,
    is_fluff: bool = False,
) -> EditorialLLMOutput:
    return EditorialLLMOutput(
        headline=headline,
        summary=f"Summary for {headline}.",
        why_it_matters=f"Matters for {headline}.",
        category=category,
        event_status=event_status,
        concreteness_score=concreteness,
        impact_score=impact,
        novelty_score=novelty,
        is_fluff=is_fluff,
    )


async def test_ranker_enforces_cache_novelty_fluff_gate_and_fault_isolation() -> None:
    profile = load_profile("ai-sdlc", Path("profiles"))
    prior = [
        PriorBriefingItem(
            iso_week="2026-W51",
            story_id="p1",
            headline="Prior Launch",
            summary="Shipped last week.",
            url="https://example.com/prior",
            primary_source="Vendor",
        )
    ]
    cache_key = compute_eval_cache_key(profile.rubric_hash(), prior)

    c_cached = _cluster("cached-hit")
    c_rehash = _cluster("rehash-drop")
    c_low_update = _cluster("weak-update-drop")
    c_high_update = _cluster("strong-update-keep")
    c_fluff = _cluster("fluff-drop")
    c_failing = _cluster("provider-error")

    cached_eval = EditorialEvaluation(
        story_id=c_cached.id,
        rubric_hash=cache_key,
        provider_name="mock",
        model_name="cached",
        headline="Cached Blockbuster Launch",
        summary="Cached summary.",
        why_it_matters="Cached impact.",
        category="Models & APIs",
        event_status="new_event",
        concreteness_score=0.92,
        impact_score=0.90,
        novelty_score=0.88,
        composite_score=0.904,
        is_fluff=False,
        evaluated_at=NOW,
    )

    provider = _ScriptedProvider(
        outputs={
            c_rehash.id: _eval_out("Warm Recap", event_status="rehash_or_commentary"),
            c_low_update.id: _eval_out(
                "Minor Follow-Up", event_status="material_update", novelty=0.40
            ),
            c_high_update.id: _eval_out(
                "Major GA Update", event_status="material_update", novelty=0.82
            ),
            c_fluff.id: _eval_out("Vaporware Teaser", is_fluff=True),
            c_failing.id: LLMProviderError("temporary CLI timeout"),
        }
    )

    ranker = EditorialRanker(provider, max_concurrency=3)
    res = await ranker.rank_week(
        profile=profile,
        iso_week="2026-W52",
        clusters=[c_cached, c_rehash, c_low_update, c_high_update, c_fluff, c_failing],
        window_start=WINDOW_START,
        window_end=NOW,
        total_ingested=50,
        total_passed_sieve=20,
        prior_memory=prior,
        cached_evaluations={c_cached.id: cached_eval},
        now=NOW,
    )

    assert res.cache_hits == 1
    assert c_cached.id not in provider.eval_calls
    assert res.failed_story_ids == [c_failing.id]
    assert [e.story_id for e in res.briefing.entries] == [c_cached.id, c_high_update.id]


async def test_ranker_layer3_curation_merges_promotes_official_drops_and_degrades_gracefully() -> (
    None
):
    profile = load_profile("ai-sdlc", Path("profiles"))
    c_official = _cluster(
        "official-codex",
        source_id="openai-news",
        source_name="OpenAI News",
        is_official=True,
        outlet_count=1,
    )
    c_paraphrase = _cluster(
        "blog-terminal-agent",
        source_id="infoq",
        source_name="InfoQ",
        is_official=False,
        outlet_count=1,
        points=180,
    )
    c_residual_rehash = _cluster(
        "warmed-over",
        source_id="newsletter",
        source_name="Newsletter",
        is_official=False,
    )

    # Even if Editor suggests keeping secondary blog, ranker promotes official vendor as keeper
    curation = EditorCurationOutput(
        merges=[
            StoryMergeDirective(
                keep_story_id=c_paraphrase.id,
                merge_story_ids=[c_official.id, "hallucinated-id"],
                reason="Same launch phrased differently",
            )
        ],
        drops=[
            StoryDropDirective(story_id=c_residual_rehash.id, reason="Rehash of W51"),
            StoryDropDirective(story_id="nonexistent-id", reason="Hallucinated drop"),
        ],
    )
    provider = _ScriptedProvider(
        outputs={
            c_official.id: _eval_out("OpenAI Releases Codex CLI 2.0", concreteness=0.90),
            c_paraphrase.id: _eval_out("Deep Dive Into OpenAI Terminal Agent", concreteness=0.85),
            c_residual_rehash.id: _eval_out("Old News Revisited", concreteness=0.75),
        },
        curation=curation,
    )

    res = await EditorialRanker(provider).rank_week(
        profile=profile,
        iso_week="2026-W52",
        clusters=[c_official, c_paraphrase, c_residual_rehash],
        window_start=WINDOW_START,
        window_end=NOW,
        total_ingested=10,
        total_passed_sieve=5,
        now=NOW,
    )

    assert res.curation_merges_applied == 1
    assert res.curation_drops_applied == 1
    assert res.curation_error is None
    assert len(res.briefing.entries) == 1

    entry = res.briefing.entries[0]
    assert entry.story_id == c_official.id
    assert entry.url == c_official.canonical_url
    assert entry.outlet_count == 2
    assert any(link.url == c_paraphrase.canonical_url for link in entry.related_links)

    # Graceful degradation if Editor-in-Chief fails
    failing_editor = _ScriptedProvider(
        outputs={
            c_official.id: _eval_out("OpenAI Releases Codex CLI 2.0"),
            c_paraphrase.id: _eval_out("Second Story"),
        },
        curation=LLMProviderError("editor timeout"),
    )
    res_degraded = await EditorialRanker(failing_editor).rank_week(
        profile=profile,
        iso_week="2026-W52",
        clusters=[c_official, c_paraphrase],
        window_start=WINDOW_START,
        window_end=NOW,
        total_ingested=10,
        total_passed_sieve=5,
        now=NOW,
    )
    assert res_degraded.curation_error == "editor timeout"
    assert len(res_degraded.briefing.entries) == 2


async def test_ranker_applies_soft_source_diversity_dampening() -> None:
    profile = load_profile("ai-sdlc", Path("profiles")).model_copy(update={"top_n": 4})

    v1 = _cluster("v1", source_id="github-blog", source_name="GitHub Blog")
    v2 = _cluster("v2", source_id="github-blog", source_name="GitHub Blog")
    v3 = _cluster("v3", source_id="github-blog", source_name="GitHub Blog")
    other = _cluster("other", source_id="cloudflare-blog", source_name="Cloudflare Blog")

    provider = _ScriptedProvider(
        outputs={
            v1.id: _eval_out("GitHub Launch 1", concreteness=0.92, impact=0.92, novelty=0.90),
            v2.id: _eval_out("GitHub Launch 2", concreteness=0.90, impact=0.90, novelty=0.88),
            # Without dampening v3 (0.876) would beat other (0.85);
            # With -0.06 penalty on 3rd story from same source, 0.816 < 0.85 so `other` ranks #3
            v3.id: _eval_out("GitHub Launch 3", concreteness=0.88, impact=0.88, novelty=0.86),
            other.id: _eval_out(
                "Cloudflare Sandboxes", concreteness=0.85, impact=0.85, novelty=0.85
            ),
        }
    )

    res = await EditorialRanker(provider, enable_curation_pass=False).rank_week(
        profile=profile,
        iso_week="2026-W52",
        clusters=[v1, v2, v3, other],
        window_start=WINDOW_START,
        window_end=NOW,
        total_ingested=4,
        total_passed_sieve=4,
        now=NOW,
    )

    assert [e.story_id for e in res.briefing.entries] == [v1.id, v2.id, other.id, v3.id]
