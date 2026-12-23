"""Embedded SQLite persistence layer for News Pulse."""

from pulse.db.repository import PulseRepository
from pulse.db.schema import SCHEMA_VERSION, DatabaseMigrationError

__all__ = [
    "DatabaseMigrationError",
    "PulseRepository",
    "SCHEMA_VERSION",
]
