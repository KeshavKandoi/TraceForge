#!/bin/sh
set -eu
# Hex encoding prevents SQL metacharacters from entering the DDL.
hash=$(printf '%s' "$CLICKHOUSE_READER_PASSWORD" | sha256sum | cut -d ' ' -f 1)
clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery <<SQL
CREATE USER IF NOT EXISTS trace_reader IDENTIFIED WITH sha256_hash BY '$hash';
GRANT SELECT ON traceforge.* TO trace_reader;
SQL
