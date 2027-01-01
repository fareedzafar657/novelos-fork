"""Local, immutable universe rules per library release."""

import sqlalchemy as sa
from alembic import op

revision = "e271bef22c18"
down_revision = "d701b42c61ad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("universeruleset"):
        op.create_table("universeruleset",
            sa.Column("release_id", sa.String(), sa.ForeignKey("universerelease.id"), primary_key=True),
            sa.Column("rules", sa.JSON(), nullable=False))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM universeruleset LIMIT 1")).first():
        raise RuntimeError("Restore a pre-upgrade backup to preserve authored rules.")
    op.drop_table("universeruleset")
