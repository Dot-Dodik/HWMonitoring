"""Prove an online pg_dump uses a fixed MVCC snapshot in a disposable lab.

The archive is deliberately delayed on an unrelated table while live HTTP
ingest commits. PostgreSQL sequence counters are not MVCC snapshot data.
This is not a full hot filesystem backup, production test or endurance.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import select
import subprocess as sp
import tempfile
import time

from benchmark import LOCAL, launch, run
from benchmark_storage import binary_digest
from backup_lab import PSQL, SNAPSHOT, query, manifest, stamp_ms, wave, inventory, audit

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


def exercise(folder, env, port, agent, _admin, sql, server, total, dense=False):
    assert env["PGHOST"] == LOCAL and env["PGDATABASE"] == "postgres"
    assert query(env, "SELECT current_database()") == "postgres"
    server_sha = binary_digest(server)
    assert total in (1000, 10000) and (not dense or total == 10000)
    half = total if dense else total // 2
    snapshot_services = 200000 if dense else 3*half
    source_services = 200000 if dense else 3*total
    snapshot_samples = 230000 if dense else 3*half
    source_samples = snapshot_samples+source_services
    frozen = f"{half}|{snapshot_services}|{snapshot_samples}|{snapshot_samples}"
    live_counts = f"{total}|{source_services}|{source_samples}|{source_samples}"
    first = stamp_ms()
    wave(port, agent, range(half), first, 21, dense=dense)
    snapshot_waves = [(0, half-1, first, 21)]
    if dense:
        # Only the activation decision uses a fixture UPDATE. All discovery,
        # historical samples and concurrent writes are from Rust HTTP ingest.
        assert inventory(sql) == "10000|30000|30000|30000"
        assert sql("SELECT count(*) FROM checks WHERE decision='new'") == "170000"
        assert sql("SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id WHERE c.decision<>'active'") == "0"
        sql("UPDATE checks SET decision='active' WHERE decision='new'")
        assert sql("SELECT count(*) FROM checks WHERE decision='active'") == "200000"
        activated_stamp = stamp_ms()
        assert activated_stamp > first
        wave(port, agent, range(total), activated_stamp, 31, dense=True)
        snapshot_waves.append((0, total-1, activated_stamp, 31, True))
    assert inventory(sql) == frozen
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
                    assert second > snapshot_waves[-1][2]
                    wave(port, agent, range(total), second, 66, dense=dense)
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
    live_wave = (0, total-1, second, 66, True) if dense else (0, total-1, second, 66)
    live_waves = snapshot_waves + [live_wave]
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
    assert sql(f"SELECT count(*) FROM samples WHERE sample_ms={second}") == str(source_services)
    old_max = int(restored_sql("SELECT max(id) FROM checks"))

    def verify_write(copy_port, copy_agent, _copy_admin, _copy_sql, copy_server):
        assert binary_digest(copy_server) == server_sha
        third = stamp_ms()
        assert third > second
        # Existing and new host in copy: sequences must remain safe even
        # though PostgreSQL sequence state is not part of the MVCC snapshot.
        if dense:
            wave(copy_port, copy_agent, (0,), third, 78, dense=True)
            wave(copy_port, copy_agent, (total,), third, 78)
            copy_waves = [(0, 0, third, 78, True), (total, total, third, 78)]
        else:
            wave(copy_port, copy_agent, (0, total), third, 78)
            copy_waves = [(0, 0, third, 78), (total, total, third, 78)]
        copy_samples = snapshot_samples + (13 if dense else 6)
        assert inventory(restored_sql) == f"{half+1}|{snapshot_services+3}|{copy_samples}|{copy_samples}"
        audit(restored_sql, snapshot_waves + copy_waves)
        new_host = f"host-{total:04d}"
        assert int(restored_sql(f"SELECT min(id) FROM checks WHERE host='{new_host}'")) > old_max
        assert sql(f"SELECT count(*) FROM checks WHERE host='{new_host}'") == "0"
        assert binary_digest(copy_server) == server_sha

    launch(restored_env, restored_sql, verify_write)
    assert manifest(env) == live
    audit(sql, live_waves)
    assert binary_digest(server) == server_sha
    print(json.dumps(dict(profile="online-mvcc-backup-dense" if dense else "online-mvcc-backup",
        snapshot_hosts=half, snapshot_services=snapshot_services,
        snapshot_samples=snapshot_samples, source_hosts=total, source_services=source_services,
        source_samples=source_samples, fixture_activation=dense,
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
    for total, dense in ((1000, False), (10000, False), (10000, True)):
        with tempfile.TemporaryDirectory() as directory:
            run(Path(directory), exercise_with_env=lambda *args: exercise(*args, total, dense))
