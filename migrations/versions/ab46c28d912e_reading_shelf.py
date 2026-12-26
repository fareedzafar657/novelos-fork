"""Book-private reading annotations and per-receipt permissions."""

import sqlalchemy as sa
from alembic import op

revision = "ab46c28d912e"
down_revision = "862a82e921ab"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("readingshelf"):
        op.create_table(
            "readingshelf",
            sa.Column("receipt_id", sa.String(), sa.ForeignKey("sourcereceipt.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("cutoff", sa.Integer(), nullable=False),
            sa.Column("analysis", sa.Boolean(), nullable=False),
            sa.Column("transfer", sa.Boolean(), nullable=False),
            sa.Column("notes", sa.JSON(), nullable=False),
        )


def downgrade() -> None:
    # A prior build cannot enforce the permissions for dependent proposals.
    records = sa.table("storyrecord", sa.column("id", sa.String()), sa.column("data", sa.JSON()))
    bind = op.get_bind()
    for key, data in bind.execute(sa.select(records.c.id, records.c.data)):
        if data.get("origin") == "private-reference":
            bind.execute(records.delete().where(records.c.id == key))
    op.drop_table("readingshelf")
