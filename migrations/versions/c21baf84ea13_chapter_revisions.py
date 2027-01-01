"""Chapter write guards and recoverable editor snapshots."""

import sqlalchemy as sa
from alembic import op

revision = "c21baf84ea13"
down_revision = "b7d3e91a5c20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # An unstamped create_all database may already contain these columns.
    inspector = sa.inspect(op.get_bind())
    for table, columns in (
        ("chapter", [sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
                     sa.Column("last_write", sa.String()), sa.Column("recovery_at", sa.DateTime())]),
        ("chapterversion", [sa.Column("doc", sa.JSON(), nullable=False, server_default="{}")]),
    ):
        existing = {c["name"] for c in inspector.get_columns(table)}
        for column in columns:
            if column.name not in existing:
                op.add_column(table, column)


def downgrade() -> None:
    op.drop_column("chapterversion", "doc")
    for column in ("recovery_at", "last_write", "revision"):
        op.drop_column("chapter", column)
