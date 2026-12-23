"""Deterministic, non-degenerate offline MockProvider for tests and smoke runs."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from pulse.core.models import (
    EventStatus,
    LLMProviderName,
    PriorBriefingItem,
    StoryCluster,
    TopicProfile,
)
from pulse.providers.base import (
    EditorCurationOutput,
    EditorialLLMOutput,
    ShortlistCandidate,
    StoryDropDirective,
    StoryMergeDirective,
)

_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_MOCK_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "into",
        "your",
        "our",
        "new",
        "how",
        "why",
        "what",
        "about",
    }
)
_UPDATE_MARKERS = re.compile(
    r"\b(?:ga|generally available|v[2-9]|security|cve|pricing|benchmark|post[- ]mortem|outage)\b",
    re.IGNORECASE,
)
_TEASER_MARKERS = re.compile(
    r"\b(?:teaser|rumor|coming soon|stay tuned|waitlist|speculation)\b",
    re.IGNORECASE,
)


def _content_tokens(text: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall(text.lower()) if tok not in _MOCK_STOP}


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    union = len(left | right)
    return len(left & right) / union if union else 0.0


def _pseudo_unit(seed: str, salt: str) -> float:
    digest = hashlib.sha256(f"{seed}:{salt}".encode()).digest()
    raw_int = int.from_bytes(digest[:4], "big")
    return raw_int / float(0xFFFFFFFF)


def _select_category(cluster: StoryCluster, categories: Sequence[str], seed: str) -> str:
    blob = f"{cluster.canonical_title} {cluster.combined_excerpt}".lower()
    best_cat: str | None = None
    best_hits = 0
    for category in categories:
        cat_tokens = _content_tokens(category)
        hits = sum(1 for tok in cat_tokens if tok in blob)
        if hits > best_hits:
            best_hits = hits
            best_cat = category
    if best_cat is not None:
        return best_cat
    idx = int(_pseudo_unit(seed, "cat") * len(categories)) % len(categories)
    return categories[idx]


class MockProvider:
    """Deterministic offline LLM provider with realistic pseudo-entropy and rehash detection."""

    @property
    def provider_name(self) -> LLMProviderName:
        return "mock"

    @property
    def model_name(self) -> str:
        return "mock-deterministic-v1"

    async def evaluate_story(
        self,
        cluster: StoryCluster,
        profile: TopicProfile,
        prior_memory: Sequence[PriorBriefingItem] = (),
    ) -> EditorialLLMOutput:
        seed = f"{cluster.id}:{profile.rubric_hash()}"
        title_tokens = _content_tokens(cluster.canonical_title)

        # Check 4-week prior memory for simulated rehash / material update detection
        event_status: EventStatus = "new_event"
        related_prior_week: str | None = None
        for prior in prior_memory:
            overlap = _jaccard(title_tokens, _content_tokens(prior.headline))
            if overlap >= 0.50:
                related_prior_week = prior.iso_week
                if _UPDATE_MARKERS.search(cluster.canonical_title):
                    event_status = "material_update"
                else:
                    event_status = "rehash_or_commentary"
                break

        is_teaser = bool(_TEASER_MARKERS.search(cluster.canonical_title))
        vendor_bonus = 0.12 if cluster.is_official_vendor else 0.0
        outlet_bonus = min(0.10, 0.04 * (cluster.outlet_count - 1))
        excerpt_bonus = 0.06 if len(cluster.combined_excerpt) >= 80 else 0.0

        concreteness = (
            0.22
            if is_teaser
            else (0.55 + vendor_bonus + excerpt_bonus + 0.24 * _pseudo_unit(seed, "concrete"))
        )
        impact = 0.45 + vendor_bonus + outlet_bonus + 0.30 * _pseudo_unit(seed, "impact")
        novelty = (
            0.25
            if event_status == "rehash_or_commentary"
            else 0.50 + 0.42 * _pseudo_unit(seed, "novelty")
        )

        concreteness = round(min(0.98, max(0.15, concreteness)), 4)
        impact = round(min(0.98, max(0.20, impact)), 4)
        novelty = round(min(0.98, max(0.15, novelty)), 4)

        category = _select_category(cluster, profile.categories, seed)
        excerpt_snippet = cluster.combined_excerpt.strip()[:160]
        summary = f"{cluster.primary_source_name} published '{cluster.canonical_title}'. " + (
            excerpt_snippet
            if excerpt_snippet
            else "Concrete product and engineering details are covered in the primary link."
        )
        why_it_matters = (
            f"Relevant for {profile.editorial_rubric.audience.rstrip('.')} "
            f"tracking shifts in {category}."
        )

        return EditorialLLMOutput(
            headline=cluster.canonical_title[:140],
            summary=summary,
            why_it_matters=why_it_matters,
            category=category,
            event_status=event_status,
            related_prior_week=related_prior_week,
            concreteness_score=concreteness,
            impact_score=impact,
            novelty_score=novelty,
            is_fluff=is_teaser,
        )

    async def curate_shortlist(
        self,
        candidates: Sequence[ShortlistCandidate],
        profile: TopicProfile,
        prior_memory: Sequence[PriorBriefingItem] = (),
    ) -> EditorCurationOutput:
        del profile
        merges: list[StoryMergeDirective] = []
        drops: list[StoryDropDirective] = []

        # 1. Sweep residual prior-memory rehashes
        dropped_ids: set[str] = set()
        for candidate in candidates:
            cand_tokens = _content_tokens(candidate.headline)
            for prior in prior_memory:
                if _jaccard(cand_tokens, _content_tokens(prior.headline)) >= 0.55 and not (
                    _UPDATE_MARKERS.search(candidate.headline)
                ):
                    drops.append(
                        StoryDropDirective(
                            story_id=candidate.story_id,
                            reason=f"Warm recap of {prior.iso_week} story '{prior.headline}'",
                        )
                    )
                    dropped_ids.add(candidate.story_id)
                    break

        # 2. Merge paraphrased same-week candidate pairs with strong token overlap
        remaining = [c for c in candidates if c.story_id not in dropped_ids]
        consumed: set[str] = set()
        for idx, left in enumerate(remaining):
            if left.story_id in consumed:
                continue
            left_tokens = _content_tokens(f"{left.headline} {left.summary}")
            group: list[ShortlistCandidate] = [left]
            for right in remaining[idx + 1 :]:
                if right.story_id in consumed:
                    continue
                right_tokens = _content_tokens(f"{right.headline} {right.summary}")
                if _jaccard(left_tokens, right_tokens) >= 0.50:
                    group.append(right)
                    consumed.add(right.story_id)
            if len(group) > 1:
                consumed.add(left.story_id)
                group.sort(
                    key=lambda item: (item.is_official_vendor, item.composite_score, item.story_id),
                    reverse=True,
                )
                merges.append(
                    StoryMergeDirective(
                        keep_story_id=group[0].story_id,
                        merge_story_ids=[dup.story_id for dup in group[1:]],
                        reason="Deterministic semantic overlap merge",
                    )
                )

        return EditorCurationOutput(merges=merges, drops=drops)
