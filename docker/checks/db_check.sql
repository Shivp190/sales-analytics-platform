-- Human-readable verification of the Phase 1 database setup.
-- Run via `make db-check`; expects psql variable :bi_user.

\echo
\echo === schemas ===
select
    nspname as schema_name,
    pg_catalog.obj_description(oid, 'pg_namespace') as description
from pg_namespace
where nspname in ('raw', 'staging', 'snapshots', 'intermediate', 'marts', 'kpi', 'audit')
order by nspname;

\echo === bi_reader role ===
select
    rolname,
    rolcanlogin,
    rolsuper,
    rolcreatedb,
    rolcreaterole
from pg_roles
where rolname = :'bi_user';

\echo === bi_reader schema privileges (usage expected on marts + kpi only) ===
select
    nspname as schema_name,
    has_schema_privilege(:'bi_user', nspname, 'usage') as can_use,
    has_schema_privilege(:'bi_user', nspname, 'create') as can_create
from pg_namespace
where nspname in ('raw', 'staging', 'snapshots', 'intermediate', 'marts', 'kpi', 'audit')
order by nspname;

\echo === bi_reader default privileges ===
select
    n.nspname as schema_name,
    d.defaclacl as default_acl
from pg_default_acl d
join pg_namespace n on n.oid = d.defaclnamespace
order by n.nspname;
