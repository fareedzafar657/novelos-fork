"""Scoped manuscript review decisions."""

import sqlalchemy as sa
from alembic import op

revision = "862a82e921ab"
down_revision = "7e3b21cd4820"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("findingreview"):
        op.create_table(
            "findingreview",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), index=True, nullable=False),
            sa.Column("history", sa.JSON(), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("findingreview")
