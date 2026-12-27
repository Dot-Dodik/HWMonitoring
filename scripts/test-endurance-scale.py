"""Large direct-SQL fixture for audit scalability, NOT a 24-hour ingest test."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from benchmark import SERVER, run
from endurance import final_inventory

HOSTS = 10_000
SERVICES = HOSTS * 3
ROUNDS = 720
BATCH = 3_000
GIB = 1024 ** 3


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def exercise(_port, _token, _admin, sql, _server):
    data_dir = Path(sql("SHOW data_directory"))
    initial_free = shutil.disk_usage(data_dir).free
    require(initial_free >= 12 * GIB, "audit fixture requires at least 12 GiB free")
    require(sql("SELECT count(*) FROM checks") == "0", "expected empty disposable database")
    start = time.monotonic()
    sql("""INSERT INTO checks(site,host,service,value,state,decision)
        SELECT 'synthetic','node-'||h,service,20,'OK','active'
        FROM generate_series(0,9999) h CROSS JOIN
        (VALUES ('CPU'),('Memory'),('Filesystem /')) AS metrics(service)""")
    first, last, count = map(int, sql("SELECT min(id),max(id),count(*) FROM checks").split("|"))
    require(count == SERVICES and last-first+1 == SERVICES, "unexpected fixture check IDs")
    # Seed and compact the oldest sample of each series, before filling the
    # large raw table. The subsequent timestamps are compressed into minutes.
    sql("""INSERT INTO samples(check_id,ts,value,state)
        SELECT id,now()-interval '25 hours',20,'OK' FROM checks""")
    for _ in range(6):
        sql("SELECT compact_samples()")
        if sql("SELECT coalesce(sum(observations),0) FROM sample_rollups") == str(SERVICES):
            break
    else:
        raise RuntimeError("fixture rollups did not converge")
    require(sql("SELECT count(*) FROM samples") == "0", "old fixture samples not compacted")

    for offset in range(first, last+1, BATCH):
        high = min(last, offset+BATCH-1)
        require(shutil.disk_usage(data_dir).free >= 4 * GIB, "low disposable disk space")
        # Real migrated indexes and FK remain enabled, including sample_ms
        # deduplication. No fake report counters or endurance timestamps.
        sql(f"""SET statement_timeout='180s';
            INSERT INTO samples(check_id,ts,value,state,sample_ms)
            SELECT c.id, t.ts, 20, 'OK', (extract(epoch FROM t.ts)*1000)::bigint
            FROM checks c CROSS JOIN generate_series(1,719) n
            CROSS JOIN LATERAL (SELECT date_trunc('second', now()) - n*interval '1 second' AS ts) t
            WHERE c.id BETWEEN {offset} AND {high}""")
        print(json.dumps(dict(profile="sql-scale-seed", services=high-first+1,
                              elapsed_seconds=round(time.monotonic()-start, 3))), flush=True)
    sql("ANALYZE samples")
    sql("ANALYZE sample_rollups")
    seed_seconds = time.monotonic()-start
    begin = time.monotonic()
    observed = final_inventory(sql, HOSTS, ROUNDS)
    audit_seconds = time.monotonic()-begin
    require(audit_seconds <= 125, "scale audit exceeded final audit budget")
    require(observed["raw_samples"] == SERVICES*(ROUNDS-1)
            and observed["rollup_observations"] == SERVICES, "unexpected scale retention split")
    db_bytes = int(sql("SELECT pg_database_size(current_database())"))
    # Total observations remains unchanged, but one series loses one
    # observation and another gains one. The per-series audit must reject it.
    sql("""DELETE FROM sample_rollups
        WHERE check_id=(SELECT min(check_id) FROM sample_rollups);
        UPDATE sample_rollups SET observations=observations+1
        WHERE check_id=(SELECT max(check_id) FROM sample_rollups)""")
    begin = time.monotonic()
    try:
        final_inventory(sql, HOSTS, ROUNDS)
    except RuntimeError as error:
        if not str(error).startswith("final inventory differs:"):
            raise
    else:
        raise RuntimeError("balanced loss and duplication escaped the per-series audit")
    rejected_seconds = time.monotonic()-begin
    require(rejected_seconds <= 125, "negative audit exceeded time budget")
    with SERVER.open("rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    print(json.dumps(dict(profile="sql-scale-inventory", direct_sql_fixture=True,
                          endurance_24h=False, loss_and_duplicate_rejected=True,
                          server_sha256=digest, runner_logical_cpus=os.cpu_count(),
                          pg_version=sql("SHOW server_version"),
                          seed_seconds=round(seed_seconds, 3), audit_seconds=round(audit_seconds, 3),
                          negative_audit_seconds=round(rejected_seconds, 3),
                          database_bytes=db_bytes, initial_free_bytes=initial_free,
                          final_free_bytes=shutil.disk_usage(data_dir).free, **observed)), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), exercise)
