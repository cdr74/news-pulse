"""Runtime configuration backed by environment variables and .env files."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from pulse.core.models import LLMProviderName


class PulseSettings(BaseSettings):
    """Typed application settings with SecretStr protection for credentials."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    pulse_db_path: Path = Path("data/pulse.db")
    pulse_profiles_dir: Path = Path("profiles")
    pulse_reports_dir: Path = Path("reports")
    pulse_export_path: Path = Path("web/public/pulse.json")

    pulse_default_profile: str = Field(default="ai-sdlc", min_length=1)
    pulse_llm_provider: LLMProviderName = "agy"
    pulse_llm_max_concurrency: int = Field(default=4, ge=1, le=32)

    agy_binary_path: str = Field(default="agy", min_length=1)
    agy_model_name: str | None = None

    gemini_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    openai_model_name: str | None = None
    github_token: SecretStr | None = None
