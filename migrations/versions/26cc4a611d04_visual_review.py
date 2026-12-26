"""Private per-receipt visual review history."""

import sqlalchemy as sa
from alembic import op

revision = "26cc4a611d04"
down_revision = "1c97e310d922"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("visualreview"):
        op.create_table("visualreview",
            sa.Column("receipt_id", sa.String(), sa.ForeignKey("sourcereceipt.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("history", sa.JSON(), nullable=False))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM visualreview LIMIT 1")).first():
        raise RuntimeError("Restore a pre-upgrade backup to preserve visual reviews.")
    op.drop_table("visualreview")
