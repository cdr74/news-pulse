"""Provider factory resolving ``PulseSettings.pulse_llm_provider``."""

from __future__ import annotations

from pulse.core.config import PulseSettings
from pulse.core.models import LLMProviderName
from pulse.providers.agy_cli import AgyCliProvider
from pulse.providers.base import LLMProvider, LLMProviderError
from pulse.providers.gemini import GeminiProvider
from pulse.providers.mock import MockProvider
from pulse.providers.openai_compat import OpenAICompatProvider


def create_provider(
    settings: PulseSettings,
    *,
    provider_override: LLMProviderName | None = None,
) -> LLMProvider:
    """Instantiate the configured ``LLMProvider`` adapter cleanly."""
    selected = provider_override or settings.pulse_llm_provider

    if selected == "agy":
        return AgyCliProvider(
            binary_path=settings.agy_binary_path,
            model_name=settings.agy_model_name,
        )
    if selected == "mock":
        return MockProvider()
    if selected == "gemini":
        api_key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
        return GeminiProvider(api_key=api_key)
    if selected == "openai_compat":
        api_key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else ""
        return OpenAICompatProvider(
            provider_name="openai_compat",
            base_url=settings.openai_base_url,
            api_key=api_key,
            model_name=settings.openai_model_name,
        )
    if selected == "ollama":
        ollama_api_key = (
            settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
        )
        return OpenAICompatProvider(
            provider_name="ollama",
            base_url=settings.openai_base_url,
            api_key=ollama_api_key,
            model_name=settings.openai_model_name,
        )

    raise LLMProviderError(f"Unsupported LLM provider: {selected!r}")
