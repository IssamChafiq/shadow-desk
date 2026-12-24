"""Trial registry, studies, vault unlocks and the post-vault tag on runs.

Every run already stored becomes one trial, so research families keep their counts.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "trials",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("research_family", sa.String(length=200), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("source_id", sa.String(length=40), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("sharpe", sa.Float(), nullable=True),
        sa.Column("post_vault", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_trials_family", "trials", ["research_family"])

    op.create_table(
        "studies",
        sa.Column("study_id", sa.String(length=40), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("research_family", sa.String(length=200), nullable=False),
        sa.Column("base_run_id", sa.String(length=40), nullable=False),
        sa.Column("job_id", sa.String(length=32), nullable=True),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("request_json", sa.JSON(), nullable=False),
        sa.Column("post_vault", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("study_id"),
    )
    op.create_index("ix_studies_kind", "studies", ["kind", "created_at"])

    op.create_table(
        "vault_unlocks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("unlocked_at", sa.DateTime(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    op.execute(
        "INSERT INTO trials "
        "(created_at, research_family, source, source_id, config_hash, sharpe, post_vault) "
        "SELECT created_at, research_family, 'run', run_id, config_hash, sharpe, 0 "
        "FROM runs ORDER BY created_at, rowid"
    )
    with op.batch_alter_table("runs") as batch:
        batch.add_column(
            sa.Column("post_vault", sa.Boolean(), server_default=sa.false(), nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("runs") as batch:
        batch.drop_column("post_vault")
    op.drop_table("vault_unlocks")
    op.drop_index("ix_studies_kind", table_name="studies")
    op.drop_table("studies")
    op.drop_index("ix_trials_family", table_name="trials")
    op.drop_table("trials")
