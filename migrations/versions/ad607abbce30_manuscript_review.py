"""Local manuscript review controls and coverage."""

import sqlalchemy as sa
from alembic import op

revision = "ad607abbce30"
down_revision = "fc291babdc22"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("manuscriptreview"):
        op.create_table(
            "manuscriptreview",
            sa.Column(
                "project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
            ),
            sa.Column("serial", sa.Integer(), nullable=False),
            sa.Column("state", sa.JSON(), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("manuscriptreview")
