-- Run once, after enable_pgvector.sql. Normal clients never need the bootstrap account.
\getenv app_user NOVEL_OS_DB_USER
\getenv app_db POSTGRES_DB
\set app_password `cat /run/secrets/app_password`
CREATE ROLE :"app_user" LOGIN PASSWORD :'app_password' NOSUPERUSER NOCREATEDB NOCREATEROLE;
REVOKE CONNECT ON DATABASE :"app_db" FROM PUBLIC;
GRANT CONNECT, CREATE, TEMP ON DATABASE :"app_db" TO :"app_user";
GRANT USAGE, CREATE ON SCHEMA public TO :"app_user";
