"""Fail-fast YAML Topic Profile loader and validator."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from pulse.core.models import TopicProfile


class ProfileLoadError(Exception):
    """Raised when a Topic Profile YAML file cannot be located, parsed, or validated."""

    def __init__(self, message: str, *, path: Path | None = None) -> None:
        self.path = path
        prefix = f"[{path}] " if path is not None else ""
        super().__init__(f"{prefix}{message}")


def load_profile_file(path: Path, *, enforce_filename_match: bool = True) -> TopicProfile:
    """Load and validate a single Topic Profile YAML file."""
    if not path.is_file():
        raise ProfileLoadError("Profile file does not exist", path=path)

    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProfileLoadError(f"Failed to read profile file: {exc}", path=path) from exc

    try:
        raw_data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ProfileLoadError(f"Malformed YAML syntax: {exc}", path=path) from exc

    if not isinstance(raw_data, dict):
        raise ProfileLoadError(
            f"Profile YAML root must be a mapping, got {type(raw_data).__name__}",
            path=path,
        )

    try:
        profile = TopicProfile.model_validate(raw_data)
    except ValidationError as exc:
        formatted_errors = "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise ProfileLoadError(
            f"Profile schema validation failed: {formatted_errors}", path=path
        ) from exc

    if enforce_filename_match and profile.id != path.stem:
        raise ProfileLoadError(
            f"Profile id {profile.id!r} does not match filename stem {path.stem!r}",
            path=path,
        )

    return profile


def load_profile(profile_id: str, profiles_dir: Path) -> TopicProfile:
    """Resolve and load ``<profiles_dir>/<profile_id>.yaml`` (or ``.yml``)."""
    candidates = [profiles_dir / f"{profile_id}.yaml", profiles_dir / f"{profile_id}.yml"]
    existing = [candidate for candidate in candidates if candidate.is_file()]
    if not existing:
        raise ProfileLoadError(
            f"Topic profile {profile_id!r} not found in {profiles_dir}",
            path=candidates[0],
        )
    if len(existing) > 1:
        raise ProfileLoadError(
            f"Ambiguous profile files found for {profile_id!r}: "
            f"{', '.join(p.name for p in existing)}",
            path=profiles_dir,
        )
    return load_profile_file(existing[0], enforce_filename_match=True)


def discover_profiles(profiles_dir: Path) -> list[TopicProfile]:
    """Discover and validate all YAML Topic Profiles inside ``profiles_dir``."""
    if not profiles_dir.is_dir():
        raise ProfileLoadError(
            f"Profiles directory does not exist: {profiles_dir}", path=profiles_dir
        )

    yaml_files = sorted(
        p for p in profiles_dir.iterdir() if p.is_file() and p.suffix.lower() in {".yaml", ".yml"}
    )

    profiles: list[TopicProfile] = []
    seen_ids: set[str] = set()
    for file_path in yaml_files:
        profile = load_profile_file(file_path, enforce_filename_match=True)
        if profile.id in seen_ids:
            raise ProfileLoadError(
                f"Duplicate profile id {profile.id!r} discovered in {profiles_dir}",
                path=file_path,
            )
        seen_ids.add(profile.id)
        profiles.append(profile)

    return profiles
