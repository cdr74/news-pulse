"""Unit tests for PulseSettings configuration and Topic Profile YAML loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from pulse.core.config import PulseSettings
from pulse.core.profiles import (
    ProfileLoadError,
    discover_profiles,
    load_profile,
    load_profile_file,
)


def test_reference_ai_sdlc_profile_loads_and_discovers_cleanly() -> None:
    profiles_dir = Path("profiles")
    profile = load_profile("ai-sdlc", profiles_dir)
    assert profile.id == "ai-sdlc"
    assert profile.top_n == 10
    assert profile.lookback_days == 7
    assert len(profile.enabled_sources()) >= 5
    assert len(profile.categories) >= 4
    assert len(profile.rubric_hash()) == 16

    discovered = discover_profiles(profiles_dir)
    assert any(item.id == "ai-sdlc" for item in discovered)


def test_profile_loader_rejects_malformed_and_mismatched_files(tmp_path: Path) -> None:
    # Missing profile
    with pytest.raises(ProfileLoadError, match="not found"):
        load_profile("nonexistent", tmp_path)

    # Malformed YAML
    broken_yaml = tmp_path / "broken.yaml"
    broken_yaml.write_text("version: [unclosed", encoding="utf-8")
    with pytest.raises(ProfileLoadError, match="Malformed YAML"):
        load_profile_file(broken_yaml)

    # Non-mapping root
    scalar_yaml = tmp_path / "scalar.yaml"
    scalar_yaml.write_text("- just\n- a\n- list\n", encoding="utf-8")
    with pytest.raises(ProfileLoadError, match="must be a mapping"):
        load_profile_file(scalar_yaml)

    # Unknown top-level key rejected by extra="forbid"
    extra_key_yaml = tmp_path / "extra-key.yaml"
    extra_key_yaml.write_text(
        """
version: "1.0"
id: "extra-key"
name: "Extra"
description: "Desc"
unexpected_typo_key: true
categories: ["General"]
sources:
  - id: "src-1"
    name: "Src"
    channel: "rss"
    url: "https://example.com/rss"
editorial_rubric:
  audience: "Devs"
  prioritize: ["Launches"]
""",
        encoding="utf-8",
    )
    with pytest.raises(ProfileLoadError, match="unexpected_typo_key"):
        load_profile_file(extra_key_yaml)

    # Filename stem mismatch
    mismatch_yaml = tmp_path / "wrong-name.yaml"
    mismatch_yaml.write_text(
        """
version: "1.0"
id: "actual-id"
name: "Actual"
description: "Desc"
categories: ["General"]
sources:
  - id: "src-1"
    name: "Src"
    channel: "rss"
    url: "https://example.com/rss"
editorial_rubric:
  audience: "Devs"
  prioritize: ["Launches"]
""",
        encoding="utf-8",
    )
    with pytest.raises(ProfileLoadError, match="does not match filename stem"):
        load_profile_file(mismatch_yaml, enforce_filename_match=True)

    # Allowed when filename match enforcement is explicitly disabled
    loaded = load_profile_file(mismatch_yaml, enforce_filename_match=False)
    assert loaded.id == "actual-id"


def test_profile_loader_rejects_ambiguous_yaml_and_yml_and_missing_dir(tmp_path: Path) -> None:
    valid_content = """
version: "1.0"
id: "dup"
name: "Dup"
description: "Desc"
categories: ["General"]
sources:
  - id: "src-1"
    name: "Src"
    channel: "rss"
    url: "https://example.com/rss"
editorial_rubric:
  audience: "Devs"
  prioritize: ["Launches"]
"""
    (tmp_path / "dup.yaml").write_text(valid_content, encoding="utf-8")
    (tmp_path / "dup.yml").write_text(valid_content, encoding="utf-8")

    with pytest.raises(ProfileLoadError, match="Ambiguous"):
        load_profile("dup", tmp_path)

    with pytest.raises(ProfileLoadError, match="Duplicate profile id"):
        discover_profiles(tmp_path)

    with pytest.raises(ProfileLoadError, match="does not exist"):
        discover_profiles(tmp_path / "missing-dir")


def test_pulse_settings_env_overrides_and_secret_masking(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PULSE_DB_PATH", "/tmp/custom-pulse.db")
    monkeypatch.setenv("PULSE_LLM_PROVIDER", "mock")
    monkeypatch.setenv("PULSE_LLM_MAX_CONCURRENCY", "8")
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-gemini-key")
    monkeypatch.setenv("OPENAI_API_KEY", "super-secret-openai-key")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_super_secret_token")

    settings = PulseSettings()
    assert settings.pulse_db_path == Path("/tmp/custom-pulse.db")
    assert settings.pulse_llm_provider == "mock"
    assert settings.pulse_llm_max_concurrency == 8

    serialized = f"{settings!r} {settings!s}"
    assert "super-secret-gemini-key" not in serialized
    assert "super-secret-openai-key" not in serialized
    assert "ghp_super_secret_token" not in serialized
    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "super-secret-gemini-key"
