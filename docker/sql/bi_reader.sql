-- Creates the read-only role Power BI connects as.
--
-- Lives here rather than inside docker/initdb/ so it can be applied two ways:
-- the container entrypoint runs it on first initialisation (via
-- initdb/02_bi_reader.sh), and `make db-init` runs it against a database that
-- never had an entrypoint -- a GitHub Actions `services:` container, which
-- ignores docker-entrypoint-initdb.d entirely. Anything in initdb/ would be
-- executed a second time there with no variables set, so it cannot go there.
--
-- Expects psql variables: bi_user, bi_password, owner, db_name.

set client_min_messages = warning;

-- Create the login role only if it is absent, so this is safe to re-run.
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
