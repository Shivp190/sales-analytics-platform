#!/bin/bash
# Creates the read-only role Power BI connects as. Runs once, on first
# initialisation of an empty data volume.
#
# The SQL itself lives in docker/sql/bi_reader.sql so that `make db-init` can
# apply the same grants to a database the container entrypoint never touched --
# a CI service container, for instance. This script is only the docker-side
# wrapper that supplies the variables.

set -euo pipefail

: "${BI_READER_USER:?BI_READER_USER must be set}"
: "${BI_READER_PASSWORD:?BI_READER_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    -v bi_user="$BI_READER_USER" \
    -v bi_password="$BI_READER_PASSWORD" \
    -v owner="$POSTGRES_USER" \
    -v db_name="$POSTGRES_DB" \
    -f /docker-entrypoint-sql/bi_reader.sql

echo "bi_reader role '$BI_READER_USER' created with read-only access to marts and kpi."
