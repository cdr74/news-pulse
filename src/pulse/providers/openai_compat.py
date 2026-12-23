"""Optional OpenAI-compatible & Ollama REST provider built on ``httpx``."""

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

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434/v1"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_OLLAMA_MODEL = "llama3.2"


class OpenAICompatProvider:
    """Optional LLM provider supporting OpenAI-compatible APIs and local Ollama endpoints."""

    def __init__(
        self,
        *,
        provider_name: LLMProviderName = "openai_compat",
        base_url: str | None = None,
        api_key: str | None = None,
        model_name: str | None = None,
        timeout_seconds: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._provider_name: LLMProviderName = provider_name
        default_base = (
            DEFAULT_OLLAMA_BASE_URL if provider_name == "ollama" else DEFAULT_OPENAI_BASE_URL
        )
        default_model = DEFAULT_OLLAMA_MODEL if provider_name == "ollama" else DEFAULT_OPENAI_MODEL
        self._base_url = (base_url or default_base).rstrip("/")
        self._api_key = (api_key or "").strip()
        self._model_name = (model_name or default_model).strip()
        self._timeout_seconds = max(5.0, timeout_seconds)
        self._client = client

        if provider_name == "openai_compat" and not self._api_key:
            raise LLMProviderError(
                "OPENAI_API_KEY is required when PULSE_LLM_PROVIDER=openai_compat"
            )

    @property
    def provider_name(self) -> LLMProviderName:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    async def _complete[TModel: BaseModel](self, prompt: str, schema_cls: type[TModel]) -> TModel:
        url = f"{self._base_url}/chat/completions"
        payload: dict[str, object] = {
            "model": self._model_name,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": "You return strictly valid JSON matching the requested schema.",
                },
                {"role": "user", "content": prompt},
            ],
        }
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        try:
            if self._client is not None:
                response = await self._client.post(url, json=payload, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
                    response = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"{self._provider_name} transport error: {exc}") from exc

        if response.status_code >= 400:
            raise LLMProviderError(
                f"{self._provider_name} API returned HTTP {response.status_code}: "
                f"{response.text[:300]}"
            )

        try:
            data = response.json()
            text = str(data["choices"][0]["message"]["content"])
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMProviderError(
                f"Unexpected {self._provider_name} response structure: {exc}"
            ) from exc

        return parse_structured_json(text, schema_cls)

    async def evaluate_story(
        self,
        cluster: StoryCluster,
        profile: TopicProfile,
        prior_memory: Sequence[PriorBriefingItem] = (),
    ) -> EditorialLLMOutput:
        prompt = build_editorial_prompt(cluster, profile, prior_memory)
        output = await self._complete(prompt, EditorialLLMOutput)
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
        return await self._complete(prompt, EditorCurationOutput)
