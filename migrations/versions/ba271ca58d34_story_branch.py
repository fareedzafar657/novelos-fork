"""Local fork ancestry and common base for comparison."""

import sqlalchemy as sa
from alembic import op

revision = "ba271ca58d34"
down_revision = "9ae427d0e618"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("storybranch"):
        op.create_table(
            "storybranch",
            sa.Column(
                "project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
            ),
            sa.Column("parent_id", sa.String(), nullable=False),
            sa.Column("confirmation", sa.String(), nullable=False, unique=True),
            sa.Column("base", sa.JSON(), nullable=False),
        )
        op.create_index("ix_storybranch_parent_id", "storybranch", ["parent_id"])


def downgrade() -> None:
    op.drop_table("storybranch")
