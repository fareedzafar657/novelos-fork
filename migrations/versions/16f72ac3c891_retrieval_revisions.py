"""Transactional project revisions and inline storage for common vector widths."""

import sqlalchemy as sa
from alembic import op

revision = "16f72ac3c891"
down_revision = "cb4e61a07df2"
branch_labels = None
depends_on = None

_TABLES = ("memory", "indexvector", "indexgeneration")
_EVENTS = {
    "insert": "NEW TABLE AS added",
    "delete": "OLD TABLE AS removed",
    "update": "OLD TABLE AS removed NEW TABLE AS added",
}


def _native():
    return op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'indexvector'::regclass
                       AND attname = 'embedding' AND attgenerated = 's' AND NOT attisdropped)
    """))


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    if _native():
        # Leave wide vectors toastable. The JSON source can move out of line
        # first. This changes future writes without rewriting a populated table.
        op.execute("ALTER TABLE indexvector ALTER COLUMN embedding SET STORAGE MAIN")
        op.execute("ALTER TABLE indexvector SET (toast_tuple_target = 4600)")

    # One stamp per source and project. A transaction ID need only be unique,
    # not ordered by commit time. Keep tombstones for deletes and ID reuse.
    op.create_table("retrievalrevision",
                    sa.Column("project_id", sa.String(), primary_key=True),
                    sa.Column("source", sa.String(), primary_key=True),
                    sa.Column("stamp", sa.BigInteger(), nullable=False))
    op.execute("""
        CREATE FUNCTION stamp_retrieval() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $fn$
        DECLARE affected text;
        BEGIN
            affected := CASE TG_OP
                WHEN 'INSERT' THEN 'SELECT DISTINCT project_id FROM added'
                WHEN 'DELETE' THEN 'SELECT DISTINCT project_id FROM removed'
                ELSE 'SELECT project_id FROM removed UNION SELECT project_id FROM added'
            END;
            EXECUTE format(
                'INSERT INTO %I.retrievalrevision (project_id, source, stamp)
                 SELECT project_id, $1, txid_current() FROM (%s) projects ORDER BY project_id
                 ON CONFLICT (project_id, source) DO UPDATE SET stamp = excluded.stamp',
                TG_TABLE_SCHEMA, affected
            ) USING TG_TABLE_NAME;
            RETURN NULL;
        END
        $fn$
    """)
    for table in _TABLES:
        for event, relations in _EVENTS.items():
            op.execute(f"""
                CREATE TRIGGER retrieval_{event} AFTER {event} ON {table}
                REFERENCING {relations} FOR EACH STATEMENT EXECUTE FUNCTION stamp_retrieval()
            """)


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in _TABLES:
        for event in _EVENTS:
            op.execute(f"DROP TRIGGER retrieval_{event} ON {table}")
    op.execute("DROP FUNCTION stamp_retrieval()")
    op.drop_table("retrievalrevision")
    if _native():
        op.execute("ALTER TABLE indexvector RESET (toast_tuple_target)")
        op.execute("ALTER TABLE indexvector ALTER COLUMN embedding SET STORAGE EXTERNAL")
