"""Permission settings and durable per-attempt reservations."""

import sqlalchemy as sa
from alembic import op

revision = "a820c1a47e08"
down_revision = "f631a901ba21"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = sa.inspect(op.get_bind()).get_table_names()
    if "dispatchconfig" not in tables:
        op.create_table("dispatchconfig",
            sa.Column("scope", sa.String(), primary_key=True),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("rules", sa.JSON(), nullable=False))
    if "dispatchattempt" not in tables:
        op.create_table("dispatchattempt",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("scope", sa.String(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column("detail", sa.JSON(), nullable=False))
        for key in ("scope", "created_at"):
            op.create_index("ix_dispatchattempt_" + key, "dispatchattempt", [key])


def downgrade() -> None:
    for table in ("dispatchconfig", "dispatchattempt"):
        if op.get_bind().execute(sa.select(1).select_from(sa.table(table)).limit(1)).first():
            raise RuntimeError("Restore a pre-upgrade backup to avoid losing dispatch controls or usage.")
    op.drop_table("dispatchattempt")
    op.drop_table("dispatchconfig")
