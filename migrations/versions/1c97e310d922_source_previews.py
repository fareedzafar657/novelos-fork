"""Local source previews. No published records."""

import sqlalchemy as sa
from alembic import op

revision = "1c97e310d922"
down_revision = "f138c427e30a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("sourcepreview"):
        op.create_table("sourcepreview",
            sa.Column("receipt_id", sa.String(), sa.ForeignKey("sourcereceipt.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("result", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, index=True))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM sourcepreview LIMIT 1")).first():
        raise RuntimeError("Restore a pre-upgrade backup to preserve source previews.")
    op.drop_table("sourcepreview")
