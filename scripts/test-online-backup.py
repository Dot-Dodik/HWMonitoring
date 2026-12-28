"""Prove an online pg_dump uses a fixed MVCC snapshot in a disposable lab.

The archive is deliberately delayed on an unrelated table while live HTTP
ingest commits. PostgreSQL sequence counters are not MVCC snapshot data.
This is not a full hot filesystem backup, production test or endurance.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, closing
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import select
import subprocess as sp
import tempfile
import time

from benchmark import LOCAL, launch, run
from benchmark_storage import binary_digest

PSQL = ["psql", "-XqAt", "-v", "ON_ERROR_STOP=1"]
DIGEST_SQL = r"""
SET LOCAL timezone='UTC';
SELECT format(
    'SELECT %L,count(*),encode(sha256(convert_to(coalesce(string_agg(payload,chr(10) ORDER BY payload COLLATE "C"),''''),''UTF8'')),''hex'') FROM (SELECT to_jsonb(t)::text AS payload FROM %I.%I t) rows_to_hash',
    tablename, schemaname, tablename)
FROM pg_tables WHERE schemaname='public' ORDER BY tablename
\gexec
"""
SNAPSHOT = re.compile(r"[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+")


def query(env, sql):
    return sp.check_output(PSQL + ["-c", sql], env=env, text=True, timeout=30).strip()


def manifest(env, snapshot=None):
    prefix = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
    if snapshot is not None:
        assert SNAPSHOT.fullmatch(snapshot)
        prefix += f"SET TRANSACTION SNAPSHOT '{snapshot}';\n"
    result = sp.check_output(PSQL, env=env, text=True,
                             input=prefix + DIGEST_SQL + "\nCOMMIT;\n", timeout=45)
    rows = result.strip().splitlines()
    assert len(rows) >= 25 and all(re.fullmatch(r"[a-z_][a-z_0-9]*\|[0-9]+\|[0-9a-f]{64}", r)
                                   for r in rows)
    assert len({r.split("|")[0] for r in rows}) == len(rows)
    return result


@contextmanager
def session(env):
    # The SQL sessions are bounded and terminate even when an assertion fails.
    with sp.Popen(PSQL, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                  text=True, bufsize=1, stderr=sp.DEVNULL) as proc:
        def command(statement):
            assert proc.stdin is not None
            proc.stdin.write(statement + "\n")
            proc.stdin.flush()

        def line():
            assert proc.stdout is not None
            assert select.select([proc.stdout], [], [], 15)[0], "psql handshake timeout"
            value = proc.stdout.readline().strip()
            assert value, "psql ended before handshake"
            return value

        try:
            yield command, line
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except sp.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


def stamp_ms():
    return time.time_ns() // 1_000_000


def wave(port, agent, hosts, stamp, value):
    headers = {"Authorization": "Bearer " + agent, "Content-Type": "application/json",
               "X-HW-Sample-Ms": str(stamp)}

    def send(n):
        report = json.dumps(dict(site="backuplab", host=f"host-{n:04d}",
                                 cpu=value, memory=32, disk=43))
        with closing(HTTPConnection(LOCAL, port, timeout=15)) as conn:
            conn.request("POST", "/api/ingest", report, headers)
            res = conn.getresponse()
            res.read()
            assert res.status == 204, (n, res.status)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(send, hosts))


def inventory(sql):
    return sql("""SELECT (SELECT count(*) FROM monitored_hosts),
        (SELECT count(*) FROM checks WHERE decision='active'),
        (SELECT count(*) FROM samples),
        (SELECT count(DISTINCT (check_id,sample_ms)) FROM samples)""")


def audit(sql, waves):
    # Validate every sample's host, service, timestamp and value against an
    # independent deterministic workload, not merely source/copy equality.
    expected = " UNION ALL ".join(
        f"""SELECT 'host-'||lpad(n::text,greatest(4,length(n::text)),'0') AS host,
            service,{stamp}::bigint AS stamp,value::float8
            FROM generate_series({lo},{hi}) n
            CROSS JOIN (VALUES ('CPU',{cpu}),('Memory',32),('Filesystem /',43)) v(service,value)"""
        for lo, hi, stamp, cpu in waves
    )
    assert sql(f"""WITH expected AS ({expected}),
        actual AS (SELECT c.site,c.host,c.service,s.sample_ms,s.value,s.ts,s.state
            FROM samples s JOIN checks c ON c.id=s.check_id)
        SELECT count(*) FROM expected e FULL JOIN actual a
        ON a.host=e.host AND a.service=e.service AND a.sample_ms=e.stamp AND a.site='backuplab'
        WHERE e.host IS NULL OR a.host IS NULL OR a.value IS DISTINCT FROM e.value
        OR a.ts IS DISTINCT FROM to_timestamp(e.stamp/1000.0) OR a.state IS NULL""") == "0"


def exercise(folder, env, port, agent, _admin, sql, server, total):
    assert env["PGHOST"] == LOCAL and env["PGDATABASE"] == "postgres"
    assert query(env, "SELECT current_database()") == "postgres"
    server_sha = binary_digest(server)
    assert total in (1000, 10000)
    half = total // 2
    frozen = f"{half}|{3*half}|{3*half}|{3*half}"
    live_counts = f"{total}|{3*total}|{9*half}|{9*half}"
    first = stamp_ms()
    wave(port, agent, range(half), first, 21)
    assert inventory(sql) == frozen
    snapshot_waves = [(0, half-1, first, 21)]
    audit(sql, snapshot_waves)
    started = time.monotonic()
    archive = folder / "online.dump"
    # Export an MVCC snapshot, measure its complete row oracle in a separate
    # importing connection (so that its relation locks do not block the gate).
    with session(env) as (export, exported):
        export("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SELECT pg_export_snapshot();")
        snapshot_id = exported()
        assert SNAPSHOT.fullmatch(snapshot_id)
        expected = manifest(env, snapshot_id)
        with session(env) as (lock, locked):
            lock("BEGIN; LOCK TABLE public.dashboard_layouts IN ACCESS EXCLUSIVE MODE; SELECT 'locked';")
            assert locked() == "locked"
            dump_env = dict(env, PGAPPNAME="hwmon-online-backup", PGOPTIONS="-c lock_timeout=60000")
            with sp.Popen(["pg_dump", "-Fc", f"--snapshot={snapshot_id}", "-f", archive],
                          env=dump_env, stdout=sp.DEVNULL, stderr=sp.DEVNULL) as dump:
                try:
                    for _ in range(100):
                        assert dump.poll() is None, "pg_dump exited before overlap gate"
                        waiting = sql("""SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
                            WHERE a.application_name='hwmon-online-backup' AND NOT l.granted
                            AND l.relation='public.dashboard_layouts'::regclass""")
                        if waiting == "1":
                            break
                        time.sleep(.1)
                    else:
                        raise AssertionError("pg_dump did not reach deterministic lock gate")
                    # The producer stays up; no direct SQL data fixture or resend.
                    second = stamp_ms()
                    assert second > first
                    wave(port, agent, range(total), second, 66)
                    assert inventory(sql) == live_counts
                    assert dump.poll() is None
                    assert sql("""SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
                        WHERE a.application_name='hwmon-online-backup' AND NOT l.granted
                        AND l.relation='public.dashboard_layouts'::regclass""") == "1"
                    lock("COMMIT; SELECT 'released';")
                    assert locked() == "released"
                    assert dump.wait(timeout=45) == 0, "pg_dump failed"
                finally:
                    if dump.poll() is None:
                        dump.kill()
                        dump.wait(timeout=5)
        export("ROLLBACK; SELECT 'closed';")
        assert exported() == "closed"
    backup_seconds = time.monotonic() - started
    assert archive.stat().st_size > 0
    with archive.open("rb") as f:
        archive_sha = hashlib.file_digest(f, "sha256").hexdigest()
    live_waves = snapshot_waves + [(0, total-1, second, 66)]
    audit(sql, live_waves)
    live = manifest(env)
    assert live != expected
    # The archive is restored to a new database, not over the source.
    sql("CREATE DATABASE candidate_restore TEMPLATE template0")
    restored_env = dict(env, PGDATABASE="candidate_restore")
    restore_start = time.monotonic()
    sp.run(["pg_restore", "--single-transaction", "--exit-on-error",
            "-d", "candidate_restore", archive], env=restored_env, check=True, timeout=90)
    assert manifest(restored_env) == expected
    with archive.open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == archive_sha

    def restored_sql(statement):
        return query(restored_env, statement)

    assert inventory(restored_sql) == frozen
    audit(restored_sql, snapshot_waves)
    assert restored_sql(f"SELECT count(*) FROM samples WHERE sample_ms={second}") == "0"
    assert sql(f"SELECT count(*) FROM samples WHERE sample_ms={second}") == str(3*total)
    old_max = int(restored_sql("SELECT max(id) FROM checks"))

    def verify_write(copy_port, copy_agent, _copy_admin, _copy_sql, copy_server):
        assert binary_digest(copy_server) == server_sha
        third = stamp_ms()
        assert third > second
        # Existing and new host in copy: sequences must remain safe even
        # though PostgreSQL sequence state is not part of the MVCC snapshot.
        wave(copy_port, copy_agent, (0, total), third, 78)
        assert inventory(restored_sql) == f"{half+1}|{3*half+3}|{3*half+6}|{3*half+6}"
        audit(restored_sql, snapshot_waves + [(0, 0, third, 78), (total, total, third, 78)])
        new_host = f"host-{total:04d}"
        assert int(restored_sql(f"SELECT min(id) FROM checks WHERE host='{new_host}'")) > old_max
        assert sql(f"SELECT count(*) FROM checks WHERE host='{new_host}'") == "0"
        assert binary_digest(copy_server) == server_sha

    launch(restored_env, restored_sql, verify_write)
    assert manifest(env) == live
    audit(sql, live_waves)
    assert binary_digest(server) == server_sha
    print(json.dumps(dict(profile="online-mvcc-backup", snapshot_hosts=half,
        snapshot_samples=3*half, source_hosts=total, source_samples=9*half,
        acknowledged_during_dump=total, dump_lock_overlap_verified=True,
        exact_sample_oracle=True,
        restored_snapshot_exact_all_public_tables=True,
        restored_post_snapshot_samples=0, new_ids_safe=True,
        source_unchanged_by_copy=True, archive_bytes=archive.stat().st_size,
        archive_sha256=archive_sha, server_binary_sha256=server_sha,
        backup_with_overlap_seconds=round(backup_seconds, 3),
        restore_to_verified_write_seconds=round(time.monotonic()-restore_start, 3),
        sequence_mvcc_claim=False, full_vm_restore=False, endurance_24h=False)),
        flush=True)


if __name__ == "__main__":
    for total in (1000, 10000):
        with tempfile.TemporaryDirectory() as directory:
            run(Path(directory), exercise_with_env=lambda *args: exercise(*args, total))
