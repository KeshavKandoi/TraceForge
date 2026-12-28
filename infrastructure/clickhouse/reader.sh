#!/bin/sh
set -eu
# Hex encoding prevents SQL metacharacters from entering the DDL.
hash=$(printf '%s' "$CLICKHOUSE_READER_PASSWORD" | sha256sum | cut -d ' ' -f 1)
clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery <<SQL
CREATE USER IF NOT EXISTS trace_reader IDENTIFIED WITH sha256_hash BY '$hash';
GRANT SELECT ON traceforge.* TO trace_reader;
SQL
if [ -n "${CLICKHOUSE_WRITER_PASSWORD:-}" ]; then
  writer_hash=$(printf '%s' "$CLICKHOUSE_WRITER_PASSWORD" | sha256sum | cut -d ' ' -f 1)
  clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery <<SQL
CREATE USER IF NOT EXISTS trace_ingest IDENTIFIED WITH sha256_hash BY '$writer_hash';
GRANT INSERT ON traceforge.tf_signals TO trace_ingest;
SQL
fi
