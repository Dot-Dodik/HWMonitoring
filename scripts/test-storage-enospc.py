"""Real kernel ENOSPC on a dedicated, bounded tmpfs tablespace, never on runner storage."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import errno
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from benchmark import LOCAL, run
from benchmark_storage import (CLIENTS, audit, binary_digest, dashboard, history_digest,
                               percentile95, report as storage_report, state_digest)

LIMIT = 64 * 1024 * 1024
SITE = "enospclab"


def mount_info(mount):
    result = subprocess.check_output(
        ["findmnt", "--json", "--target", str(mount), "--output", "TARGET,FSTYPE"], text=True)
    filesystems = json.loads(result)["filesystems"]
    if len(filesystems) != 1 or filesystems[0]["target"] != str(mount) or filesystems[0]["fstype"] != "tmpfs":
        raise RuntimeError("refusing to operate outside the dedicated tmpfs mount")
    space = os.statvfs(mount)
    if not 0 < space.f_blocks * space.f_frsize <= LIMIT:
        raise RuntimeError("refusing an unbounded filesystem")
    return space


def fill(mount):
    """Consume only the available blocks of the explicitly verified bounded tmpfs."""
    space = mount_info(mount)
    size = space.f_bavail * space.f_frsize
    if not 0 < size <= LIMIT:
        raise RuntimeError("invalid bounded filesystem allocation")
    filler = mount / "fault-fill"
    with filler.open("xb") as f:
        os.posix_fallocate(f.fileno(), 0, size)
        os.fsync(f.fileno())
    assert mount_info(mount).f_bavail == 0
    probe = mount / "probe"
    try:
        with probe.open("xb", buffering=0) as f:
            try:
                f.write(b"x" * space.f_frsize)
            except OSError as exc:
                assert exc.errno == errno.ENOSPC
            else:
                raise RuntimeError("kernel did not report ENOSPC on the dedicated filesystem")
    finally:
        probe.unlink(missing_ok=True)
    return filler, size


def report(port, token, host, stamp, value, replay=False):
    assert re.fullmatch(r"fs-(?:existing|new-\d{3})", host)
    assert type(stamp) is int and type(value) is int and 0 <= value <= 100
    with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
        conn.request("POST", "/api/replay" if replay else "/api/ingest",
                     json.dumps(dict(site=SITE, host=host, cpu=value, memory=33, disk=45)),
                     {"Authorization": "Bearer " + token, "Content-Type": "application/json",
                      "x-hw-sample-ms": str(stamp)})
        response = conn.getresponse()
        body = response.read(65537)
        assert len(body) <= 65536 and b"No space left on device" not in body
        assert response.status in (204, 503), response.status
        return response.status


def history(sql, condition="true"):
    result = sql(f"""SELECT count(*),count(DISTINCT (check_id,sample_ms)),
        encode(sha256(convert_to(coalesce(string_agg(to_jsonb(s)::text,chr(10)
          ORDER BY check_id,sample_ms),''),'UTF8')),'hex') FROM samples s WHERE {condition}""")
    count, distinct, digest = result.split("|")
    assert count == distinct and count.isdigit() and re.fullmatch("[a-f0-9]{64}", digest)
    return int(count), digest


def setup_tablespace(sql, mount, root):
    data = Path(sql("SHOW data_directory")).resolve(strict=True)
    if not data.is_relative_to(root) or data.is_relative_to(mount):
        raise RuntimeError("unexpected database directory")
    tablespace = mount / "pgspace"
    tablespace.mkdir(mode=0o700)
    if not re.fullmatch(r"[a-zA-Z0-9/._-]+", str(tablespace)):
        raise RuntimeError("invalid tablespace path")
    # WAL and the rest of the database remain outside this dedicated fault mount.
    sql(f"CREATE TABLESPACE enospc_lab LOCATION '{tablespace}'")
    sql("ALTER TABLE samples SET TABLESPACE enospc_lab")
    relation = data / sql("SELECT pg_relation_filepath('samples')")
    if not relation.resolve(strict=True).is_relative_to(tablespace):
        raise RuntimeError("samples relation is not in the bounded tablespace")
    if (data / "pg_wal").resolve(strict=True).is_relative_to(mount):
        raise RuntimeError("refusing to place WAL on the fault mount")
    sql("ALTER SYSTEM SET log_error_verbosity = 'verbose'")
    assert sql("SELECT pg_reload_conf()") == "t"
    for _ in range(30):
        if sql("SHOW log_error_verbosity") == "verbose":
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("isolated PostgreSQL log verbosity did not reload")
    log = data.parent / "log"
    assert log.is_file() and log.resolve().is_relative_to(root)
    return log


def exercise(port, agent, admin, sql, server, mount, root):
    binary = binary_digest(server)
    log = setup_tablespace(sql, mount, root)
    start = int(time.time() * 1000) - 10000
    assert report(port, agent, "fs-existing", start, 20) == 204
    assert history(sql)[0] == 3
    sql("UPDATE checks SET ack='enospc-fixture' WHERE service='CPU'")
    log_offset = log.stat().st_size
    mount_info(mount)
    filler = mount / "fault-fill"
    failures = []
    accepted = 0
    try:
        _, filled_bytes = fill(mount)
        fault_started = time.monotonic()
        # A resident page can still accept rows on a full filesystem. Continue
        # bounded writes until PostgreSQL actually extends the samples relation.
        for kind in ("existing", "new"):
            for i in range(128):
                host = "fs-existing" if kind == "existing" else f"fs-new-{i:03d}"
                stamp = start + 1 + accepted + len(failures)
                value = 90 + i % 10
                before = state_digest(sql)
                prior = history(sql)
                status = report(port, agent, host, stamp, value)
                if status == 204:
                    accepted += 1
                    assert history(sql)[0] == prior[0] + 3
                    continue
                assert state_digest(sql) == before and history(sql) == prior
                assert sql(f"SELECT count(*) FROM samples WHERE sample_ms={stamp}") == "0"
                assert server.poll() is None and mount_info(mount).f_bavail == 0
                failures.append((kind, host, stamp, value))
                break
            else:
                raise RuntimeError(f"no real storage failure observed for {kind} host")
        fault_seconds = time.monotonic() - fault_started
        # Both failures must be explained by PostgreSQL's actual OS ENOSPC,
        # with no trigger or manually raised SQLSTATE used in the experiment.
        with log.open("rb") as stream:
            stream.seek(log_offset)
            recorded = stream.read(1024 * 1024 + 1)
        assert len(recorded) <= 1024 * 1024
        enospc_errors = re.findall(rb"ERROR:\s+53100:.*No space left on device", recorded)
        assert len(enospc_errors) >= 2, "PostgreSQL ENOSPC SQLSTATE evidence missing"
        with closing(HTTPConnection(LOCAL, port, timeout=10)) as conn:
            conn.request("GET", "/api/dashboard?site=enospclab&q=fs-existing",
                         headers={"Authorization": "Bearer " + admin})
            response = conn.getresponse()
            assert response.status == 200
            dashboard = json.loads(response.read(262145))
            assert dashboard["matches"] == 3
            assert {r["service"] for r in dashboard["rows"]} == {"CPU", "Memory", "Filesystem /"}
        before_recovery = history(sql)
        assert before_recovery[0] == 3 * (1 + accepted)
    finally:
        filler.unlink(missing_ok=True)
    available = mount_info(mount).f_bavail * mount_info(mount).f_frsize
    assert available > 0
    recovered = time.monotonic()
    fresh = max(int(time.time() * 1000), failures[-1][2]+1)
    for offset, (_, host, _, _) in enumerate(failures):
        assert report(port, agent, host, fresh+offset, 25+offset) == 204
    current = state_digest(sql)
    for _ in range(2):
        for offset, (_, host, stamp, value) in enumerate(failures):
            assert report(port, agent, host, stamp, value, replay=True) == 204
            assert sql(f"""SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id
                WHERE c.site='{SITE}' AND c.host='{host}' AND s.sample_ms={stamp}
                AND s.state IS NULL AND s.ts=to_timestamp({stamp}::bigint/1000.0)
                AND s.value=CASE c.service WHEN 'CPU' THEN {value}
                  WHEN 'Memory' THEN 33 WHEN 'Filesystem /' THEN 45 END""") == "3"
            assert sql(f"""SELECT count(*) FROM checks c JOIN samples s ON c.id=s.check_id
                WHERE c.site='{SITE}' AND c.host='{host}' AND s.sample_ms={fresh+offset}
                AND c.state=s.state AND c.value=s.value""") == "3"
        assert state_digest(sql) == current
        assert history(sql)[0] == before_recovery[0] + 12
    stamps = ",".join(str(f[2]) for f in failures)
    assert history(sql, f"sample_ms<{fresh} AND sample_ms NOT IN ({stamps})") == before_recovery
    assert server.poll() is None and binary_digest(server) == binary
    print(json.dumps(dict(profile="kernel-enospc-tmpfs-tablespace",
        filesystem_bytes=LIMIT, filled_bytes=filled_bytes, available_after_repair_bytes=available,
        kernel_enospc=True, postgresql_53100_errors=len(enospc_errors),
        existing_host_http_503=1, new_host_http_503=1, accepted_before_failure=accepted,
        atomic_rollback=True, dashboard_read_during_fault=True,
        recovery_http_204=2, replay_http_204=4, history_unchanged=True,
        unique_samples=history(sql)[0], binary_sha256=binary,
        fault_seconds=round(fault_seconds,3),
        recovery_replay_audit_seconds=round(time.monotonic()-recovered,3),
        physical_disk_failure=False, endurance_24h=False)), flush=True)


# Fixed projection of all per-host live state, including events and delivery
# queues. Copy it before fault injection so rejected transactions can be
# compared even when some resident pages accept writes on the full mount.
HOST_ROWS = """SELECT 'host' AS kind,h.host,to_jsonb(h) AS payload FROM monitored_hosts h
 UNION ALL SELECT 'check',c.host,to_jsonb(c) FROM checks c
 UNION ALL SELECT 'event',c.host,to_jsonb(e) FROM events e JOIN checks c ON c.id=e.check_id
 UNION ALL SELECT 'notification',c.host,to_jsonb(n) FROM notifications n JOIN checks c ON c.id=n.check_id
 UNION ALL SELECT 'contact_queue',h.host,to_jsonb(q) FROM contact_queue q
   JOIN monitored_hosts h ON h.id=q.host_id
 UNION ALL SELECT 'webhook_queue',c.host,to_jsonb(q) FROM webhook_queue q
   JOIN notifications n ON n.id=q.notification JOIN checks c ON c.id=n.check_id"""


def fleet_attempt(port, agent, i, stamp):
    assert type(i) is int and 0 <= i < 10000
    payload = dict(site="storagelab", host=f"storage-{i:04d}",
                   cpu=90+i%10, memory=30+i//10%10, disk=i//100)
    started = time.perf_counter()
    with closing(HTTPConnection(LOCAL, port, timeout=30)) as conn:
        conn.request("POST", "/api/ingest", json.dumps(payload),
                     {"Authorization": "Bearer "+agent, "Content-Type": "application/json",
                      "x-hw-sample-ms": str(stamp)})
        response = conn.getresponse()
        body = response.read(65537)
        assert len(body) <= 65536 and b"No space left on device" not in body
        assert response.status in (204, 503), response.status
        return response.status, (time.perf_counter()-started)*1000


def fault_wave_audit(sql, stamp, accepted, *, full=False):
    """Every reported success has exactly three correct rows; failures have none
    until replay, at which point only the originally failed rows are historical."""
    assert 0 <= accepted <= 10000
    expected_rows = (10000 if full else accepted)*3
    selector = "true" if full else "o.accepted"
    assert sql(f"""WITH expected AS (
      SELECT o.host,service,NOT o.accepted AS historical,
        CASE service WHEN 'CPU' THEN 90+o.i%10
          WHEN 'Memory' THEN 30+(o.i/10)%10 ELSE o.i/100 END value
      FROM enospc_outcomes o CROSS JOIN (VALUES ('CPU'),('Memory'),('Filesystem /')) v(service)
      WHERE {selector}
    ), actual AS (
      SELECT c.host,c.service,c.site,s.value,s.state,s.ts FROM samples s
      JOIN checks c ON c.id=s.check_id WHERE s.sample_ms={stamp}
    )
    SELECT count(*) FROM expected e FULL JOIN actual a USING(host,service)
    WHERE e.host IS NULL OR a.host IS NULL OR a.site<>'storagelab'
      OR a.value IS DISTINCT FROM e.value::float8
      OR a.ts IS DISTINCT FROM to_timestamp({stamp}::bigint/1000.0)
      OR (a.state IS NULL) IS DISTINCT FROM e.historical""") == "0"
    assert sql(f"""SELECT count(*),count(DISTINCT (check_id,sample_ms))
        FROM samples WHERE sample_ms={stamp}""") == f"{expected_rows}|{expected_rows}"


def exercise_fleet(port, agent, admin, sql, server, mount, root):
    nodes, seeded = 10000, 5000
    binary = binary_digest(server)
    log = setup_tablespace(sql, mount, root)
    # Keep error SQLSTATE/OS evidence, but don't record SQL statement text
    # for thousands of expected errors in the disposable PostgreSQL log.
    sql("ALTER SYSTEM SET log_min_error_statement = 'panic'")
    assert sql("SELECT pg_reload_conf()") == "t"
    for _ in range(30):
        if sql("SHOW log_min_error_statement") == "panic":
            break
        time.sleep(.1)
    else:
        raise RuntimeError("lab log setting did not reload")
    start = int(time.time()*1000)
    seed, failed = start-20000, start-10000
    with ThreadPoolExecutor(CLIENTS) as pool:
        list(pool.map(lambda i: storage_report(port,agent,i,seed,20,nodes=nodes),range(seeded)))
        audit(sql, seed, 20, seeded)
        sql("UPDATE checks SET ack='enospc-fleet-fixture' WHERE service='CPU'")
        seed_digest = history_digest(sql, seed)
        sql("CREATE TABLE enospc_before AS "+HOST_ROWS)
        dashboard(port, admin, seeded)
        log_offset = log.stat().st_size
        filler = mount / "fault-fill"
        try:
            _, filled_bytes = fill(mount)
            fault_start = time.monotonic()
            results = list(pool.map(lambda i: fleet_attempt(port,agent,i,failed),range(nodes)))
            fault_seconds = time.monotonic()-fault_start
            accepted = [i for i,(code,_) in enumerate(results) if code==204]
            refused = [i for i,(code,_) in enumerate(results) if code==503]
            assert len(accepted)+len(refused)==nodes
            rejected_existing=sum(i<seeded for i in refused)
            rejected_new=len(refused)-rejected_existing
            assert rejected_existing>0 and rejected_new>0
            assert server.poll() is None and mount_info(mount).f_bavail==0
            # PostgreSQL may accept some rows on already allocated heap pages.
            # Don't silently classify those as failures or erase their samples.
            ids=",".join(map(str,accepted))
            sql(f"""CREATE TABLE enospc_outcomes AS SELECT i,
                'storage-'||lpad(i::text,4,'0') AS host,
                i=ANY(ARRAY[{ids}]::int[]) AS accepted FROM generate_series(0,{nodes-1}) i""")
            fault_wave_audit(sql, failed, len(accepted))
            assert sql(f"""WITH current_rows AS ({HOST_ROWS}), before_rows AS (
              SELECT b.* FROM enospc_before b JOIN enospc_outcomes o USING(host) WHERE NOT o.accepted
            ), after_rows AS (
              SELECT c.* FROM current_rows c JOIN enospc_outcomes o USING(host) WHERE NOT o.accepted
            )
            SELECT count(*) FROM ((SELECT * FROM before_rows EXCEPT ALL SELECT * FROM after_rows)
             UNION ALL (SELECT * FROM after_rows EXCEPT ALL SELECT * FROM before_rows)) diffs""")=="0"
            assert sql("SELECT count(*) FROM monitored_hosts")==str(seeded+sum(i>=seeded for i in accepted))
            assert history_digest(sql, seed)==seed_digest
            accepted_history=history(sql,f"sample_ms={failed}")
            assert accepted_history[0]==len(accepted)*3
            dashboard(port,admin,seeded+sum(i>=seeded for i in accepted))
            # Stream the private log; every failed HTTP request must have kernel
            # ENOSPC SQLSTATE evidence, not a synthetic trigger or exception.
            with log.open("rb") as stream:
                stream.seek(log_offset)
                errors=sum(bool(re.search(rb"ERROR:\s+53100:.*No space left on device",line))
                           for line in stream)
            assert errors>=len(refused)
        finally:
            filler.unlink(missing_ok=True)
        assert mount_info(mount).f_bavail>0
        repaired=time.monotonic()
        newer=int(time.time()*1000)
        assert newer>failed
        list(pool.map(lambda i: storage_report(port,agent,i,newer,40,nodes=nodes),range(nodes)))
        audit(sql,newer,40,nodes)
        assert sql("SELECT count(*) FROM monitored_hosts")==str(nodes)
        assert sql("SELECT count(*) FROM checks")==str(nodes*3)
        dashboard(port,admin,nodes)
        current=state_digest(sql)
        fresh_digest=history_digest(sql,newer)
        for _ in range(2):
            list(pool.map(lambda i: storage_report(port,agent,i,failed,90,replay=True,nodes=nodes),range(nodes)))
            fault_wave_audit(sql,failed,len(accepted),full=True)
            audit(sql,seed,20,seeded)
            audit(sql,newer,40,nodes)
            assert history_digest(sql,seed)==seed_digest
            assert history_digest(sql,newer)==fresh_digest
            assert history(sql,f"sample_ms={failed} AND state IS NOT NULL")==accepted_history
            assert state_digest(sql)==current
            assert history(sql)[0]==(seeded+2*nodes)*3
        assert binary_digest(server)==binary
        print(json.dumps(dict(profile="kernel-enospc-tmpfs-fleet-10k",hosts=nodes,seeded_hosts=seeded,
            filesystem_bytes=LIMIT,filled_bytes=filled_bytes,kernel_enospc=True,
            postgresql_53100_errors=errors,accepted_resident_pages=len(accepted),
            http_503=len(refused),rejected_existing=rejected_existing,rejected_new=rejected_new,
            rejected_host_full_row_rollback=True,prior_history_unchanged=True,
            dashboard_read_during_fault=True,recovery_http_204=nodes,replay_http_204=2*nodes,
            unique_samples=history(sql)[0],duplicate_samples=0,exact_fault_wave_oracle=True,
            recovered_live_state_unchanged_by_replay=True,binary_sha256=binary,
            fault_seconds=round(fault_seconds,3),fault_p95_ms=percentile95([v for _,v in results]),
            recovery_replay_audit_seconds=round(time.monotonic()-repaired,3),
            physical_disk_failure=False,endurance_24h=False,external_network=False)),flush=True)


def main():
    assert sys.argv[1:] in ([],["--fleet"])
    profile = exercise_fleet if sys.argv[1:] else exercise
    # Mounting a filesystem is permitted only on a disposable GitHub-hosted
    # runner; never reuse a user-supplied mount, server, or database.
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise RuntimeError("ENOSPC test requires a disposable GitHub-hosted runner")
    runner = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    if not runner.is_dir() or os.getuid() == 0:
        raise RuntimeError("expected a non-root runner with its own temporary directory")
    root = Path(tempfile.mkdtemp(prefix="hwmon-enospc-", dir=runner)).resolve()
    mount = root / "bounded"
    mount.mkdir()
    mounted = False
    try:
        subprocess.run(["sudo", "-n", "mount", "-t", "tmpfs", "-o",
                        f"size={LIMIT},mode=0700,uid={os.getuid()},gid={os.getgid()},nosuid,nodev,noexec",
                        "tmpfs", str(mount)], check=True)
        mounted = True
        mount_info(mount)
        with tempfile.TemporaryDirectory(dir=root, prefix="cluster-") as folder:
            run(Path(folder), lambda port, agent, admin, sql, server:
                profile(port, agent, admin, sql, server, mount, root))
    finally:
        if mounted:
            # Do not delete a still-mounted directory or unmount another filesystem.
            mount_info(mount)
            subprocess.run(["sudo", "-n", "umount", str(mount)], check=True)
        shutil.rmtree(root)


if __name__ == "__main__":
    main()
