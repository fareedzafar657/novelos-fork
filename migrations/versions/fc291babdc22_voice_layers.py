"""Private scoped voice measurements."""

import sqlalchemy as sa
from alembic import op

revision = "fc291babdc22"
down_revision = "c48ea17628ab"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("voicelayer"):
        op.create_table(
            "voicelayer",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), nullable=False),
            sa.Column("identity", sa.String(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("versions", sa.JSON(), nullable=False),
            sa.UniqueConstraint("project_id", "identity"),
        )
        op.create_index("ix_voicelayer_project_id", "voicelayer", ["project_id"])


def downgrade() -> None:
    op.drop_table("voicelayer")
