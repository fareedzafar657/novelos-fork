"""Cache the pgvector cast at write time, retaining portable JSON for rollback."""

import sqlalchemy as sa
from alembic import op

revision = "cb4e61a07df2"
down_revision = "ad607abbce30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return
    if conn.scalar(sa.text("""
        SELECT EXISTS (SELECT FROM pg_extension
                        WHERE extname = 'vector' AND extnamespace = 'public'::regnamespace)
    """)):
        # A generation owns its width. Leave the column unconstrained so old
        # and new generations can coexist while an index is being rebuilt.
        op.execute("""
            ALTER TABLE indexvector ADD COLUMN embedding public.vector
            GENERATED ALWAYS AS ("values"::text::public.vector) STORED
        """)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE indexvector DROP COLUMN IF EXISTS embedding")
