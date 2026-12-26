"""Private source grants, separate from book exports."""

import sqlalchemy as sa
from alembic import op

revision = "f138c427e30a"
down_revision = "e271bef22c18"
branch_labels = None
depends_on = None


def upgrade() -> None:
    db = sa.inspect(op.get_bind())
    if not db.has_table("sourceasset"):
        op.create_table("sourceasset",
            sa.Column("digest", sa.String(64), primary_key=True),
            sa.Column("content", sa.LargeBinary(), nullable=False))
    if not db.has_table("sourcereceipt"):
        op.create_table("sourcereceipt",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("scope", sa.String(), nullable=False, index=True),
            sa.Column("details", sa.JSON(), nullable=False),
            sa.Column("fingerprint", sa.String(), nullable=False),
            sa.Column("asset", sa.String(), sa.ForeignKey("sourceasset.digest"), index=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, index=True))


def downgrade() -> None:
    for table in ("sourcereceipt", "sourceasset"):
        if op.get_bind().execute(sa.select(1).select_from(sa.table(table)).limit(1)).first():
            raise RuntimeError("Restore a pre-upgrade backup to preserve sources.")
    op.drop_table("sourcereceipt")
    op.drop_table("sourceasset")
