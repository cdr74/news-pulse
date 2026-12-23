"""News Pulse Command Line Interface (Click + Rich)."""

from __future__ import annotations

import asyncio
import functools
import http.server
import shutil
import subprocess
from pathlib import Path
from typing import cast

import click
from rich.console import Console
from rich.table import Table

from pulse import __version__
from pulse.core.config import PulseSettings
from pulse.core.models import LLMProviderName, validate_iso_week
from pulse.core.profiles import ProfileLoadError, discover_profiles
from pulse.db.repository import PulseRepository
from pulse.pipeline.runner import PulsePipelineRunner
from pulse.presentation.exporter import export_pulse_bundle
from pulse.presentation.markdown import write_markdown_digest
from pulse.providers.base import LLMProviderError

_PROVIDER_CHOICES = ("agy", "gemini", "openai_compat", "ollama", "mock")


def _console() -> Console:
    return Console()


@click.group()
@click.version_option(version=__version__, prog_name="pulse")
def main() -> None:
    """News Pulse: profile-driven weekly product & practitioner news briefing CLI."""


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

    table = Table(title=f"Topic Profiles ({settings.pulse_profiles_dir})")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Name", style="bold")
    table.add_column("Sources", justify="right")
    table.add_column("Top N", justify="right")
    table.add_column("Window", justify="right")
    table.add_column("Rubric Hash", style="dim", no_wrap=True)

    for profile in profiles:
        enabled_count = len(profile.enabled_sources())
        total_count = len(profile.sources)
        table.add_row(
            profile.id,
            profile.name,
            f"{enabled_count}/{total_count}",
            str(profile.top_n),
            f"{profile.lookback_days}d",
            profile.rubric_hash(),
        )

    console.print(table)


@main.command("sync")
@click.option("--profile", "profile_id", default=None, help="Topic Profile ID (e.g. ai-sdlc).")
@click.option("--week", "iso_week", default=None, help="Target ISO week override (YYYY-WXX).")
@click.option(
    "--provider",
    type=click.Choice(_PROVIDER_CHOICES, case_sensitive=False),
    default=None,
    help="Override active LLM provider.",
)
@click.option("--mock", is_flag=True, help="Shortcut for --provider mock (deterministic offline).")
@click.option("--force-reval", is_flag=True, help="Bypass cached LLM evaluations for this week.")
@click.option("--no-export", is_flag=True, help="Skip automatic pulse.json and Markdown export.")
@click.option(
    "--no-curation", is_flag=True, help="Skip Layer 3 Editor-in-Chief semantic curation pass."
)
def sync_cmd(
    profile_id: str | None,
    iso_week: str | None,
    provider: str | None,
    mock: bool,
    force_reval: bool,
    no_export: bool,
    no_curation: bool,
) -> None:
    """Run the full 3-stage editorial pipeline and generate the weekly briefing."""
    settings = PulseSettings()
    console = _console()

    selected_provider: LLMProviderName | None = None
    if mock:
        selected_provider = "mock"
    elif provider is not None:
        selected_provider = cast(LLMProviderName, provider.lower())

    runner = PulsePipelineRunner(settings)
    try:
        summary = asyncio.run(
            runner.run_sync(
                profile_id=profile_id,
                iso_week=iso_week,
                provider_override=selected_provider,
                force_reval=force_reval,
                auto_export=not no_export,
                enable_curation=not no_curation,
            )
        )
    except (ProfileLoadError, LLMProviderError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    failed_sources = [wm for wm in summary.ingestion.watermarks if wm.last_status == "error"]
    passed_count = sum(1 for res in summary.sieve_results if res.passed)

    console.print(
        f"[bold green]Sync complete:[/bold green] {summary.profile.name} "
        f"([cyan]{summary.iso_week}[/cyan])"
    )
    console.print(
        f"  Funnel: {len(summary.sieve_results)} scanned → {passed_count} sieved → "
        f"{len(summary.clusters)} clusters → [bold]{len(summary.ranking.briefing.entries)}[/bold] selected"
    )
    console.print(
        f"  Stage 3: {summary.ranking.cache_hits} cached, "
        f"{len(summary.ranking.new_evaluations)} newly evaluated, "
        f"{summary.ranking.curation_merges_applied} editor merges, "
        f"{summary.ranking.curation_drops_applied} editor drops"
    )

    if failed_sources:
        names = ", ".join(wm.source_id for wm in failed_sources)
        console.print(f"  [yellow]Source errors isolated ({len(failed_sources)}):[/yellow] {names}")

    if summary.ranking.failed_story_ids:
        detail = (
            f" ({summary.ranking.sample_evaluation_error})"
            if summary.ranking.sample_evaluation_error
            else ""
        )
        console.print(
            f"  [yellow]LLM evaluation failures isolated:[/yellow] "
            f"{len(summary.ranking.failed_story_ids)}{detail}"
        )

    if summary.ranking.curation_error:
        console.print(
            f"  [yellow]Editor-in-Chief degraded gracefully:[/yellow] "
            f"{summary.ranking.curation_error}"
        )

    if summary.ranking.briefing.entries:
        table = Table(title=f"Top {len(summary.ranking.briefing.entries)} — {summary.iso_week}")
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
    if summary.digest_path is not None:
        console.print(f"  Markdown digest: [cyan]{summary.digest_path}[/cyan]")


@main.command("export")
@click.option(
    "--output",
    "output_path",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Target JSON output path (defaults to PULSE_EXPORT_PATH).",
)
def export_cmd(output_path: Path | None) -> None:
    """Export all stored weekly briefings from SQLite into static pulse.json."""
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
    """Regenerate a weekly Markdown digest offline from SQLite."""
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
            + ". Run `pulse sync` first."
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
    """Launch the local Briefing Reader Web UI."""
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
