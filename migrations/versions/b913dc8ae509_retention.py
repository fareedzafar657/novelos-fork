"""Private recovery bin and explicit automatic snapshot provenance."""

import sqlalchemy as sa
from alembic import op

revision = "b913dc8ae509"
down_revision = "a820c1a47e08"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "retentionrecord" not in inspector.get_table_names():
        op.create_table("retentionrecord",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), nullable=False),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False))
        for key in ("project_id", "kind", "created_at"):
            op.create_index("ix_retentionrecord_" + key, "retentionrecord", [key])
    if "automatic" not in {c["name"] for c in inspector.get_columns("chapterversion")}:
        op.add_column("chapterversion", sa.Column("automatic", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM retentionrecord LIMIT 1")).first():
        raise RuntimeError("Restore a pre-upgrade backup to preserve local recovery and withdrawal records.")
    op.drop_column("chapterversion", "automatic")
    op.drop_table("retentionrecord")
