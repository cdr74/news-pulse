"""Hermetic tests for safe Git-backed briefing auto-publisher."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from pulse.presentation import PublishError, publish_briefing_artifacts


def _git(args: list[str], cwd: Path) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_temp_repo_with_remote(tmp_path: Path) -> tuple[Path, Path]:
    bare_remote = tmp_path / "remote.git"
    work_dir = tmp_path / "work"
    _git(["init", "--bare", str(bare_remote)], cwd=tmp_path)
    _git(["init", "-b", "main", str(work_dir)], cwd=tmp_path)
    _git(["config", "user.name", "Test Operator"], cwd=work_dir)
    _git(["config", "user.email", "test@example.com"], cwd=work_dir)
    _git(["remote", "add", "origin", str(bare_remote)], cwd=work_dir)

    (work_dir / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    export_file = work_dir / "web" / "public" / "pulse.json"
    export_file.parent.mkdir(parents=True, exist_ok=True)
    export_file.write_text('{"profiles": []}\n', encoding="utf-8")

    reports_dir = work_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "ai-sdlc-2026-W50.md").write_text("# Old W50\n", encoding="utf-8")

    _git(["add", "."], cwd=work_dir)
    _git(["commit", "-m", "chore: initial"], cwd=work_dir)
    _git(["push", "-u", "origin", "main"], cwd=work_dir)
    return work_dir, bare_remote


def test_publisher_commits_and_pushes_only_briefing_artifacts_including_sweeps(
    tmp_path: Path,
) -> None:
    work_dir, bare_remote = _init_temp_repo_with_remote(tmp_path)
    export_path = work_dir / "web" / "public" / "pulse.json"
    reports_dir = work_dir / "reports"

    # Simulate init sweep of W50 + new W52 digest + updated pulse.json
    (reports_dir / "ai-sdlc-2026-W50.md").unlink()
    (reports_dir / "ai-sdlc-2026-W52.md").write_text("# W52 Briefing\n", encoding="utf-8")
    export_path.write_text('{"profiles": [{"id": "ai-sdlc"}]}\n', encoding="utf-8")

    result = publish_briefing_artifacts(
        repo_root=work_dir,
        profile_id="ai-sdlc",
        mode="init",
        iso_weeks=["2026-W52"],
        export_path=export_path,
        reports_dir=reports_dir,
    )

    assert result.published is True
    assert result.commit_sha is not None
    assert result.branch == "main"
    assert "initialize ai-sdlc (2026-W52)" in result.message
    assert _git(["status", "--porcelain"], cwd=work_dir) == ""

    # Remote received the pushed commit
    remote_log = _git(["log", "-n", "1", "--pretty=%s", "main"], cwd=bare_remote)
    assert remote_log == "chore(briefing): initialize ai-sdlc (2026-W52)"

    # Re-running with zero changes skips gracefully
    noop = publish_briefing_artifacts(
        repo_root=work_dir,
        profile_id="ai-sdlc",
        mode="sync",
        iso_weeks=["2026-W52"],
        export_path=export_path,
        reports_dir=reports_dir,
    )
    assert noop.published is False


def test_publisher_aborts_safely_when_unrelated_files_are_dirty(tmp_path: Path) -> None:
    work_dir, bare_remote = _init_temp_repo_with_remote(tmp_path)
    export_path = work_dir / "web" / "public" / "pulse.json"
    reports_dir = work_dir / "reports"

    before_sha = _git(["rev-parse", "HEAD"], cwd=work_dir)

    export_path.write_text('{"profiles": [{"id": "ai-sdlc"}]}\n', encoding="utf-8")
    (work_dir / "README.md").write_text("# Dirty unrelated edit\n", encoding="utf-8")

    with pytest.raises(PublishError, match="README.md"):
        publish_briefing_artifacts(
            repo_root=work_dir,
            profile_id="ai-sdlc",
            mode="sync",
            iso_weeks=["2026-W52"],
            export_path=export_path,
            reports_dir=reports_dir,
        )

    # Zero commits created or pushed
    assert _git(["rev-parse", "HEAD"], cwd=work_dir) == before_sha
    assert _git(["rev-parse", "main"], cwd=bare_remote) == before_sha


def test_publisher_supports_multi_profile_single_atomic_commit(tmp_path: Path) -> None:
    work_dir, bare_remote = _init_temp_repo_with_remote(tmp_path)
    export_path = work_dir / "web" / "public" / "pulse.json"
    reports_dir = work_dir / "reports"

    (reports_dir / "ai-sdlc-2026-W52.md").write_text("# AI SDLC W52\n", encoding="utf-8")
    (reports_dir / "appsec-pulse-2026-W52.md").write_text("# AppSec W52\n", encoding="utf-8")
    export_path.write_text('{"profiles": ["ai-sdlc", "appsec-pulse"]}\n', encoding="utf-8")

    result = publish_briefing_artifacts(
        repo_root=work_dir,
        profile_ids=["ai-sdlc", "appsec-pulse"],
        mode="sync",
        iso_weeks=["2026-W52", "2026-W52"],
        export_path=export_path,
        reports_dir=reports_dir,
    )
    assert result.published is True
    assert result.message == "chore(briefing): publish ai-sdlc, appsec-pulse (2026-W52)"
    assert _git(["status", "--porcelain"], cwd=work_dir) == ""
    assert _git(["log", "-n", "1", "--pretty=%s", "main"], cwd=bare_remote) == result.message
