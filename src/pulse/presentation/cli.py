"""News Pulse Command Line Interface."""

import click

from pulse import __version__


@click.group()
@click.version_option(version=__version__, prog_name="pulse")
def main() -> None:
    """News Pulse: profile-driven weekly product & practitioner news briefing CLI."""


if __name__ == "__main__":
    main()
