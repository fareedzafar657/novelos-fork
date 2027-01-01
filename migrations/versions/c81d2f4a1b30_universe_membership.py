"""Opt-in universe libraries, immutable configuration releases and book pins."""

import sqlalchemy as sa
from alembic import op

revision = "c81d2f4a1b30"
down_revision = "b913dc8ae509"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = sa.inspect(op.get_bind()).get_table_names()
    if "universe" not in tables:
        op.create_table("universe",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("created_at", sa.DateTime(), nullable=False))
        op.create_index("ix_universe_created_at", "universe", ["created_at"])
    if "universerelease" not in tables:
        op.create_table("universerelease",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("universe_id", sa.String(), sa.ForeignKey("universe.id"), nullable=False),
            sa.Column("number", sa.Integer(), nullable=False),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("universe_id", "number"))
        op.create_index("ix_universerelease_created_at", "universerelease", ["created_at"])
    if "universemembership" not in tables:
        op.create_table("universemembership",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"),
                      nullable=False, unique=True),
            sa.Column("release_id", sa.String(), sa.ForeignKey("universerelease.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False))
        op.create_index("ix_universemembership_created_at", "universemembership", ["created_at"])
        op.create_index("ix_universemembership_release_id", "universemembership", ["release_id"])


def downgrade() -> None:
    tables = ("universemembership", "universerelease", "universe")
    for name in tables:
        if op.get_bind().execute(sa.select(1).select_from(sa.table(name)).limit(1)).first():
            raise RuntimeError("Restore a pre-upgrade backup to preserve universe libraries and book links.")
    for name in tables:
        op.drop_table(name)
