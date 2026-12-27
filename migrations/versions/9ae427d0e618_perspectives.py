"""Private observer records follow the lifecycle of their project timeline."""

import sqlalchemy as sa
from alembic import op

revision = "9ae427d0e618"
down_revision = "f6172b02ad36"
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("worldtimeline")}
    for name, kind, default in (("perspectives", sa.JSON(), "{}"), ("perspective_revision", sa.Integer(), "0")):
        if name not in existing:
            op.add_column("worldtimeline", sa.Column(name, kind, nullable=False, server_default=default))


def downgrade() -> None:
    for name in ("perspective_revision", "perspectives"):
        op.drop_column("worldtimeline", name)
