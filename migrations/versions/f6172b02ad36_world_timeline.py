"""Book-private world timeline variants."""

import sqlalchemy as sa
from alembic import op

revision = "f6172b02ad36"
down_revision = "e25b8dc1ca04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("worldtimeline"):
        op.create_table(
            "worldtimeline",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), nullable=False),
            sa.Column("variant", sa.String(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("data", sa.JSON(), nullable=False),
            sa.UniqueConstraint("project_id", "variant"),
        )
        op.create_index("ix_worldtimeline_project_id", "worldtimeline", ["project_id"])


def downgrade() -> None:
    op.drop_table("worldtimeline")
