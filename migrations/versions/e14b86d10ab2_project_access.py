"""Opt-in project disclosure rules. Existing projects have no policy."""

import sqlalchemy as sa
from alembic import op

revision = "e14b86d10ab2"
down_revision = "c21baf84ea13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = sa.inspect(op.get_bind()).get_table_names()
    if "projectaccess" not in tables:
        op.create_table("projectaccess",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), nullable=False, unique=True),
            sa.Column("owner", sa.String(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("rules", sa.JSON(), nullable=False),
            sa.Column("scenes", sa.JSON(), nullable=False))
    if "disclosure" not in tables:
        op.create_table("disclosure",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("project_id", sa.String(), sa.ForeignKey("project.id", ondelete="CASCADE"), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("operation", sa.String(), nullable=False),
            sa.Column("recipient", sa.String(), nullable=False),
            sa.Column("resources", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False))
        op.create_index("ix_disclosure_project_id", "disclosure", ["project_id"])
        op.create_index("ix_disclosure_created_at", "disclosure", ["created_at"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM projectaccess LIMIT 1")).first():
        raise RuntimeError("Downgrade would remove active disclosure controls. Restore an isolated pre-conversion backup.")
    op.drop_table("disclosure")
    op.drop_table("projectaccess")
