"""Private chapter Director checkpoints and outline history."""

import sqlalchemy as sa
from alembic import op

revision = "ce30ac1ef394"
down_revision = "ab46c28d912e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("directorplan"):
        op.create_table(
            "directorplan",
            sa.Column("chapter_id", sa.String(), sa.ForeignKey("chapter.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("serial", sa.Integer(), nullable=False),
            sa.Column("state", sa.JSON(), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("directorplan")
