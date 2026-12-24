"""Safe Git-backed publisher committing and pushing only briefing artifacts."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pulse.core.models import SyncMode


class PublishError(Exception):
    """Raised when auto-publishing briefing artifacts fails or hits a dirty-tree safety block."""


@dataclass(frozen=True, slots=True)
class PublishResult:
    """Structured outcome of publishing briefing artifacts to Git / GitHub Pages."""

    published: bool
    message: str
    commit_sha: str | None = None
    branch: str | None = None
    staged_paths: list[str] = field(default_factory=list)


def _run_git(args: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def _parse_porcelain_paths(output: str) -> list[str]:
    paths: list[str] = []
    for raw_line in output.splitlines():
        if len(raw_line) < 4:
            continue
        entry = raw_line[3:].strip()
        if " -> " in entry:
            old_path, new_path = entry.split(" -> ", 1)
            paths.append(old_path.strip().strip('"'))
            paths.append(new_path.strip().strip('"'))
        else:
            paths.append(entry.strip('"'))
    return paths


def publish_briefing_artifacts(
    *,
    repo_root: Path,
    profile_id: str | None = None,
    profile_ids: Sequence[str] = (),
    mode: SyncMode,
    iso_weeks: Sequence[str],
    export_path: Path,
    reports_dir: Path,
    remote: str = "origin",
) -> PublishResult:
    """Safely commit and push ONLY ``pulse.json`` and ``reports/<profile>-*.md``.

    Accepts a single ``profile_id`` or multiple ``profile_ids`` for one atomic commit.
    Aborts without mutating git history if any unrelated files are modified or staged.
    """
    resolved_profiles: list[str] = []
    for pid in ([profile_id] if profile_id else []) + list(profile_ids):
        if pid and pid not in resolved_profiles:
            resolved_profiles.append(pid)
    if not resolved_profiles:
        raise PublishError("At least one profile_id is required to publish briefing artifacts.")

    top_res = _run_git(["rev-parse", "--show-toplevel"], cwd=repo_root)
    if top_res.returncode != 0:
        raise PublishError(
            "Auto-publish requires a git repository (pass --no-publish to skip publishing)."
        )
    git_root = Path(top_res.stdout.strip()).resolve()

    branch_res = _run_git(["symbolic-ref", "--short", "HEAD"], cwd=git_root)
    if branch_res.returncode != 0 or not branch_res.stdout.strip():
        raise PublishError(
            "Auto-publish aborted: HEAD is detached. Checkout a branch (e.g. main) or use --no-publish."
        )
    branch = branch_res.stdout.strip()

    try:
        allowed_export = export_path.resolve().relative_to(git_root).as_posix()
        reports_rel = reports_dir.resolve().relative_to(git_root).as_posix().rstrip("/")
    except ValueError as exc:
        raise PublishError(
            f"Export or reports path is outside the git repository ({git_root}): {exc}"
        ) from exc

    allowed_report_prefixes = tuple(
        f"{reports_rel}/{pid}-" if reports_rel else f"{pid}-" for pid in resolved_profiles
    )

    status_res = _run_git(["status", "--porcelain=v1", "-uall"], cwd=git_root)
    if status_res.returncode != 0:
        raise PublishError(f"Failed to inspect git status: {status_res.stderr.strip()}")

    dirty_paths = _parse_porcelain_paths(status_res.stdout)
    if not dirty_paths:
        return PublishResult(
            published=False,
            branch=branch,
            message="No briefing changes to publish.",
        )

    def _is_allowed(rel_path: str) -> bool:
        if rel_path == allowed_export:
            return True
        return rel_path.endswith(".md") and any(
            rel_path.startswith(prefix) for prefix in allowed_report_prefixes
        )

    blocking = sorted({path for path in dirty_paths if not _is_allowed(path)})
    if blocking:
        preview = ", ".join(blocking[:5])
        suffix = f" (+{len(blocking) - 5} more)" if len(blocking) > 5 else ""
        raise PublishError(
            f"Auto-publish aborted because unrelated files have uncommitted changes: "
            f"{preview}{suffix}. Commit or stash them, or re-run with --no-publish."
        )

    unique_paths = sorted(set(dirty_paths))
    add_res = _run_git(["add", "-A", "--", *unique_paths], cwd=git_root)
    if add_res.returncode != 0:
        raise PublishError(f"Failed to stage briefing artifacts: {add_res.stderr.strip()}")

    diff_check = _run_git(["diff", "--cached", "--quiet"], cwd=git_root)
    if diff_check.returncode == 0:
        return PublishResult(
            published=False,
            branch=branch,
            message="Briefing artifacts match HEAD; nothing new to publish.",
        )

    action = "initialize" if mode == "init" else "publish"
    profiles_label = ", ".join(resolved_profiles)
    unique_weeks = list(dict.fromkeys(iso_weeks))
    weeks_label = ", ".join(unique_weeks) if unique_weeks else "briefing"
    commit_msg = f"chore(briefing): {action} {profiles_label} ({weeks_label})"

    commit_res = _run_git(["commit", "-m", commit_msg], cwd=git_root)
    if commit_res.returncode != 0:
        detail = commit_res.stderr.strip() or commit_res.stdout.strip()
        raise PublishError(f"Failed to commit briefing artifacts: {detail}")

    sha_res = _run_git(["rev-parse", "--short", "HEAD"], cwd=git_root)
    commit_sha = sha_res.stdout.strip() if sha_res.returncode == 0 else None

    push_res = _run_git(["push", remote, "HEAD"], cwd=git_root)
    if push_res.returncode != 0:
        detail = push_res.stderr.strip() or push_res.stdout.strip()
        raise PublishError(
            f"Committed {commit_sha or 'briefing'} locally, but `git push {remote} HEAD` failed: {detail}"
        )

    return PublishResult(
        published=True,
        commit_sha=commit_sha,
        branch=branch,
        message=commit_msg,
        staged_paths=unique_paths,
    )
