"""Bring the application database to the latest schema.

The API and the worker call :func:`upgrade` at startup, so the user never
needs a terminal to migrate; ``just db-migrate`` does the same by
hand. The upgrade runs inside one ``BEGIN IMMEDIATE`` transaction (SQLite DDL
is transactional), so two processes starting together migrate once: the
second waits, then finds the schema already at head.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from shadowdesk.db.engine import Database

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def head_revision() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def current_revision(db: Database) -> str | None:
    with db.read() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def upgrade(db: Database) -> str | None:
    """Apply every pending migration; return the resulting revision."""
    config = alembic_config()
    with db.write() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    return current_revision(db)
