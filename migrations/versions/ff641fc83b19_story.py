"""Private story assertions and extraction preferences."""

import sqlalchemy as sa
from alembic import op

revision = "ff641fc83b19"
down_revision = "497b913c7f18"
branch_labels = None
depends_on = None


def upgrade() -> None:
    db = sa.inspect(op.get_bind())
    if not db.has_table("storyrecord"):
        op.create_table("storyrecord",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), index=True, nullable=False),
            sa.Column("memory_id", sa.String(), sa.ForeignKey("memory.id", ondelete="CASCADE"), index=True),
            sa.Column("data", sa.JSON(), nullable=False))
    if not db.has_table("storypolicy"):
        op.create_table("storypolicy",
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("settings", sa.JSON(), nullable=False))


def downgrade() -> None:
    for name in ("storyrecord", "storypolicy"):
        if op.get_bind().execute(sa.select(1).select_from(sa.table(name)).limit(1)).first():
            raise RuntimeError("Restore a pre-upgrade backup to preserve story evidence.")
    op.drop_table("storyrecord")
    op.drop_table("storypolicy")
