"""Preserve chapter and version origins and bind voice samples to stable chapter identities."""

import sqlalchemy as sa
from alembic import op

revision = "e25b8dc1ca04"
down_revision = "ce30ac1ef394"
branch_labels = None
depends_on = None

COLUMNS = (("chapter", "origins"), ("chapterversion", "origins"),
           ("voiceprofile", "origin_sources"), ("voicesample", "chapter_key"))


def upgrade() -> None:
    for table, name in COLUMNS:
        if name not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}:
            key = name == "chapter_key"
            op.add_column(table, sa.Column(name, sa.String() if key else sa.JSON(), nullable=False,
                                           server_default="" if key else "{}"))


def downgrade() -> None:
    for table, name in reversed(COLUMNS):
        if name in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}:
            op.drop_column(table, name)
