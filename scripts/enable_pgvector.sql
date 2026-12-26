-- Database-level prerequisite. Never remove a shared extension on a schema downgrade.
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
