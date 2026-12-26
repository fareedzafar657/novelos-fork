"""Source-bound assertions, release manifests and book policies."""

import sqlalchemy as sa
from alembic import op

revision = "497b913c7f18"
down_revision = "38c86d1e19af"
branch_labels = None
depends_on = None


def upgrade() -> None:
    db = sa.inspect(op.get_bind())
    if not db.has_table("evidenceclaim"):
        op.create_table("evidenceclaim",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("receipt_id", sa.String(), sa.ForeignKey("sourcereceipt.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("translation_id", sa.String(), sa.ForeignKey("translation.id", ondelete="CASCADE"), index=True),
            sa.Column("assertion", sa.JSON(), nullable=False),
            sa.Column("decisions", sa.JSON(), nullable=False))
    if not db.has_table("reviewpolicy"):
        op.create_table("reviewpolicy",
            sa.Column("universe_id", sa.String(), sa.ForeignKey("universe.id"), primary_key=True),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("settings", sa.JSON(), nullable=False))
    if not db.has_table("evidencemanifest"):
        op.create_table("evidencemanifest",
            sa.Column("release_id", sa.String(), sa.ForeignKey("universerelease.id"), primary_key=True),
            sa.Column("data", sa.JSON(), nullable=False))
    if not db.has_table("bookreview"):
        op.create_table("bookreview",
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("preferences", sa.JSON(), nullable=False))


def downgrade() -> None:
    tables = ("bookreview", "evidencemanifest", "reviewpolicy", "evidenceclaim")
    for name in tables:
        if op.get_bind().execute(sa.select(1).select_from(sa.table(name)).limit(1)).first():
            raise RuntimeError("Restore a pre-upgrade backup to preserve evidence.")
    for name in tables:
        op.drop_table(name)
