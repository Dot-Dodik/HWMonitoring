"""Fleet storage-failure acceptance using SQLSTATE 53100, not a physical disk test."""
import hashlib
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

LOCAL = "127.0.0.1"
PROFILES = (1000, 10000)
CLIENTS = 8
MARKER = b"private-storage-fleet-fixture"


def report(port, agent, i, stamp, cpu, expected=204, replay=False, *, nodes=1000):
    assert nodes in PROFILES and type(i) is int and 0 <= i < nodes
    payload = dict(site="storagelab", host=f"storage-{i:04d}",
                   cpu=cpu + i % 10, memory=30 + i // 10 % 10, disk=i // 100)
    headers = {"Authorization": "Bearer " + agent, "Content-Type": "application/json",
               "x-hw-sample-ms": str(stamp)}
    started = time.perf_counter()
    with closing(HTTPConnection(LOCAL, port, timeout=30)) as conn:
        conn.request("POST", "/api/replay" if replay else "/api/ingest",
                     json.dumps(payload), headers)
        response = conn.getresponse()
        body = response.read(65537)
        assert len(body) <= 65536, "oversized synthetic response"
        if response.status != expected or MARKER in body:
            raise RuntimeError(f"storage fixture {i}: expected {expected}, got {response.status}")
    return (time.perf_counter() - started) * 1000


def audit(sql, stamp, cpu, count, historical=False):
    """Independent expected per-host/service values and timestamp, including duplicates."""
    assert count in (500, 1000, 5000, 10000)
    assert sql(f"""WITH expected AS (
      SELECT 'storage-'||lpad(i::text,4,'0') host,service,
        CASE service WHEN 'CPU' THEN {cpu}+i%10
          WHEN 'Memory' THEN 30+(i/10)%10 ELSE i/100 END value
      FROM generate_series(0,{count-1}) i
      CROSS JOIN (VALUES ('CPU'),('Memory'),('Filesystem /')) v(service)
    ), actual AS (
      SELECT c.host,c.service,c.site,s.value,s.state,s.ts
      FROM samples s JOIN checks c ON c.id=s.check_id WHERE s.sample_ms={stamp}
    )
    SELECT count(*) FROM expected e FULL JOIN actual a USING(host,service)
    WHERE e.host IS NULL OR a.host IS NULL OR a.site<>'storagelab'
       OR a.value IS DISTINCT FROM e.value::float8
       OR a.ts IS DISTINCT FROM to_timestamp({stamp}::bigint/1000.0)
       OR (a.state IS NULL) IS DISTINCT FROM {str(historical).lower()}""") == "0"
    assert sql(f"""SELECT count(*),count(DISTINCT (check_id,sample_ms))
        FROM samples WHERE sample_ms={stamp}""") == f"{count*3}|{count*3}"


def history_digest(sql, stamp):
    result = sql(f"""SELECT encode(sha256(convert_to(string_agg(to_jsonb(s)::text,
        chr(10) ORDER BY s.check_id),'UTF8')),'hex') FROM samples s WHERE sample_ms={stamp}""")
    assert len(result) == 64 and all(c in "0123456789abcdef" for c in result)
    return result


def dashboard(port, admin, count):
    with closing(HTTPConnection(LOCAL, port, timeout=30)) as conn:
        conn.request("GET", "/api/dashboard?site=storagelab",
                     headers={"Authorization": "Bearer " + admin})
        res = conn.getresponse()
        assert res.status == 200
        body = res.read(262145)
        assert len(body) <= 262144
        data = json.loads(body)
        assert data["hosts"] == count and data["matches"] == count * 3


def percentile95(values):
    return round(sorted(values)[math.ceil(.95 * len(values))-1], 3)


def state_digest(sql):
    # Hash full rows rather than returning a large JSON aggregate or only
    # comparing event/queue counts. Tables are fixed and from this fresh cluster.
    tables = ("monitored_hosts", "checks", "events", "notifications",
              "contact_queue", "webhook_queue")
    statements = [f"""SELECT '{table}',count(*),
          encode(sha256(convert_to(coalesce(string_agg(payload,chr(10)
            ORDER BY payload COLLATE "C"),''),'UTF8')),'hex')
          FROM (SELECT to_jsonb(t)::text AS payload FROM {table} t) rows_to_hash"""
        for table in tables]
    snapshot = sql(" UNION ALL ".join(statements) + " ORDER BY 1")
    rows = [row.split("|") for row in snapshot.splitlines()]
    assert len(rows) == len(tables) and {row[0] for row in rows} == set(tables)
    assert all(len(row)==3 and row[1].isdigit() and len(row[2])==64
               and all(c in "0123456789abcdef" for c in row[2]) for row in rows)
    return snapshot


def binary_digest(server):
    from benchmark import SERVER
    executable = Path(f"/proc/{server.pid}/exe")
    assert server.poll() is None and executable.resolve() == SERVER.resolve()
    with executable.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def storage_profile(port, agent, admin, sql, server, nodes):
    """Called by benchmark.run() only, on its newly initialized loopback cluster."""
    assert nodes in PROFILES
    seeded = nodes // 2
    binary = binary_digest(server)
    bytes_before = int(sql("SELECT pg_database_size(current_database())"))

    assert sql("SELECT count(*) FROM monitored_hosts") == "0"
    now = int(time.time() * 1000)
    seed, failed = now - 20000, now - 10000
    with ThreadPoolExecutor(CLIENTS) as pool:
        list(pool.map(lambda i: report(port, agent, i, seed, 20, nodes=nodes), range(seeded)))
        audit(sql, seed, 20, seeded)
        sql("UPDATE checks SET ack='storage-fleet-fixture' WHERE service='CPU'")
        before = state_digest(sql)
        digest = history_digest(sql, seed)
        dashboard(port, admin, seeded)
        sql("""CREATE FUNCTION reject_fleet_sample() RETURNS trigger LANGUAGE plpgsql AS $fault$
          BEGIN
            RAISE EXCEPTION USING ERRCODE='53100', MESSAGE='private-storage-fleet-fixture';
          END; $fault$;
          CREATE TRIGGER fleet_write_fault AFTER INSERT ON samples
            FOR EACH ROW EXECUTE FUNCTION reject_fleet_sample();""")
        try:
            started = time.perf_counter()
            refused = list(pool.map(lambda i: report(port, agent, i, failed, 90, expected=503, nodes=nodes),
                                    range(nodes)))
            fault_seconds = time.perf_counter() - started
            assert len(refused) == nodes
            # All 500 existing host updates and 500 new registrations must roll back,
            # including events/notification/queue counts and previously committed samples.
            assert state_digest(sql) == before
            assert sql("SELECT count(*) FROM samples") == str(seeded * 3)
            assert sql(f"SELECT count(*) FROM samples WHERE sample_ms={failed}") == "0"
            audit(sql, seed, 20, seeded)
            assert history_digest(sql, seed) == digest
            dashboard(port, admin, seeded)
            assert server.poll() is None
        finally:
            sql("DROP TRIGGER fleet_write_fault ON samples; DROP FUNCTION reject_fleet_sample()")
        repaired = time.perf_counter()
        newer = int(time.time() * 1000)
        assert newer > failed
        recovered = list(pool.map(lambda i: report(port, agent, i, newer, 40, nodes=nodes), range(nodes)))
        audit(sql, newer, 40, nodes)
        assert sql("SELECT count(*) FROM monitored_hosts") == str(nodes)
        assert sql("SELECT count(*) FROM checks") == str(nodes * 3)
        assert sql(f"""SELECT count(*) FROM checks c JOIN samples s ON s.check_id=c.id
          WHERE s.sample_ms={newer} AND c.value=s.value AND c.state=s.state
            AND c.decision='active'""") == str(nodes * 3)
        dashboard(port, admin, nodes)
        sql("UPDATE checks SET ack='storage-fleet-recovered' WHERE service='CPU'")
        current = state_digest(sql)
        new_digest = history_digest(sql, newer)
        for _ in range(2):
            list(pool.map(lambda i: report(port, agent, i, failed, 90, replay=True, nodes=nodes),
                          range(nodes)))
            audit(sql, failed, 90, nodes, historical=True)
            audit(sql, seed, 20, seeded)
            audit(sql, newer, 40, nodes)
            assert history_digest(sql, seed) == digest
            assert history_digest(sql, newer) == new_digest
            assert state_digest(sql) == current
            assert sql("SELECT count(*) FROM samples") == str((seeded+2*nodes)*3)
        assert binary_digest(server) == binary
        bytes_after = int(sql("SELECT pg_database_size(current_database())"))
        assert bytes_after > bytes_before
        print(json.dumps(dict(profile="simulated-storage-fleet", hosts=nodes,
            seeded_hosts=seeded, failed_existing=seeded, failed_new=nodes-seeded,
            binary_sha256=binary, db_bytes_before=bytes_before, db_bytes_after=bytes_after,
            http_503=len(refused), recovery_http_204=len(recovered),
            replay_http_204=2*nodes, samples=(seeded+2*nodes)*3,
            fault_seconds=round(fault_seconds,3),
            fault_p95_ms=percentile95(refused), recovery_p95_ms=percentile95(recovered),
            recovery_with_replay_and_audit_seconds=round(time.perf_counter()-repaired,3),
            failed_wave_absent_before_repair=True, existing_history_unchanged=True,
            recovered_live_state_unchanged_by_replay=True, full_event_queue_row_digests=True,
            physical_disk_full=False,
            endurance_24h=False)), flush=True)


def storage_fleet_lab(port, agent, admin, sql, server):
    return storage_profile(port, agent, admin, sql, server, 1000)


def storage_fleet_scale_lab(port, agent, admin, sql, server):
    return storage_profile(port, agent, admin, sql, server, 10000)
