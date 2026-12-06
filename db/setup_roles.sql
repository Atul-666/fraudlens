-- Run ONCE as the postgres superuser:  sudo -u postgres psql -f db/setup_roles.sql
-- Change the passwords before using this anywhere other than a private EC2 box.
CREATE USER fraudlens WITH PASSWORD 'fraudlens';           -- owner: pipeline loads data with this
CREATE DATABASE fraudlens OWNER fraudlens;
CREATE USER fraudlens_reader WITH PASSWORD 'reader';       -- agent SQL tool: read-only
\connect fraudlens
GRANT CONNECT ON DATABASE fraudlens TO fraudlens_reader;
ALTER DEFAULT PRIVILEGES FOR ROLE fraudlens IN SCHEMA public GRANT SELECT ON TABLES TO fraudlens_reader;
ALTER ROLE fraudlens_reader SET default_transaction_read_only = on;
ALTER ROLE fraudlens_reader SET statement_timeout = '15s';
