"""Stage 2 (Layer 1) deterministic 7-day event deduplicator and canonical link elector."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence

from pulse.core.models import RawNewsItem, RelatedLink, StoryCluster
from pulse.core.urls import canonicalize_url

_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")
_HN_ITEM_RE = re.compile(r"https://news\.ycombinator\.com/item\?id=\d+")
_WORD_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_ENTITY_RAW_RE = re.compile(r"\b(?:[A-Z]{2,}|[A-Z][a-zA-Z0-9._-]{2,}|v?\d+(?:\.\d+)+)\b")

_STOP_WORDS: frozenset[str] = frozenset(
    {
        "the",
        "a",
        "an",
        "to",
        "of",
        "in",
        "for",
        "on",
        "with",
        "and",
        "or",
        "by",
        "at",
        "from",
        "is",
        "are",
        "how",
        "why",
        "what",
        "new",
        "your",
        "our",
        "their",
        "this",
        "that",
        "into",
        "about",
        "more",
        "using",
        "now",
        "all",
        "not",
        "can",
        "will",
        "has",
        "have",
        "been",
        "was",
        "were",
        "it",
        "its",
        "as",
        "be",
        "we",
        "you",
        "introducing",
        "announcing",
        "launch",
        "launches",
        "release",
        "releases",
        "update",
    }
)

_ENTITY_STOP_WORDS: frozenset[str] = frozenset(
    {
        "the",
        "how",
        "why",
        "what",
        "new",
        "introducing",
        "announcing",
        "update",
        "article",
        "show",
        "ask",
        "tell",
        "blog",
        "news",
        "with",
        "from",
        "for",
        "and",
        "your",
        "our",
        "this",
        "that",
        "building",
        "using",
        "best",
        "guide",
        "review",
        "hands",
    }
)


def extract_outbound_urls(text: str) -> set[str]:
    """Extract and canonicalize any HTTP(S) URLs referenced inside an excerpt."""
    urls: set[str] = set()
    for match in _URL_RE.findall(text):
        cleaned = match.rstrip(".,;:!?)")
        try:
            urls.add(canonicalize_url(cleaned))
        except ValueError:
            continue
    return urls


def _tokenize_weighted(title: str, excerpt: str) -> dict[str, float]:
    title_tokens = [
        tok for tok in _WORD_RE.findall(title.lower()) if len(tok) >= 2 and tok not in _STOP_WORDS
    ]
    excerpt_tokens = [
        tok
        for tok in _WORD_RE.findall(excerpt[:400].lower())
        if len(tok) >= 2 and tok not in _STOP_WORDS
    ]

    weights: dict[str, float] = {}
    for tok in title_tokens:
        weights[tok] = weights.get(tok, 0.0) + 2.5
    for idx in range(len(title_tokens) - 1):
        bigram = f"{title_tokens[idx]}_{title_tokens[idx + 1]}"
        weights[bigram] = weights.get(bigram, 0.0) + 2.5

    for tok in excerpt_tokens:
        weights[tok] = weights.get(tok, 0.0) + 1.0
    for idx in range(len(excerpt_tokens) - 1):
        bigram = f"{excerpt_tokens[idx]}_{excerpt_tokens[idx + 1]}"
        weights[bigram] = weights.get(bigram, 0.0) + 1.0

    return weights


def _extract_title_entities(title: str) -> set[str]:
    entities: set[str] = set()
    for match in _ENTITY_RAW_RE.findall(title):
        lowered = match.lower().strip("._-")
        if len(lowered) >= 2 and lowered not in _ENTITY_STOP_WORDS:
            entities.add(lowered)
    return entities


def _cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    dot = sum(val * vec_b[term] for term, val in vec_a.items() if term in vec_b)
    if dot <= 0.0:
        return 0.0
    norm_a = math.sqrt(sum(val * val for val in vec_a.values()))
    norm_b = math.sqrt(sum(val * val for val in vec_b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _jaccard_similarity(set_a: set[str], set_b: set[str]) -> float:
    if not set_a or not set_b:
        return 0.0
    intersection = len(set_a & set_b)
    if intersection == 0:
        return 0.0
    return intersection / len(set_a | set_b)


class _UnionFind:
    def __init__(self, size: int) -> None:
        self._parent = list(range(size))

    def find(self, index: int) -> int:
        while self._parent[index] != index:
            self._parent[index] = self._parent[self._parent[index]]
            index = self._parent[index]
        return index

    def union(self, left: int, right: int) -> None:
        root_l = self.find(left)
        root_r = self.find(right)
        if root_l != root_r:
            if root_l < root_r:
                self._parent[root_r] = root_l
            else:
                self._parent[root_l] = root_r


class EventDeduplicator:
    """Layer 1 deterministic 7-day event deduplicator with cross-week URL suppression."""

    def __init__(
        self,
        *,
        combined_threshold: float = 0.42,
        tfidf_threshold: float = 0.50,
        max_day_gap: int = 7,
    ) -> None:
        self._combined_threshold = combined_threshold
        self._tfidf_threshold = tfidf_threshold
        self._max_day_gap = max(1, max_day_gap)

    def deduplicate(
        self,
        items: Sequence[RawNewsItem],
        *,
        profile_id: str,
        iso_week: str,
        prior_published_urls: Iterable[str] = (),
    ) -> list[StoryCluster]:
        """Collapse overlapping coverage into canonical ``StoryCluster`` entities."""
        normalized_prior: set[str] = set()
        for url in prior_published_urls:
            try:
                normalized_prior.add(canonicalize_url(url))
            except ValueError:
                continue

        # 1. Cross-week URL hard suppression (exact URL or non-official link-post citing prior URL)
        eligible: list[RawNewsItem] = []
        outbound_by_id: dict[str, set[str]] = {}
        for item in items:
            if item.canonical_url in normalized_prior:
                continue
            outbound = extract_outbound_urls(item.content_excerpt)
            if not item.is_official_vendor and (outbound & normalized_prior):
                continue
            outbound_by_id[item.id] = outbound
            eligible.append(item)

        if not eligible:
            return []

        # Sort deterministically before clustering
        ordered = sorted(eligible, key=lambda item: (item.published_at, item.id))
        count = len(ordered)

        # 2. Compute corpus TF-IDF vectors and title entity sets
        raw_vectors = [_tokenize_weighted(item.title, item.content_excerpt) for item in ordered]
        doc_freq: Counter[str] = Counter()
        for vec in raw_vectors:
            doc_freq.update(vec.keys())

        tfidf_vectors: list[dict[str, float]] = []
        for vec in raw_vectors:
            weighted: dict[str, float] = {}
            for term, tf in vec.items():
                idf = math.log((count + 1) / (doc_freq[term] + 1)) + 1.0
                weighted[term] = tf * idf
            tfidf_vectors.append(weighted)

        entity_sets = [_extract_title_entities(item.title) for item in ordered]

        # 3. Pairwise Union-Find clustering
        uf = _UnionFind(count)
        max_gap_seconds = self._max_day_gap * 86400
        for i in range(count):
            item_i = ordered[i]
            out_i = outbound_by_id[item_i.id]
            for j in range(i + 1, count):
                item_j = ordered[j]
                if (
                    abs((item_i.published_at - item_j.published_at).total_seconds())
                    > max_gap_seconds
                ):
                    continue

                out_j = outbound_by_id[item_j.id]
                # Signal 1: Exact canonical URL or direct outbound citation
                if (
                    item_i.canonical_url == item_j.canonical_url
                    or item_j.canonical_url in out_i
                    or item_i.canonical_url in out_j
                ):
                    uf.union(i, j)
                    continue

                # Signal 2: Hybrid TF-IDF cosine + title entity Jaccard
                tfidf_sim = _cosine_similarity(tfidf_vectors[i], tfidf_vectors[j])
                if tfidf_sim >= self._tfidf_threshold:
                    uf.union(i, j)
                    continue

                if entity_sets[i] and entity_sets[j]:
                    entity_sim = _jaccard_similarity(entity_sets[i], entity_sets[j])
                    combined = 0.65 * tfidf_sim + 0.35 * entity_sim
                    if combined >= self._combined_threshold:
                        uf.union(i, j)

        # 4. Group components and elect canonical link per cluster
        groups: dict[int, list[RawNewsItem]] = {}
        for idx, item in enumerate(ordered):
            root = uf.find(idx)
            groups.setdefault(root, []).append(item)

        clusters: list[StoryCluster] = []
        for members in groups.values():
            cluster = self._build_cluster(members, profile_id=profile_id, iso_week=iso_week)
            if cluster.canonical_url in normalized_prior:
                continue
            clusters.append(cluster)

        clusters.sort(
            key=lambda c: (c.outlet_count, c.community_points, c.published_at, c.id),
            reverse=True,
        )
        return clusters

    @staticmethod
    def _election_key(item: RawNewsItem) -> tuple[bool, bool, float, int, float, str]:
        return (
            item.is_official_vendor,
            item.source_channel != "community",
            item.authority_weight,
            len(item.content_excerpt),
            -item.published_at.timestamp(),
            item.id,
        )

    def _build_cluster(
        self,
        members: list[RawNewsItem],
        *,
        profile_id: str,
        iso_week: str,
    ) -> StoryCluster:
        ranked_members = sorted(members, key=self._election_key, reverse=True)
        canonical = ranked_members[0]

        related_links: list[RelatedLink] = []
        seen_urls: set[str] = {canonical.canonical_url}

        for member in ranked_members[1:]:
            if member.canonical_url not in seen_urls:
                seen_urls.add(member.canonical_url)
                related_links.append(
                    RelatedLink(
                        title=member.title,
                        url=member.canonical_url,
                        source_name=member.source_name,
                    )
                )

        # Preserve HackerNews thread permalinks embedded in excerpts
        for member in ranked_members:
            for hn_url in _HN_ITEM_RE.findall(member.content_excerpt):
                canonical_hn = canonicalize_url(hn_url)
                if canonical_hn not in seen_urls:
                    seen_urls.add(canonical_hn)
                    related_links.append(
                        RelatedLink(
                            title=f"HN Discussion: {member.title}",
                            url=canonical_hn,
                            source_name="HackerNews",
                        )
                    )

        # Build concise merged excerpt capped at 2,500 chars
        excerpt_parts: list[str] = []
        if canonical.content_excerpt:
            excerpt_parts.append(canonical.content_excerpt)
        for member in ranked_members[1:]:
            if member.content_excerpt and member.content_excerpt not in excerpt_parts:
                excerpt_parts.append(f"[{member.source_name}] {member.content_excerpt[:400]}")
            if sum(len(part) for part in excerpt_parts) >= 2400:
                break
        combined_excerpt = "\n".join(excerpt_parts)[:2500]

        unique_sources = {member.source_id for member in ranked_members}
        member_ids: list[str] = []
        seen_member_ids: set[str] = set()
        for member in ranked_members:
            if member.id not in seen_member_ids:
                seen_member_ids.add(member.id)
                member_ids.append(member.id)

        return StoryCluster(
            profile_id=profile_id,
            iso_week=iso_week,
            canonical_url=canonical.canonical_url,
            canonical_title=canonical.title,
            primary_source_id=canonical.source_id,
            primary_source_name=canonical.source_name,
            is_official_vendor=canonical.is_official_vendor,
            published_at=canonical.published_at,
            member_item_ids=member_ids,
            related_links=related_links,
            outlet_count=len(unique_sources),
            community_points=max(member.engagement.points for member in ranked_members),
            community_comments=max(member.engagement.comments for member in ranked_members),
            combined_excerpt=combined_excerpt,
        )
