#!/bin/bash
# Creates the read-only role Power BI connects as. Runs once, on first
# initialisation of an empty data volume.
#
# bi_reader gets SELECT on marts and kpi only — not on raw, staging,
# intermediate, or audit — and default privileges so that tables dbt creates
# later are readable without re-granting.

set -euo pipefail

: "${BI_READER_USER:?BI_READER_USER must be set}"
: "${BI_READER_PASSWORD:?BI_READER_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    -v bi_user="$BI_READER_USER" \
    -v bi_password="$BI_READER_PASSWORD" \
    -v owner="$POSTGRES_USER" \
    -v db_name="$POSTGRES_DB" <<'EOSQL'
set client_min_messages = warning;

-- Create the login role only if it is absent (init runs once, but keep this
-- re-runnable so the script can be applied to an existing database by hand).
select format('create role %I with login password %L', :'bi_user', :'bi_password')
where not exists (select 1 from pg_roles where rolname = :'bi_user')
\gexec

alter role :"bi_user" with nosuperuser nocreatedb nocreaterole noinherit;

grant connect on database :"db_name" to :"bi_user";
grant usage on schema marts, kpi to :"bi_user";
grant select on all tables in schema marts, kpi to :"bi_user";

-- Tables dbt creates from here on are readable automatically.
alter default privileges for role :"owner" in schema marts, kpi
    grant select on tables to :"bi_user";

comment on role :"bi_user" is 'Read-only role for Power BI: select on marts and kpi.';
EOSQL

echo "bi_reader role '$BI_READER_USER' created with read-only access to marts and kpi."
