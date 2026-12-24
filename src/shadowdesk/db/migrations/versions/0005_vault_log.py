"""The vault's unlock log is append-only.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IMMUTABLE = "the vault unlock log is immutable"


def upgrade() -> None:
    op.execute(
        "CREATE TRIGGER vault_unlocks_no_update BEFORE UPDATE ON vault_unlocks "
        f"BEGIN SELECT RAISE(ABORT, '{_IMMUTABLE}'); END"
    )
    op.execute(
        "CREATE TRIGGER vault_unlocks_no_delete BEFORE DELETE ON vault_unlocks "
        f"BEGIN SELECT RAISE(ABORT, '{_IMMUTABLE}'); END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS vault_unlocks_no_delete")
    op.execute("DROP TRIGGER IF EXISTS vault_unlocks_no_update")
