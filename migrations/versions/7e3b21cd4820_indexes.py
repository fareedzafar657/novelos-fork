"""Rebuildable per-project embedding generations."""

import sqlalchemy as sa
from alembic import op

revision = "7e3b21cd4820"
down_revision = "ff641fc83b19"
branch_labels = None
depends_on = None


def upgrade() -> None:
    db = sa.inspect(op.get_bind())
    if not db.has_table("indexgeneration"):
        op.create_table("indexgeneration",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), index=True, nullable=False),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("profile", sa.JSON(), nullable=False),
            sa.Column("progress", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, index=True))
    if not db.has_table("indexvector"):
        op.create_table("indexvector",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), index=True, nullable=False),
            sa.Column("generation_id", sa.String(), sa.ForeignKey("indexgeneration.id", ondelete="CASCADE"), index=True, nullable=False),
            sa.Column("fingerprint", sa.String(), nullable=False),
            sa.Column("values", sa.JSON(), nullable=False),
            sa.UniqueConstraint("generation_id", "fingerprint"))


def downgrade() -> None:
    op.drop_table("indexvector")
    op.drop_table("indexgeneration")
