"""Pluggable LLM providers for Stage 3 editorial evaluation and shortlist curation."""

from pulse.providers.agy_cli import AgyCliProvider
from pulse.providers.base import (
    EditorCurationOutput,
    EditorialLLMOutput,
    LLMProvider,
    LLMProviderError,
    ShortlistCandidate,
    StoryDropDirective,
    StoryMergeDirective,
    build_curation_prompt,
    build_editorial_prompt,
    normalize_category,
    parse_structured_json,
)
from pulse.providers.factory import create_provider
from pulse.providers.gemini import GeminiProvider
from pulse.providers.mock import MockProvider
from pulse.providers.openai_compat import OpenAICompatProvider

__all__ = [
    "AgyCliProvider",
    "EditorCurationOutput",
    "EditorialLLMOutput",
    "GeminiProvider",
    "LLMProvider",
    "LLMProviderError",
    "MockProvider",
    "OpenAICompatProvider",
    "ShortlistCandidate",
    "StoryDropDirective",
    "StoryMergeDirective",
    "build_curation_prompt",
    "build_editorial_prompt",
    "create_provider",
    "normalize_category",
    "parse_structured_json",
]
