"""News Pulse Command Line Interface (Click + Rich)."""

from __future__ import annotations

import asyncio
import functools
import http.server
import shutil
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import click
from rich.console import Console
from rich.table import Table

from pulse import __version__
from pulse.core.config import PulseSettings
from pulse.core.models import LLMProviderName, TopicProfile, validate_iso_week
from pulse.core.profiles import ProfileLoadError, discover_profiles, load_profile
from pulse.db.repository import PulseRepository
from pulse.pipeline.runner import (
    MAX_INIT_LOOKBACK_DAYS,
    PulsePipelineRunner,
    SyncRunSummary,
    SyncStateError,
)
from pulse.presentation.exporter import export_pulse_bundle
from pulse.presentation.markdown import write_markdown_digest
from pulse.presentation.publisher import PublishError, PublishResult, publish_briefing_artifacts
from pulse.providers.base import LLMProviderError

_PROVIDER_CHOICES = ("agy", "gemini", "openai_compat", "ollama", "mock")


def _console() -> Console:
    return Console()


def _parse_since_option(raw: str | None) -> datetime | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
        try:
            return datetime.strptime(cleaned, "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError as exc:
            raise click.BadParameter(
                f"Invalid date {raw!r}; expected YYYY-MM-DD or ISO-8601 timestamp."
            ) from exc
    iso_candidate = f"{cleaned[:-1]}+00:00" if cleaned.endswith(("Z", "z")) else cleaned
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError as exc:
        raise click.BadParameter(
            f"Invalid timestamp {raw!r}; expected YYYY-MM-DD or ISO-8601 timestamp."
        ) from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _resolve_target_profiles(
    settings: PulseSettings,
    requested_ids: Sequence[str],
) -> list[TopicProfile]:
    if requested_ids:
        unique_ids = list(dict.fromkeys(requested_ids))
        return [load_profile(pid, settings.pulse_profiles_dir) for pid in unique_ids]
    profiles = discover_profiles(settings.pulse_profiles_dir)
    if not profiles:
        raise ProfileLoadError(
            f"No Topic Profiles found in {settings.pulse_profiles_dir}",
            path=settings.pulse_profiles_dir,
        )
    return profiles


def _render_run_summary(
    console: Console,
    summary: SyncRunSummary,
) -> None:
    verb = "Initial load" if summary.mode == "init" else "Sync"
    weeks_label = ", ".join(w.iso_week for w in summary.weeks)
    console.print(
        f"[bold green]{verb} complete:[/bold green] {summary.profile.name} "
        f"([cyan]{weeks_label}[/cyan])"
    )
    console.print(
        f"  Window: {summary.window_start.strftime('%Y-%m-%d %H:%M UTC')} → "
        f"{summary.window_end.strftime('%Y-%m-%d %H:%M UTC')} "
        f"({len(summary.ingestion.items)} fetched)"
    )

    if summary.purged_reports:
        console.print(f"  Swept prior reports: {len(summary.purged_reports)}")

    failed_sources = [wm for wm in summary.ingestion.watermarks if wm.last_status == "error"]
    if failed_sources:
        names = ", ".join(wm.source_id for wm in failed_sources)
        console.print(f"  [yellow]Source errors isolated ({len(failed_sources)}):[/yellow] {names}")

    for week_res in summary.weeks:
        passed_count = sum(1 for res in week_res.sieve_results if res.passed)
        console.print(
            f"  [bold]{week_res.iso_week}[/bold]: {len(week_res.sieve_results)} scanned → "
            f"{passed_count} sieved → {len(week_res.clusters)} clusters → "
            f"[bold]{len(week_res.ranking.briefing.entries)}[/bold] selected "
            f"({week_res.ranking.cache_hits} cached, "
            f"{len(week_res.ranking.new_evaluations)} newly evaluated, "
            f"{week_res.ranking.curation_merges_applied} merges, "
            f"{week_res.ranking.curation_drops_applied} drops)"
        )
        if week_res.ranking.failed_story_ids:
            detail = (
                f" ({week_res.ranking.sample_evaluation_error})"
                if week_res.ranking.sample_evaluation_error
                else ""
            )
            console.print(
                f"    [yellow]LLM evaluation failures isolated:[/yellow] "
                f"{len(week_res.ranking.failed_story_ids)}{detail}"
            )
        if week_res.ranking.curation_error:
            console.print(
                f"    [yellow]Editor-in-Chief degraded gracefully:[/yellow] "
                f"{week_res.ranking.curation_error}"
            )

    if summary.ranking.briefing.entries:
        table = Table(
            title=(
                f"{summary.profile.name} — Top {len(summary.ranking.briefing.entries)} "
                f"({summary.iso_week})"
            )
        )
        table.add_column("#", justify="right", style="cyan", no_wrap=True)
        table.add_column("Headline", style="bold")
        table.add_column("Category", style="magenta")
        table.add_column("Source", style="green")
        table.add_column("Score", justify="right")
        for entry in summary.ranking.briefing.entries:
            table.add_row(
                str(entry.rank),
                entry.headline,
                entry.category,
                entry.primary_source,
                f"{entry.substance_score:.2f}",
            )
        console.print(table)

    if summary.export_path is not None:
        console.print(f"  Exported JSON: [cyan]{summary.export_path}[/cyan]")
    for digest_file in summary.digest_paths:
        console.print(f"  Markdown digest: [cyan]{digest_file}[/cyan]")


def _render_publish_result(console: Console, publish_result: PublishResult | None) -> None:
    if publish_result is None:
        return
    if publish_result.published:
        console.print(
            f"[bold green]Published:[/bold green] {publish_result.commit_sha} → "
            f"origin/{publish_result.branch} ({publish_result.message})"
        )
    else:
        console.print(f"[dim]Publish skipped:[/dim] {publish_result.message}")


@click.group()
@click.version_option(version=__version__, prog_name="pulse")
def main() -> None:
    """News Pulse: profile-driven product & engineering news briefing CLI.

    \b
    Usage commands:
      init      Initial load: choose timeframe, sweep topic data, sync & publish (all profiles by default)
      sync      Incremental sync: continue dynamically from last sync/init & publish (all initialized profiles by default)
      profiles  List and validate configured Topic Profiles

    \b
    Development commands:
      ui        [dev] Launch local Briefing Reader preview server
      export    [dev] Regenerate web/public/pulse.json offline from SQLite
      digest    [dev] Regenerate weekly Markdown digest offline from SQLite
    """


@main.command("profiles")
def profiles_cmd() -> None:
    """List and validate all Topic Profiles in the configured profiles directory."""
    settings = PulseSettings()
    console = _console()
    try:
        profiles = discover_profiles(settings.pulse_profiles_dir)
    except ProfileLoadError as exc:
        raise click.ClickException(str(exc)) from exc

    if not profiles:
        console.print(f"[yellow]No Topic Profiles found in {settings.pulse_profiles_dir}[/yellow]")
        return

    with PulseRepository(settings.pulse_db_path) as repo:
        states = {p.id: repo.get_profile_sync_state(p.id) for p in profiles}

    table = Table(title=f"Topic Profiles ({settings.pulse_profiles_dir})")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Name", style="bold")
    table.add_column("Sources", justify="right")
    table.add_column("Top N", justify="right")
    table.add_column("Last Sync", style="green", no_wrap=True)
    table.add_column("Rubric Hash", style="dim", no_wrap=True)

    for profile in profiles:
        enabled_count = len(profile.enabled_sources())
        total_count = len(profile.sources)
        state = states.get(profile.id)
        last_sync = (
            f"{state.last_sync_at.strftime('%Y-%m-%d %H:%M')} ({state.last_iso_week})"
            if state is not None
            else "not initialized"
        )
        table.add_row(
            profile.id,
            profile.name,
            f"{enabled_count}/{total_count}",
            str(profile.top_n),
            last_sync,
            profile.rubric_hash(),
        )

    console.print(table)


@main.command("init")
@click.option(
    "--profile",
    "profile_ids",
    multiple=True,
    help="Target Topic Profile ID (repeatable; defaults to ALL profiles in profiles/*.yaml).",
)
@click.option(
    "--days",
    type=click.IntRange(1, MAX_INIT_LOOKBACK_DAYS),
    default=None,
    help="Lookback timeframe in days (prompts interactively if omitted).",
)
@click.option(
    "--since",
    "since_raw",
    default=None,
    help="Explicit start date (YYYY-MM-DD or ISO-8601 UTC) instead of --days.",
)
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt before sweeping topic.")
@click.option(
    "--provider",
    type=click.Choice(_PROVIDER_CHOICES, case_sensitive=False),
    default=None,
    help="Override active LLM provider.",
)
@click.option("--mock", is_flag=True, help="[dev] Use MockProvider (auto-disables publish).")
@click.option("--no-export", is_flag=True, help="Skip pulse.json and Markdown export.")
@click.option("--no-publish", is_flag=True, help="Do not auto-commit and push to GitHub Pages.")
@click.option("--no-curation", is_flag=True, help="[dev] Skip Layer 3 Editor-in-Chief pass.")
def init_cmd(
    profile_ids: tuple[str, ...],
    days: int | None,
    since_raw: str | None,
    yes: bool,
    provider: str | None,
    mock: bool,
    no_export: bool,
    no_publish: bool,
    no_curation: bool,
) -> None:
    """Initial load: choose timeframe, sweep pre-existing topic data, backfill weeks & publish."""
    if days is not None and since_raw is not None:
        raise click.UsageError("Specify either --days or --since, not both.")

    settings = PulseSettings()
    console = _console()

    try:
        target_profiles = _resolve_target_profiles(settings, profile_ids)
    except ProfileLoadError as exc:
        raise click.ClickException(str(exc)) from exc

    target_label = ", ".join(p.id for p in target_profiles)
    since_dt = _parse_since_option(since_raw)
    if days is None and since_dt is None:
        default_days = target_profiles[0].lookback_days
        days = click.prompt(
            f"Initial lookback timeframe in days for [{target_label}] (1-{MAX_INIT_LOOKBACK_DAYS})",
            type=click.IntRange(1, MAX_INIT_LOOKBACK_DAYS),
            default=default_days,
        )

    # Confirm before sweeping pre-existing data for any targeted profile
    profiles_with_data: list[str] = []
    existing_report_count = 0
    with PulseRepository(settings.pulse_db_path) as repo:
        for profile in target_profiles:
            has_db = repo.has_profile_data(profile.id)
            reports = (
                list(settings.pulse_reports_dir.glob(f"{profile.id}-*.md"))
                if settings.pulse_reports_dir.is_dir()
                else []
            )
            if has_db or reports:
                profiles_with_data.append(profile.id)
                existing_report_count += len(reports)

    if profiles_with_data and not yes:
        confirmed = click.confirm(
            f"Existing data found for [{', '.join(profiles_with_data)}]. "
            f"Sweep their SQLite history and {existing_report_count} report file(s) before initial load?",
            default=False,
        )
        if not confirmed:
            console.print("[yellow]Initial load cancelled.[/yellow]")
            return

    selected_provider: LLMProviderName | None = None
    if mock:
        selected_provider = "mock"
    elif provider is not None:
        selected_provider = cast(LLMProviderName, provider.lower())

    runner = PulsePipelineRunner(settings)
    summaries: list[SyncRunSummary] = []
    try:
        for profile in target_profiles:
            summary = asyncio.run(
                runner.run_init(
                    profile_id=profile.id,
                    days=days,
                    since=since_dt,
                    provider_override=selected_provider,
                    auto_export=not no_export,
                    enable_curation=not no_curation,
                )
            )
            summaries.append(summary)
            _render_run_summary(console, summary)
    except (ProfileLoadError, LLMProviderError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    should_publish = not no_publish and not no_export and not mock
    if should_publish and summaries:
        all_weeks = [w.iso_week for s in summaries for w in s.weeks]
        try:
            publish_result = publish_briefing_artifacts(
                repo_root=Path.cwd(),
                profile_ids=[s.profile.id for s in summaries],
                mode="init",
                iso_weeks=all_weeks,
                export_path=settings.pulse_export_path,
                reports_dir=settings.pulse_reports_dir,
            )
        except PublishError as exc:
            raise click.ClickException(str(exc)) from exc
        _render_publish_result(console, publish_result)


@main.command("sync")
@click.option(
    "--profile",
    "profile_ids",
    multiple=True,
    help="Target Topic Profile ID (repeatable; defaults to ALL initialized profiles).",
)
@click.option(
    "--days",
    type=click.IntRange(1, MAX_INIT_LOOKBACK_DAYS),
    default=None,
    help="Override dynamic lookback with an explicit day count.",
)
@click.option(
    "--since",
    "since_raw",
    default=None,
    help="Override dynamic lookback with an explicit start date (YYYY-MM-DD or ISO-8601).",
)
@click.option(
    "--week", "iso_week", default=None, help="[dev] Pin single target ISO week (YYYY-WXX)."
)
@click.option(
    "--provider",
    type=click.Choice(_PROVIDER_CHOICES, case_sensitive=False),
    default=None,
    help="Override active LLM provider.",
)
@click.option("--mock", is_flag=True, help="[dev] Use MockProvider (auto-disables publish).")
@click.option("--force-reval", is_flag=True, help="[dev] Bypass cached LLM evaluations.")
@click.option("--no-export", is_flag=True, help="Skip pulse.json and Markdown export.")
@click.option("--no-publish", is_flag=True, help="Do not auto-commit and push to GitHub Pages.")
@click.option("--no-curation", is_flag=True, help="[dev] Skip Layer 3 Editor-in-Chief pass.")
def sync_cmd(
    profile_ids: tuple[str, ...],
    days: int | None,
    since_raw: str | None,
    iso_week: str | None,
    provider: str | None,
    mock: bool,
    force_reval: bool,
    no_export: bool,
    no_publish: bool,
    no_curation: bool,
) -> None:
    """Continue dynamically from last sync/init, update ISO week(s), and publish page."""
    if days is not None and since_raw is not None:
        raise click.UsageError("Specify either --days or --since, not both.")

    settings = PulseSettings()
    console = _console()
    since_dt = _parse_since_option(since_raw)

    try:
        candidate_profiles = _resolve_target_profiles(settings, profile_ids)
    except ProfileLoadError as exc:
        raise click.ClickException(str(exc)) from exc

    has_explicit_window = days is not None or since_dt is not None or iso_week is not None
    uninitialized_skipped: list[str] = []
    target_profiles: list[TopicProfile] = []

    if profile_ids or has_explicit_window:
        target_profiles = candidate_profiles
    else:
        # All-profiles default: sync every initialized profile, warn cleanly on uninitialized ones
        with PulseRepository(settings.pulse_db_path) as repo:
            for profile in candidate_profiles:
                if repo.get_profile_sync_state(profile.id) is not None:
                    target_profiles.append(profile)
                else:
                    uninitialized_skipped.append(profile.id)

        if not target_profiles:
            raise click.ClickException(
                "No profiles have been initialized yet. Run `uv run pulse init` first."
            )

    selected_provider: LLMProviderName | None = None
    if mock:
        selected_provider = "mock"
    elif provider is not None:
        selected_provider = cast(LLMProviderName, provider.lower())

    runner = PulsePipelineRunner(settings)
    summaries: list[SyncRunSummary] = []
    try:
        for profile in target_profiles:
            summary = asyncio.run(
                runner.run_sync(
                    profile_id=profile.id,
                    days=days,
                    since=since_dt,
                    iso_week=iso_week,
                    provider_override=selected_provider,
                    force_reval=force_reval,
                    auto_export=not no_export,
                    enable_curation=not no_curation,
                )
            )
            summaries.append(summary)
            _render_run_summary(console, summary)
    except (ProfileLoadError, LLMProviderError, SyncStateError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    if uninitialized_skipped:
        skipped_str = ", ".join(uninitialized_skipped)
        console.print(
            f"[yellow]Skipped uninitialized profile(s):[/yellow] {skipped_str} "
            f"(run `uv run pulse init --profile {uninitialized_skipped[0]}` to initialize)"
        )

    should_publish = not no_publish and not no_export and not mock
    if should_publish and summaries:
        all_weeks = [w.iso_week for s in summaries for w in s.weeks]
        try:
            publish_result = publish_briefing_artifacts(
                repo_root=Path.cwd(),
                profile_ids=[s.profile.id for s in summaries],
                mode="sync",
                iso_weeks=all_weeks,
                export_path=settings.pulse_export_path,
                reports_dir=settings.pulse_reports_dir,
            )
        except PublishError as exc:
            raise click.ClickException(str(exc)) from exc
        _render_publish_result(console, publish_result)


@main.command("export")
@click.option(
    "--output",
    "output_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Target JSON output path (defaults to PULSE_EXPORT_PATH).",
)
def export_cmd(output_path: Path | None) -> None:
    """[dev] Export all stored weekly briefings from SQLite into static pulse.json."""
    settings = PulseSettings()
    target = output_path or settings.pulse_export_path
    with PulseRepository(settings.pulse_db_path) as repo:
        written = export_pulse_bundle(repo, settings.pulse_profiles_dir, target)
    _console().print(f"[green]Exported static bundle:[/green] {written}")


@main.command("digest")
@click.option("--profile", "profile_id", default=None, help="Topic Profile ID (e.g. ai-sdlc).")
@click.option("--week", "iso_week", default=None, help="ISO week (YYYY-WXX); defaults to latest.")
@click.option(
    "--output",
    "output_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Target Markdown file path (defaults to reports/<profile>-<week>.md).",
)
def digest_cmd(profile_id: str | None, iso_week: str | None, output_path: Path | None) -> None:
    """[dev] Regenerate a weekly Markdown digest offline from SQLite."""
    settings = PulseSettings()
    target_profile = profile_id or settings.pulse_default_profile

    with PulseRepository(settings.pulse_db_path) as repo:
        if iso_week is not None:
            try:
                validated_week = validate_iso_week(iso_week)
            except ValueError as exc:
                raise click.ClickException(str(exc)) from exc
            briefing = repo.get_weekly_briefing(target_profile, validated_week)
        else:
            briefings = repo.list_weekly_briefings(target_profile)
            briefing = briefings[0] if briefings else None

    if briefing is None:
        raise click.ClickException(
            f"No stored briefing found for profile {target_profile!r}"
            + (f" ({iso_week})" if iso_week else "")
            + f". Run `uv run pulse init --profile {target_profile}` first."
        )

    target_file = output_path or (
        settings.pulse_reports_dir / f"{briefing.profile_id}-{briefing.iso_week}.md"
    )
    written = write_markdown_digest(briefing, target_file)
    _console().print(f"[green]Wrote Markdown digest:[/green] {written}")


@main.command("ui")
@click.option("--host", default="127.0.0.1", show_default=True, help="Bind host address.")
@click.option("--port", default=5173, show_default=True, type=int, help="Bind port number.")
def ui_cmd(host: str, port: int) -> None:
    """[dev] Launch the local Briefing Reader Web UI preview server."""
    console = _console()
    web_dir = Path("web")
    dist_dir = web_dir / "dist"
    npm_bin = shutil.which("npm")

    if (web_dir / "package.json").is_file() and (web_dir / "node_modules").is_dir() and npm_bin:
        console.print(f"[cyan]Starting Vite Briefing Reader on http://{host}:{port} ...[/cyan]")
        subprocess.run(
            [npm_bin, "run", "dev", "--", "--host", host, "--port", str(port)],
            cwd=str(web_dir),
            check=False,
        )
        return

    if dist_dir.is_dir() and (dist_dir / "index.html").is_file():
        console.print(
            f"[cyan]Serving prebuilt Briefing Reader ({dist_dir}) on http://{host}:{port} ...[/cyan]"
        )
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(dist_dir))
        with http.server.ThreadingHTTPServer((host, port), handler) as server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        return

    raise click.ClickException(
        "Briefing Reader frontend is not installed or built yet. "
        "Run `cd web && npm ci` (for dev mode) or `cd web && npm ci && npm run build`."
    )


if __name__ == "__main__":
    main()
