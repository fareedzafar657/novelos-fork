"""Independent agent permissions. Existing editor and handoff settings remain defaults."""

import sqlalchemy as sa
from alembic import op

revision = "f631a901ba21"
down_revision = "e14b86d10ab2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "grants" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("agent")}:
        op.add_column("agent", sa.Column("grants", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM agent WHERE CAST(grants AS TEXT) <> '{}' LIMIT 1")).first():
        raise RuntimeError("Downgrade would remove agent permissions. Restore a pre-upgrade backup.")
    op.drop_column("agent", "grants")
