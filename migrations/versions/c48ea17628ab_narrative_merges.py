"""Reversible narrative merge groups."""

import sqlalchemy as sa
from alembic import op

revision = "c48ea17628ab"
down_revision = "ba271ca58d34"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("mergegroup"):
        op.create_table(
            "mergegroup",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), nullable=False),
            sa.Column("confirmation", sa.String(), unique=True, nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("undone", sa.Boolean(), nullable=False),
            sa.Column("data", sa.JSON(), nullable=False),
        )
        for key in ("project_id", "created_at"):
            op.create_index("ix_mergegroup_" + key, "mergegroup", [key])


def downgrade() -> None:
    op.drop_table("mergegroup")
