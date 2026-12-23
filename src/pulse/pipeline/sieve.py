"""Stage 1 deterministic, profile-driven anti-fluff and relevance sieve."""

from __future__ import annotations

import re
from collections.abc import Sequence

from pulse.core.models import RawNewsItem, SieveResult, TopicProfile

_CLICKBAIT_PUNCT_RE = re.compile(r"(?:!{2,}|\?!)")
_ALL_CAPS_SHOUT_RE = re.compile(r"\b[A-Z]{4,}(?:\s+[A-Z]{4,}){2,}\b")
_VAGUE_TEASER_RE = re.compile(
    r"\b(?:coming soon|stay tuned|sneak peek|waitlist now open)\b",
    re.IGNORECASE,
)

SOFT_FLUFF_DROP_THRESHOLD: float = 0.70


class AntiFluffSieve:
    """Deterministic Stage 1 filter configured purely from a ``TopicProfile``."""

    def __init__(self, profile: TopicProfile) -> None:
        self._profile = profile
        self._required_any: list[tuple[str, re.Pattern[str]]] = [
            (pattern, re.compile(pattern, re.IGNORECASE))
            for pattern in profile.relevance_rules.required_any_patterns
        ]
        self._required_all: list[tuple[str, re.Pattern[str]]] = [
            (pattern, re.compile(pattern, re.IGNORECASE))
            for pattern in profile.relevance_rules.required_all_patterns
        ]
        self._negative_title: list[tuple[str, re.Pattern[str]]] = [
            (pattern, re.compile(pattern, re.IGNORECASE))
            for pattern in profile.relevance_rules.negative_title_patterns
        ]
        self._fluff_drop: list[tuple[str, re.Pattern[str]]] = [
            (pattern, re.compile(pattern, re.IGNORECASE))
            for pattern in profile.fluff_rules.drop_patterns
        ]

    def evaluate(self, item: RawNewsItem) -> SieveResult:
        """Evaluate a single ``RawNewsItem`` and return a structured ``SieveResult``."""
        title = item.title
        combined = f"{title}\n{item.content_excerpt}" if item.content_excerpt else title

        # 1. Hard negative title rejection
        for pattern_text, regex in self._negative_title:
            if regex.search(title):
                return SieveResult(
                    item_id=item.id,
                    passed=False,
                    relevance_score=0.0,
                    fluff_score=1.0,
                    reasons=[f"negative_title:{pattern_text}"],
                )

        # 2. Hard profile anti-fluff drop rules
        for pattern_text, regex in self._fluff_drop:
            if regex.search(combined):
                return SieveResult(
                    item_id=item.id,
                    passed=False,
                    relevance_score=0.0,
                    fluff_score=1.0,
                    reasons=[f"fluff_pattern:{pattern_text}"],
                )

        # 3. Profile relevance anchors (required_all + required_any)
        active_patterns = [*self._required_all, *self._required_any]
        for pattern_text, regex in self._required_all:
            if not regex.search(combined):
                return SieveResult(
                    item_id=item.id,
                    passed=False,
                    relevance_score=0.0,
                    fluff_score=0.0,
                    reasons=[f"missing_required_all:{pattern_text}"],
                )

        if self._required_any and not any(
            regex.search(combined) for _, regex in self._required_any
        ):
            return SieveResult(
                item_id=item.id,
                passed=False,
                relevance_score=0.0,
                fluff_score=0.0,
                reasons=["no_relevance_match"],
            )

        # Compute continuous deterministic relevance score in [0.0, 1.0]
        reasons: list[str] = []
        if not active_patterns:
            relevance_score = 0.60 + (0.15 if item.is_official_vendor else 0.0)
            reasons.append("open_relevance_profile")
        else:
            title_matched = any(regex.search(title) for _, regex in active_patterns)
            distinct_hits: set[str] = set()
            for _, regex in active_patterns:
                for match in regex.finditer(combined):
                    distinct_hits.add(match.group(0).lower())

            relevance_score = 0.45
            if title_matched:
                relevance_score += 0.25
                reasons.append("title_relevance_match")
            else:
                reasons.append("excerpt_relevance_match")

            extra_hits = max(0, len(distinct_hits) - 1)
            relevance_score += min(0.15, 0.05 * extra_hits)
            if item.is_official_vendor:
                relevance_score += 0.15
                reasons.append("official_vendor")

        relevance_score = round(min(1.0, max(0.0, relevance_score)), 4)

        # 4. Domain-agnostic soft anti-fluff heuristics
        fluff_score = 0.0
        if _CLICKBAIT_PUNCT_RE.search(title) or _ALL_CAPS_SHOUT_RE.search(title):
            fluff_score += 0.35
            reasons.append("clickbait_formatting")

        if not item.content_excerpt.strip() and _VAGUE_TEASER_RE.search(title):
            fluff_score += 0.35
            reasons.append("empty_vague_teaser")

        fluff_score = round(min(1.0, fluff_score), 4)
        if fluff_score >= SOFT_FLUFF_DROP_THRESHOLD:
            reasons.append("soft_fluff_threshold")
            return SieveResult(
                item_id=item.id,
                passed=False,
                relevance_score=relevance_score,
                fluff_score=fluff_score,
                reasons=reasons,
            )

        return SieveResult(
            item_id=item.id,
            passed=True,
            relevance_score=relevance_score,
            fluff_score=fluff_score,
            reasons=reasons,
        )

    def evaluate_batch(self, items: Sequence[RawNewsItem]) -> list[SieveResult]:
        """Evaluate a sequence of raw items in deterministic order."""
        return [self.evaluate(item) for item in items]
