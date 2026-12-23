"""Bootstrap verification tests ensuring package metadata and CLI entrypoints load cleanly."""

from pathlib import Path

import yaml
from click.testing import CliRunner

from pulse import __version__
from pulse.presentation.cli import main


def test_package_version_defined() -> None:
    assert __version__ == "0.1.0"


def test_cli_version_command() -> None:
    runner = CliRunner()
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_reference_ai_sdlc_profile_yaml_is_valid() -> None:
    profile_path = Path("profiles/ai-sdlc.yaml")
    assert profile_path.exists()
    data = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    assert data["id"] == "ai-sdlc"
    assert len(data["sources"]) >= 5
    assert len(data["categories"]) >= 4
