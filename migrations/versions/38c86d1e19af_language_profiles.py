"""Scoped language profiles and translation comparisons."""

import sqlalchemy as sa
from alembic import op

revision = "38c86d1e19af"
down_revision = "26cc4a611d04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    db = sa.inspect(op.get_bind())
    if not db.has_table("languageprofile"):
        op.create_table("languageprofile", sa.Column("scope", sa.String(), primary_key=True),
                        sa.Column("revision", sa.Integer(), nullable=False),
                        sa.Column("config", sa.JSON(), nullable=False))
    if not db.has_table("translation"):
        op.create_table("translation",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("scope", sa.String(), index=True, nullable=False),
            sa.Column("chapter_key", sa.String(), index=True, nullable=False),
            sa.Column("receipt_id", sa.String(), sa.ForeignKey("sourcereceipt.id", ondelete="CASCADE"), index=True),
            sa.Column("reference_id", sa.String(), sa.ForeignKey("sourcereceipt.id", ondelete="CASCADE"), index=True),
            sa.Column("detail", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), index=True, nullable=False))


def downgrade() -> None:
    for name in ("translation", "languageprofile"):
        if op.get_bind().execute(sa.select(1).select_from(sa.table(name)).limit(1)).first():
            raise RuntimeError("Restore a pre-upgrade backup to preserve translations.")
    op.drop_table("translation")
    op.drop_table("languageprofile")
