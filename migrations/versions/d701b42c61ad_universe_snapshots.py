"""Keep universe record values separate from reusable release templates."""

import sqlalchemy as sa
from alembic import op

revision = "d701b42c61ad"
down_revision = "c81d2f4a1b30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("universesnapshot"):
        op.create_table("universesnapshot",
            sa.Column("release_id", sa.String(), sa.ForeignKey("universerelease.id"), primary_key=True),
            sa.Column("records", sa.JSON(), nullable=False))


def downgrade() -> None:
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT 1 FROM universesnapshot LIMIT 1")).first():
        raise RuntimeError("Restore a pre-upgrade backup to preserve universe data.")
    releases = sa.table("universerelease", sa.column("config", sa.JSON()))
    if any("structure" in item for item in conn.scalars(sa.select(releases.c.config))):
        raise RuntimeError("The previous app cannot read custom structures.")
    op.drop_table("universesnapshot")
