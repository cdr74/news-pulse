"""Deterministic URL canonicalization and stable ID derivation."""

from __future__ import annotations

import hashlib
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "ref",
        "source",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "si",
        "s",
    }
)

_DEFAULT_PORTS: dict[str, int] = {
    "http": 80,
    "https": 443,
}


def _is_tracking_param(name: str) -> bool:
    lowered = name.lower()
    return lowered.startswith("utm_") or lowered in TRACKING_QUERY_PARAMS


def canonicalize_url(raw_url: str) -> str:
    """Normalize an HTTP(S) URL for deterministic deduplication and storage.

    Rules:
    - Require ``http`` or ``https`` scheme and a valid hostname.
    - Lowercase scheme and hostname; strip default ports (80/443).
    - Drop URL fragments (``#...``) and common tracking parameters.
    - Sort remaining query parameters deterministically.
    - Normalize root path to ``/`` and strip trailing slashes on non-root paths.
    """
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("URL must not be empty")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise ValueError(f"Unsupported URL scheme {parsed.scheme!r}; expected 'http' or 'https'")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError(f"URL is missing a valid hostname: {raw_url!r}")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid port in URL: {raw_url!r}") from exc

    host_part = f"[{hostname}]" if ":" in hostname else hostname.lower()
    if port is not None and port != _DEFAULT_PORTS[scheme]:
        netloc = f"{host_part}:{port}"
    else:
        netloc = host_part

    raw_path = parsed.path or "/"
    if raw_path != "/":
        path = raw_path.rstrip("/") or "/"
    else:
        path = "/"

    filtered_params = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=False)
        if not _is_tracking_param(key)
    ]
    filtered_params.sort(key=lambda pair: (pair[0], pair[1]))
    query = urlencode(filtered_params, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))


def compute_item_id(profile_id: str, canonical_url: str) -> str:
    """Return a deterministic 32-character hex ID for a profile-scoped raw item."""
    payload = f"{profile_id}\n{canonical_url}".encode()
    return hashlib.sha256(payload).hexdigest()[:32]


def compute_cluster_id(profile_id: str, iso_week: str, canonical_url: str) -> str:
    """Return a deterministic 32-character hex ID for a week-scoped story cluster."""
    payload = f"{profile_id}\n{iso_week}\n{canonical_url}".encode()
    return hashlib.sha256(payload).hexdigest()[:32]
