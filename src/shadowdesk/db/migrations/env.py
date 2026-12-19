"""Alembic environment: migrates the application database.

``shadowdesk.db.migrate.upgrade`` passes an open write connection in
``config.attributes["connection"]``; the ``alembic`` command line (used only
to author new revisions) falls back to the database from the settings.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import Connection

from shadowdesk.db.models import Base

config = context.config
target_metadata = Base.metadata


def _run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,  # SQLite cannot ALTER most things: copy-and-move tables
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    from shadowdesk.db.engine import Database
    from shadowdesk.settings import get_settings

    db = Database(get_settings().paths.db_path)
    try:
        with db.write() as conn:
            _run(conn)
    finally:
        db.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) migrations are not supported.")
run_migrations_online()
