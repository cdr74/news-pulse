"""Weekly GitHub-Flavored Markdown digest generator backed by Jinja2."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment

from pulse.core.models import WeeklyBriefing, format_utc_iso
from pulse.presentation.exporter import atomic_write_text

_DIGEST_TEMPLATE = """\
# {{ briefing.profile_name }} — {{ briefing.iso_week }}

- **Window:** {{ date_range }}
- **Generated:** {{ generated_at }}
- **Funnel:** {{ briefing.total_ingested }} scanned → {{ briefing.total_passed_sieve }} sieved → {{ briefing.total_clusters }} stories → **Top {{ briefing.entries | length }}**

---
{% if not briefing.entries %}

*No qualifying high-substance stories were selected for this window.*
{% else %}
{% for entry in briefing.entries %}

## {{ entry.rank }}. [{{ entry.headline }}]({{ entry.url }})

- **Category:** `{{ entry.category }}` · **Source:** {{ entry.primary_source }}{% if entry.is_official_vendor %} *(Official)*{% endif %} · **Coverage:** {{ entry.outlet_count }} {{ "outlet" if entry.outlet_count == 1 else "outlets" }} · **Score:** `{{ "%.2f"|format(entry.substance_score) }}` · **Published:** {{ entry.published_at.strftime("%Y-%m-%d") }}

{{ entry.summary }}

> **Why it matters:** {{ entry.why_it_matters }}
{% if entry.related_links %}

**Related coverage:**
{% for link in entry.related_links %}
- [{{ link.title }}]({{ link.url }}) — *{{ link.source_name }}*
{% endfor %}
{% endif %}
{% endfor %}
{% endif %}
"""

_JINJA_ENV = Environment(autoescape=False, trim_blocks=True, lstrip_blocks=True)


def render_markdown_digest(briefing: WeeklyBriefing) -> str:
    """Render a ``WeeklyBriefing`` into a clean GitHub-Flavored Markdown report."""
    template = _JINJA_ENV.from_string(_DIGEST_TEMPLATE)
    date_range = (
        f"{briefing.window_start.strftime('%Y-%m-%d')} – {briefing.window_end.strftime('%Y-%m-%d')}"
    )
    rendered = template.render(
        briefing=briefing,
        date_range=date_range,
        generated_at=format_utc_iso(briefing.generated_at),
    )
    return rendered.rstrip() + "\n"


def write_markdown_digest(briefing: WeeklyBriefing, output_path: Path) -> Path:
    """Atomically write a rendered weekly Markdown digest to ``output_path``."""
    content = render_markdown_digest(briefing)
    return atomic_write_text(output_path, content)
