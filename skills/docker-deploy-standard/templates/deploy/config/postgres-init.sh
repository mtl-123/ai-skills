#!/bin/sh
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv app_password APP_DB_PASSWORD
CREATE ROLE {{APP_DB}} LOGIN PASSWORD :'app_password';
GRANT USAGE, CREATE ON SCHEMA public TO {{APP_DB}};
SQL
