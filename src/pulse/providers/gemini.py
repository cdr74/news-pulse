"""Optional Gemini REST API provider built on ``httpx`` (zero extra SDK deps)."""

from __future__ import annotations

from collections.abc import Sequence

import httpx
from pydantic import BaseModel

from pulse.core.models import LLMProviderName, PriorBriefingItem, StoryCluster, TopicProfile
from pulse.providers.base import (
    EditorCurationOutput,
    EditorialLLMOutput,
    LLMProviderError,
    ShortlistCandidate,
    build_curation_prompt,
    build_editorial_prompt,
    normalize_category,
    parse_structured_json,
)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


class GeminiProvider:
    """Optional API LLM provider targeting the Gemini REST ``generateContent`` endpoint."""

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = DEFAULT_GEMINI_MODEL,
        timeout_seconds: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key.strip():
            raise LLMProviderError("GEMINI_API_KEY is required when PULSE_LLM_PROVIDER=gemini")
        self._api_key = api_key.strip()
        self._model_name = model_name.strip() or DEFAULT_GEMINI_MODEL
        self._timeout_seconds = max(5.0, timeout_seconds)
        self._client = client

    @property
    def provider_name(self) -> LLMProviderName:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model_name

    async def _generate[TModel: BaseModel](self, prompt: str, schema_cls: type[TModel]) -> TModel:
        url = f"{GEMINI_API_BASE}/models/{self._model_name}:generateContent"
        payload: dict[str, object] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": self._schema_for(schema_cls),
                "temperature": 0.2,
            },
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }

        try:
            if self._client is not None:
                response = await self._client.post(url, json=payload, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
                    response = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Gemini API transport error: {exc}") from exc

        if response.status_code >= 400:
            raise LLMProviderError(
                f"Gemini API returned HTTP {response.status_code}: {response.text[:300]}"
            )

        try:
            data = response.json()
            text = str(data["candidates"][0]["content"]["parts"][0]["text"])
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMProviderError(f"Unexpected Gemini API response structure: {exc}") from exc

        return parse_structured_json(text, schema_cls)

    @staticmethod
    def _schema_for(schema_cls: type[BaseModel]) -> dict[str, object]:
        return dict(schema_cls.model_json_schema())

    async def evaluate_story(
        self,
        cluster: StoryCluster,
        profile: TopicProfile,
        prior_memory: Sequence[PriorBriefingItem] = (),
    ) -> EditorialLLMOutput:
        prompt = build_editorial_prompt(cluster, profile, prior_memory)
        output = await self._generate(prompt, EditorialLLMOutput)
        normalized_cat = normalize_category(output.category, profile.categories)
        if normalized_cat != output.category:
            return output.model_copy(update={"category": normalized_cat})
        return output

    async def curate_shortlist(
        self,
        candidates: Sequence[ShortlistCandidate],
        profile: TopicProfile,
        prior_memory: Sequence[PriorBriefingItem] = (),
    ) -> EditorCurationOutput:
        if len(candidates) <= 1 and not prior_memory:
            return EditorCurationOutput()
        prompt = build_curation_prompt(candidates, profile, prior_memory)
        return await self._generate(prompt, EditorCurationOutput)
